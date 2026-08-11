import logging

from django.db import connections
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.auditoria.models import Auditoria
from apps.auditoria.services import registrar_auditoria
from apps.core.fechas import hoy_del_gimnasio
from apps.core.permissions import TienePermiso
from apps.core.tenant import tenant_context
from apps.core.throttling import (
    LoginPorCorreoThrottle,
    LoginPorIPThrottle,
    MensajeThrottleEnEspanolMixin,
)
from apps.organizacion.models import Usuario

from .serializers import (
    CambiarPasswordSerializer,
    LoginSerializer,
    RegisterSerializer,
    UsuarioSerializer,
)

# Debe coincidir con `apps.core.middleware._ESTADOS_TENANT_EXCLUIDOS`: un
# tenant cancelado/suspendido no debe poder "entrar por subdominio" tampoco
# cuando ese subdominio llega explícito en el cuerpo de login/register.
_ESTADOS_TENANT_EXCLUIDOS = ('cancelado', 'suspendido')


def _resolver_tenant_login_register(request):
    """Resuelve el tenant para login/register combinando el campo
    ``subdominio`` del cuerpo con lo que ``TenantMiddleware`` ya haya
    publicado en ``request.tenant`` (Host/JWT/sesión/cabecera X-Tenant).

    Devuelve ``(tenant, None)`` en éxito o ``(None, Response)`` con un 400
    ya listo para devolver tal cual. Orden de resolución (ver encargo,
    Parte A2):

    1. ``subdominio`` del cuerpo, si viene -> se busca el ``Tenant`` (excluye
       cancelado/suspendido). Si no existe ningún tenant con ese subdominio,
       400 (el subdominio va en la URL en producción, no es secreto: se
       puede decir que no existe).
    2. Si no viene en el cuerpo -> ``request.tenant`` (lo que ya resolvió el
       middleware).
    3. Si ninguno de los dos -> 400 con mensaje explicando cómo indicarlo.

    Si vienen los DOS y no coinciden -> 400: probablemente un error del
    cliente, mejor rechazar que adivinar. Si el Host no resolvió ningún
    tenant (p. ej. ``api.tuapp.com``), ``request.tenant`` es ``None`` y
    sencillamente no hay nada con qué comparar -- eso NO es un conflicto.
    """
    # request.data puede no ser un dict en teoría (payloads exóticos); nos
    # comportamos como si no hubiera venido `subdominio` en ese caso, en vez
    # de reventar con un AttributeError.
    subdominio_body = ''
    if hasattr(request.data, 'get'):
        subdominio_body = (request.data.get('subdominio') or '').strip()

    tenant_body = None
    if subdominio_body:
        from apps.plataforma.models import Tenant

        tenant_body = Tenant.objects.using('default').exclude(
            estado__in=_ESTADOS_TENANT_EXCLUIDOS,
        ).filter(subdominio__iexact=subdominio_body).first()
        if tenant_body is None:
            return None, Response(
                {'detail': f'No existe ningún gimnasio con el subdominio "{subdominio_body}".'},
                status=status.HTTP_400_BAD_REQUEST,
            )

    tenant_host = getattr(request, 'tenant', None)

    if tenant_body is not None and tenant_host is not None and tenant_body.id != tenant_host.id:
        return None, Response(
            {
                'detail': (
                    'El subdominio indicado no coincide con el gimnasio de la '
                    'URL desde la que accedes.'
                ),
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    tenant = tenant_body or tenant_host
    if tenant is None:
        return None, Response(
            {
                'detail': (
                    "No se pudo determinar el gimnasio. Envía el campo "
                    "'subdominio' o accede por la URL de tu gimnasio."
                ),
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    return tenant, None


def _transaccion_tenant_ya_abierta(tenant_id, using='default'):
    """True si la conexión ``using`` ya está dentro de una transacción con
    ``app.tenant_id`` fijado a ``tenant_id`` -- típicamente porque
    ``TenantMiddleware`` ya abrió ``tenant_context`` para TODA esta petición
    (caso: el Host trae un subdominio válido, ver middleware.py). En ese
    caso, la vista no necesita abrir su propio ``tenant_context``.

    Si no hay transacción abierta, o la hay pero con otro tenant (o
    ninguno) fijado, se devuelve False y la vista debe abrir la suya.

    Nota: anidar ``tenant_context`` igualmente NO rompería nada (ver el
    docstring de ``apps.core.tenant.tenant_context`` -- un SAVEPOINT no
    deshace ``set_config``), así que esta función es una optimización para
    no abrir una transacción/SAVEPOINT de más, no una necesidad de
    corrección.
    """
    conn = connections[using]
    if not conn.in_atomic_block:
        return False
    with conn.cursor() as cursor:
        cursor.execute("SELECT current_setting('app.tenant_id', true)")
        valor = cursor.fetchone()[0]
    return valor == str(tenant_id)


logger = logging.getLogger(__name__)


def _ip_de(request):
    """La IP del cliente, mirando primero la cabecera del proxy.

    Detrás de un PaaS todas las peticiones llegan desde la IP interna del
    proxy, así que sin leer `X-Forwarded-For` la traza registraría siempre la
    misma dirección y el dato no valdría para nada. Se toma la PRIMERA de la
    lista, que es la del cliente original.

    Es un dato informativo, no una credencial: la cabecera la puede falsear
    quien llame directamente. Sirve para responder "¿desde dónde entró?" con
    lo que hay, no para decidir nada.
    """
    reenviada = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if reenviada:
        return reenviada.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


class LoginView(MensajeThrottleEnEspanolMixin, TokenObtainPairView):
    """Login: devuelve access, refresh y los datos del usuario.

    Parte A (límite de intentos): lleva los DOS throttles de
    ``apps.core.throttling`` -- por IP y por correo normalizado -- porque se
    complementan (ver el docstring de ese módulo sobre por qué ninguno solo
    basta). El mensaje del 429 sale en español gracias a
    ``MensajeThrottleEnEspanolMixin``.

    El tenant puede llegar de dos formas, combinadas por
    ``_resolver_tenant_login_register`` (ver encargo "el API debe poder
    recibir el gimnasio como campo explícito, sin dejar de aceptar el
    subdominio del Host"):

    1. Campo ``subdominio`` en el cuerpo (nuevo): necesario cuando el
       frontend y el API NO comparten Host (p. ej. Angular en
       ``gimx.tuapp.com`` pegando a ``api.tuapp.com``) -- en ese caso
       ``request.tenant`` es ``None`` (el Host del API no tiene subdominio
       de tenant) y sin este campo el login sería imposible.
    2. Subdominio del Host, resuelto por ``TenantMiddleware`` en
       ``request.tenant`` (comportamiento previo, se mantiene como
       respaldo).

    CRÍTICO (Parte A3 del encargo): ``/api/auth/login/`` NO está en
    ``TENANT_EXEMPT_PATHS`` (ver comentario en ``settings/base.py``), así
    que CUANDO el Host resuelve un tenant, ``TenantMiddleware`` ya abrió
    ``tenant_context`` alrededor de TODA la petición (incluida esta vista).
    Pero cuando el Host NO resuelve ningún tenant (``api.tuapp.com``) y el
    tenant sale del campo del cuerpo, el middleware NO abrió ninguna
    transacción de tenant -- y tanto la autenticación (SELECT sobre
    `usuarios`, RLS+FORCE) como ``update_last_login`` (UPDATE sobre la misma
    tabla, disparado dentro de ``TokenObtainPairSerializer.validate()``)
    necesitan ``app.tenant_id`` fijado. Por eso esta vista abre su propio
    ``tenant_context`` envolviendo TODA la llamada a ``super().post()``
    (autenticación + emisión del token + update_last_login) -- salvo que
    ``_transaccion_tenant_ya_abierta`` detecte que el middleware ya lo hizo
    para este mismo tenant, en cuyo caso no se abre una segunda vez.
    """
    serializer_class = LoginSerializer
    permission_classes = [AllowAny]
    throttle_classes = [LoginPorIPThrottle, LoginPorCorreoThrottle]

    def post(self, request, *args, **kwargs):
        tenant, error = _resolver_tenant_login_register(request)
        if error is not None:
            return error

        # TenantAuthBackend.authenticate() (invocado dentro de
        # super().post() -> serializer.is_valid() -> validate() ->
        # authenticate()) lee `request.tenant_id` -- hay que fijarlo AQUÍ,
        # antes de delegar, para que el subdominio explícito del cuerpo
        # tenga efecto (si no, se quedaría con lo que resolvió el
        # middleware, que puede ser None).
        request.tenant = tenant
        request.tenant_id = tenant.id

        if _transaccion_tenant_ya_abierta(tenant.id):
            respuesta = super().post(request, *args, **kwargs)
            self._anotar_en_auditoria(request, tenant, respuesta)
            return respuesta

        with tenant_context(tenant.id):
            respuesta = super().post(request, *args, **kwargs)
            # DENTRO del contexto: `auditoria` tiene RLS, y fuera de la
            # transacción que fija `app.tenant_id` el INSERT no pasaría.
            self._anotar_en_auditoria(request, tenant, respuesta)
            return respuesta

    @staticmethod
    def _anotar_en_auditoria(request, tenant, respuesta):
        """Deja constancia de un inicio de sesión (RF-02).

        La acción ``login`` existía en el modelo desde el principio y no la
        escribía nadie, así que no había forma de saber quién entró al sistema
        ni cuándo. Con la IP, además, se distingue al empleado que entra desde
        el mostrador del que entra desde su casa de madrugada.

        Solo los intentos CORRECTOS. Un fallo no dice gran cosa —lo más
        habitual es una contraseña mal tecleada— y la fuerza bruta ya la corta
        el limitador de intentos, que es la defensa de verdad. Anotar cada
        error llenaría la traza de ruido y enterraría lo que sí importa.

        Nunca revienta el login: si la traza falla, el usuario entra igual.
        Cambiar eso significaría que un problema al escribir un registro deja
        al gimnasio sin poder abrir.
        """
        if respuesta.status_code != 200:
            return

        try:
            correo = (request.data.get('correo') or '').strip().lower()
            usuario = Usuario.objects.filter(correo__iexact=correo).only('id').first()
            if usuario is None:
                return

            registrar_auditoria(
                tenant_id=tenant.id,
                usuario_id=usuario.id,
                # Un inicio de sesión no ocurre en una sede: se elige después.
                sede_id=None,
                entidad='usuarios',
                entidad_id=usuario.id,
                accion=Auditoria.AccionAuditoria.LOGIN,
                valor_anterior=None,
                valor_nuevo=None,
                ip=_ip_de(request),
            )
        except Exception:  # noqa: BLE001
            logger.warning('No se pudo registrar el inicio de sesión en auditoría.',
                           exc_info=True)


class RegisterView(MensajeThrottleEnEspanolMixin, generics.CreateAPIView):
    """Registro de nuevos usuarios DENTRO del tenant resuelto (subdominio
    del cuerpo, con el subdominio del Host como respaldo -- ver
    ``_resolver_tenant_login_register``).

    Exige un tenant resuelto: sin él, 400 -- no existe un usuario "sin
    gimnasio".

    ## Ya NO es AllowAny

    Lo fue, marcado como "pendiente de restringir". Abierto significaba que
    cualquiera que conociera un subdominio podía crearse una cuenta dentro de
    ese gimnasio: el throttle por IP limitaba el ritmo, no el hecho. Ahora
    dar de alta a un compañero es lo que siempre debió ser -- una operación
    del administrador del gimnasio, con ``config.usuarios``.

    ## Relación con ``POST /api/usuarios/``

    Los dos crean un usuario del gimnasio y los dos exigen el mismo permiso.
    La diferencia está en la contraseña: aquí la ELIGE quien llama, y en
    ``/api/usuarios/`` la genera el servidor y se enseña una sola vez.

    La pantalla de gestión de usuarios usa ``/api/usuarios/``, que es el
    camino recomendado. Este endpoint se conserva porque es el único que
    permite fijar una contraseña concreta (útil para sembrar entornos y para
    las pruebas de aislamiento), y porque su batería de pruebas cubre
    propiedades que conviene no perder: que ya no es anónimo, que está
    limitado por intentos y que no deja crear usuarios en otro tenant.

    El alta de GIMNASIOS es otra cosa distinta y vive fuera de aquí: la hace
    el proveedor (``crear_tenant`` / panel de plataforma), no este endpoint.

    Se conserva el throttle por IP: sigue siendo útil frente a un token
    robado que intente crear cuentas en masa.
    """
    serializer_class = RegisterSerializer
    permission_classes = [TienePermiso]
    permiso_requerido = 'config.usuarios'
    throttle_classes = [LoginPorIPThrottle]

    def create(self, request, *args, **kwargs):
        # El tenant es SIEMPRE el de quien pide el alta, nunca el que venga en
        # el cuerpo. Antes se resolvía del cuerpo/Host porque el endpoint era
        # anónimo y no había otra forma; ahora hay usuario autenticado, y
        # seguir mirando el cuerpo permitiría que el administrador del
        # gimnasio A creara usuarios dentro del gimnasio B mandando otro
        # `subdominio`.
        tenant = request.user.tenant

        request.tenant = tenant
        request.tenant_id = tenant.id

        serializer = self.get_serializer(data=request.data)

        def _validar_y_guardar():
            # Envuelve TANTO la validación (validate_correo consulta
            # `usuarios`, el PrimaryKeyRelatedField de `rol` consulta
            # `roles`) COMO el guardado dentro del mismo tenant_context:
            # ambas tablas tienen RLS con FORCE, y esta ruta es exenta
            # (TenantMiddleware no abre tenant_context para ella). Sin
            # esto, is_valid()/save() verían siempre 0 filas o violarían la
            # política WITH CHECK del INSERT.
            serializer.is_valid(raise_exception=True)
            return serializer.save()

        # '/api/auth/register/' SIEMPRE está en TENANT_EXEMPT_PATHS (a
        # diferencia de login), así que el middleware NUNCA abre
        # tenant_context para esta ruta -- pero se comprueba igual, por
        # coherencia con _resolver_tenant_login_register y por si el día de
        # mañana deja de estar exenta.
        if _transaccion_tenant_ya_abierta(tenant.id):
            usuario = _validar_y_guardar()
        else:
            with tenant_context(tenant.id):
                usuario = _validar_y_guardar()

        refresh = RefreshToken.for_user(usuario)
        refresh['tenant_id'] = usuario.tenant_id
        data = {
            'access': str(refresh.access_token),
            'refresh': str(refresh),
            'user': UsuarioSerializer(usuario).data,
        }
        headers = self.get_success_headers(serializer.data)
        return Response(data, status=status.HTTP_201_CREATED, headers=headers)


class RefreshView(MensajeThrottleEnEspanolMixin, TokenRefreshView):
    """Renueva el access token, fijando antes el tenant del propio refresh token.

    Parte A: throttle por IP (reutiliza el scope ``login_ip``: no hay un
    correo que leer de un cuerpo que solo trae ``refresh``, así que el
    throttle por correo no aplicaría aquí de todas formas).

    Hace falta envolver la vista de simplejwt porque su serializer verifica
    que el usuario siga existiendo y activo::

        user := get_user_model().objects.get(id=user_id)

    y ``usuarios`` tiene RLS con FORCE. Esta ruta está exenta del middleware,
    así que sin fijar ``app.tenant_id`` esa consulta devuelve cero filas y
    revienta con ``Usuario.DoesNotExist``: un 500, y la sesión del usuario
    imposible de renovar en cuanto caduca el access token.

    El tenant sale del claim que el propio refresh token lleva firmado, así
    que no depende del Host ni de nada que controle el cliente.

    Si el token no es válido o no trae el claim, se delega en simplejwt sin
    abrir transacción: ya responde 401 con su propio mensaje.
    """
    throttle_classes = [LoginPorIPThrottle]

    def post(self, request, *args, **kwargs):
        tenant_id = self._tenant_id_del_refresh(request)

        if tenant_id is None:
            return super().post(request, *args, **kwargs)

        try:
            with tenant_context(tenant_id):
                return super().post(request, *args, **kwargs)
        except Usuario.DoesNotExist:
            # El usuario fue eliminado o quedó fuera del alcance del tenant.
            # Es un 401 (hay que volver a autenticarse), no un error del
            # servidor.
            return Response(
                {'detail': 'La sesión ya no es válida. Vuelve a iniciar sesión.'},
                status=status.HTTP_401_UNAUTHORIZED,
            )

    @staticmethod
    def _tenant_id_del_refresh(request):
        """Lee el claim ``tenant_id`` del refresh token recibido en el cuerpo.

        No valida el token aquí: de eso se encarga el serializer. Solo se
        necesita saber en qué tenant buscar al usuario. Un token corrupto o
        caducado devuelve ``None`` y sigue el camino normal (401).
        """
        if not hasattr(request.data, 'get'):
            return None
        crudo = request.data.get('refresh')
        if not crudo:
            return None
        try:
            return RefreshToken(crudo).payload.get('tenant_id')
        except Exception:
            # Deliberadamente amplio: cualquier problema al leer el token
            # (caducado, revocado, malformado) solo significa que no podemos
            # adelantar el tenant. Nunca debe tumbar la petición: el
            # serializer de simplejwt responderá 401 con su propio mensaje.
            return None


class MeView(APIView):
    """Devuelve el contexto completo de la sesión del usuario autenticado.

    No basta con los datos del usuario: el frontend necesita además saber
    en qué sede trabaja (para registrar ventas y consultar stock), qué puede
    hacer (para no ofrecer botones que el backend va a rechazar con 403) y
    cómo se llaman su gimnasio y su rol (para mostrarlos, en vez de un id).
    Sin esto, el cliente tenía que adivinar la sede por configuración y no
    podía resolver permisos en absoluto.

    Los campos originales del usuario se mantienen en la raíz para no romper
    a quien ya consumía esta respuesta; lo nuevo se añade al lado.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from apps.core.permissions import _codigos_permiso_del_rol

        usuario = request.user
        datos = dict(UsuarioSerializer(usuario).data)

        rol = usuario.rol
        tenant = usuario.tenant

        # Las sedes que este usuario puede VER, que no siempre son en las que
        # trabaja: el dueño (`config.sedes`) ve el gimnasio entero aunque solo
        # esté asignado a la sede inicial. Si aquí se devolvieran solo sus
        # asignaciones, el selector de los informes le ofrecería una sola sede
        # mientras el backend le permite consultarlas todas.
        #
        # Es la MISMA regla que aplica `apps.core.sedes` al acotar la lectura:
        # dos fuentes distintas acabarían discrepando.
        from apps.core.sedes import sedes_visibles
        from apps.organizacion.models import Sede, UsuarioSede

        permitidas = sedes_visibles(request)
        consulta = (
            Sede.objects.filter(activa=True)
            if permitidas is None
            else Sede.objects.filter(id__in=permitidas)
        )

        # ORDEN CRÍTICO: primero las sedes donde el usuario TRABAJA
        # (`usuarios_sedes`), después el resto.
        #
        # El frontend toma `sedes[0]` como sede activa, y de ella dependen el
        # punto de venta, la asistencia y el inventario. Ordenar solo por
        # nombre hacía que el dueño —que ve todas— entrara a la primera
        # alfabéticamente: con "Sede Principal" y "sede norte", aterrizaba en
        # Norte y vendía allí sin enterarse.
        propias = set(
            UsuarioSede.objects.filter(usuario=usuario).values_list('sede_id', flat=True),
        )
        sedes = [
            {'id': sede.id, 'nombre': sede.nombre}
            for sede in sorted(
                consulta,
                key=lambda s: (0 if s.id in propias else 1, s.nombre.lower()),
            )
        ]

        datos.update({
            'rol_nombre': rol.nombre if rol else None,
            'tenant': {
                'id': tenant.id,
                'nombre_comercial': tenant.nombre_comercial,
                'subdominio': str(tenant.subdominio),
                # Días que le quedan de acceso al gimnasio, para poder
                # avisarle ANTES de que se corte. `None` = sin límite.
                #
                # Lo cuenta el servidor y no el navegador: es el mismo reloj
                # que aplica el corte, y restar fechas en el cliente daría un
                # día de más o de menos en un equipo con la hora mal puesta
                # -- justo el día en que el aviso importa.
                'dias_de_acceso': (
                    (tenant.acceso_hasta - hoy_del_gimnasio(tenant)).days
                    if tenant.acceso_hasta else None
                ),
                'acceso_hasta': (
                    tenant.acceso_hasta.isoformat() if tenant.acceso_hasta else None
                ),
            },
            'sedes': sedes,
            # Códigos de permiso del rol, para que la interfaz pueda ocultar
            # lo que este usuario no puede hacer. La autorización real la
            # sigue imponiendo el backend: esto es usabilidad, no seguridad.
            'permisos': sorted(_codigos_permiso_del_rol(rol.id)) if rol else [],
        })
        return Response(datos)


class CambiarPasswordView(APIView):
    """``POST /api/auth/cambiar-password/``: el usuario cambia SU contraseña.

    ## Las demás sesiones se cierran

    Quien cambia su contraseña muchas veces lo hace porque cree que alguien
    más la tiene. Dejar vivas las sesiones abiertas en otros dispositivos
    convertiría el cambio en un gesto decorativo, así que se invalidan todos
    sus refresh tokens y se le devuelve una pareja nueva para la sesión
    actual: sigue dentro donde está, y fuera en todo lo demás.

    Los ACCESS tokens ya emitidos siguen siendo válidos hasta que caduquen
    (son autocontenidos, no se consultan contra la base). La ventana es corta
    y cerrarla exigiría verificar cada petición contra la base, que es
    precisamente lo que un JWT evita.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        entrada = CambiarPasswordSerializer(data=request.data, context={'request': request})
        entrada.is_valid(raise_exception=True)

        usuario = request.user
        usuario.set_password(entrada.validated_data['password_nueva'])
        usuario.save(update_fields=['password'])

        for outstanding in OutstandingToken.objects.filter(user=usuario):
            # get_or_create y no create: un refresh ya usado para cerrar
            # sesión puede estar en la lista negra, y un duplicado violaría
            # la restricción única de `token_blacklist_blacklistedtoken`.
            BlacklistedToken.objects.get_or_create(token=outstanding)

        refresh = RefreshToken.for_user(usuario)
        refresh['tenant_id'] = usuario.tenant_id
        return Response({
            'detail': 'Contraseña actualizada. Se cerraron las demás sesiones.',
            'access': str(refresh.access_token),
            'refresh': str(refresh),
        })


class LogoutView(APIView):
    """Invalida (blacklist) el refresh token recibido para cerrar la sesión."""
    permission_classes = [AllowAny]

    def post(self, request):
        refresh_token = request.data.get('refresh')
        if not refresh_token:
            return Response(
                {'detail': 'Se requiere el token "refresh" para cerrar sesión.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            token = RefreshToken(refresh_token)
            token.blacklist()
        except TokenError:
            return Response(
                {'detail': 'El token "refresh" es inválido o ya expiró.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response({'detail': 'Sesión cerrada.'}, status=status.HTTP_200_OK)
