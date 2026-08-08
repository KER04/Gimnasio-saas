"""API de biometría (RF-15): enrolamiento, lectores y el agente del mostrador.

## Las dos audiencias

1. **Personas**, con su JWT: enrolan huellas desde la ficha del cliente y
   registran lectores. Exigen ``clientes.biometria`` o ``config.sedes``.
2. **El agente del mostrador**, con el token de su lector: sincroniza las
   plantillas de SU sede, reporta asistencias y reporta intentos fallidos.
   Ver ``auth_dispositivo``.

Están en el mismo módulo porque son las dos mitades de lo mismo, pero no
comparten ni autenticación ni permisos.

## Dónde se compara

En el mostrador, no aquí. El agente descarga las plantillas de su sede y hace
la identificación 1:N localmente: así el check-in es instantáneo y sigue
funcionando si se cae internet, que a las seis de la mañana con fila en la
puerta es la diferencia entre abrir y no abrir.

El servidor nunca recibe una captura: recibe "reconocí al cliente 42" o "no
reconocí a nadie".
"""
import base64

from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.asistencia.models import Asistencia, IntentoBiometricoFallido
from apps.auditoria.models import Auditoria
from apps.auditoria.services import registrar_auditoria
from apps.core.fechas import hoy_de_la_peticion
from apps.core.permissions import TienePermiso
from apps.core.sedes import acotar_por_sede

from .auth_dispositivo import AutenticacionDispositivo, EsDispositivo, nuevo_token
from .biometria import cifrar_plantilla, descifrar_plantilla, hay_clave_configurada
from .models import AutorizacionDatos, Cliente, DispositivoBiometrico, HuellaCliente
from .serializers_biometria import (
    AsistenciaPorHuellaSerializer,
    AutorizacionBiometricaSerializer,
    DispositivoSerializer,
    EnrolarHuellaSerializer,
    HuellaSerializer,
    IntentoFallidoSerializer,
    PlantillaSincronizadaSerializer,
)


def _sin_clave():
    """Respuesta cuando el servidor no tiene ``BIOMETRIA_KEY``.

    Se responde con un mensaje que se entiende en vez de dejar que reviente
    con un 500 la primera vez que alguien pone el dedo.
    """
    return Response(
        {
            'detail': (
                'La biometría no está configurada en este servidor: falta la clave '
                'de cifrado. Contacta con el proveedor.'
            ),
        },
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


class HuellasClienteViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """``/api/clientes/{cliente_id}/huellas/`` (``clientes.biometria``).

    Listar dice qué dedos hay tomados; NUNCA devuelve la plantilla. Borrar es
    borrado REAL, no lógico: si un socio revoca su autorización, el dato
    biométrico tiene que desaparecer, no quedarse marcado.
    """

    permission_classes = [TienePermiso]
    permiso_requerido = 'clientes.biometria'
    serializer_class = HuellaSerializer

    def _cliente(self):
        # RLS ya acota al gimnasio; un id de otro no existe aquí.
        return Cliente.objects.filter(
            pk=self.kwargs['cliente_id'], eliminado_en__isnull=True,
        ).first()

    def get_queryset(self):
        return HuellaCliente.objects.filter(
            cliente_id=self.kwargs['cliente_id'],
        ).order_by('dedo')

    def create(self, request, *args, **kwargs):
        if not hay_clave_configurada():
            return _sin_clave()

        cliente = self._cliente()
        if cliente is None:
            return Response({'detail': 'Cliente no encontrado.'}, status=status.HTTP_404_NOT_FOUND)

        entrada = EnrolarHuellaSerializer(data=request.data, context={'cliente': cliente})
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data

        # `uq_huellas_cliente_dedo`: reenrolar el mismo dedo SUSTITUYE al
        # anterior en vez de fallar. Es lo que se quiere -- se reenrola
        # justamente cuando la captura vieja no funciona bien.
        with transaction.atomic():
            HuellaCliente.objects.filter(cliente=cliente, dedo=datos['dedo']).delete()
            huella = HuellaCliente.objects.create(
                tenant_id=request.tenant_id,
                cliente=cliente,
                dedo=datos['dedo'],
                plantilla_cifrada=cifrar_plantilla(datos['plantilla']),
                calidad=datos['calidad'],
                **({'formato': datos['formato']} if datos.get('formato') else {}),
            )

        return Response(HuellaSerializer(huella).data, status=status.HTTP_201_CREATED)

    def destroy(self, request, *args, **kwargs):
        """Borrado REAL. Un dato biométrico revocado debe desaparecer."""
        huella = self.get_object()
        huella.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AutorizacionBiometricaView(APIView):
    """``POST /api/clientes/{id}/autorizacion-biometrica/`` (``clientes.biometria``).

    ## Por qué hacía falta

    La autorización biométrica solo se podía registrar AL CREAR el cliente
    (``ClienteSerializer.create``). Eso dejaba a todos los socios ya
    existentes —es decir, a todos los del gimnasio el día que se instala un
    lector— sin forma de autorizar nada y, por tanto, sin forma de enrolarse
    jamás. Y la ley no funciona así en el otro sentido tampoco: una
    autorización se puede RETIRAR cuando el titular quiera, y hasta ahora no
    había manera de retirarla.

    ## Retirarla borra las huellas

    No las marca: las borra. Retirar el consentimiento sobre un dato sensible
    obliga a dejar de tratarlo, y conservar la plantilla "por si acaso" sería
    exactamente lo que el titular acaba de prohibir. Se responde cuántas se
    eliminaron para que quien atiende al socio pueda decírselo.

    Queda en la auditoría en los dos sentidos: es una de esas cosas que
    alguien puede tener que demostrar años después.
    """

    permission_classes = [TienePermiso]
    permiso_requerido = 'clientes.biometria'

    def post(self, request, cliente_id):
        cliente = Cliente.objects.filter(pk=cliente_id, eliminado_en__isnull=True).first()
        if cliente is None:
            return Response({'detail': 'Cliente no encontrado.'}, status=status.HTTP_404_NOT_FOUND)

        entrada = AutorizacionBiometricaSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        otorgada = entrada.validated_data['otorgada']

        with transaction.atomic():
            anterior = cliente.autorizaciones.filter(
                tipo=AutorizacionDatos.TipoAutorizacion.BIOMETRIA,
            ).first()
            estado_anterior = bool(anterior and anterior.otorgada and anterior.revocada_en is None)

            AutorizacionDatos.objects.update_or_create(
                cliente=cliente,
                tipo=AutorizacionDatos.TipoAutorizacion.BIOMETRIA,
                defaults={
                    'tenant_id': request.tenant_id,
                    'otorgada': otorgada,
                    'fecha': hoy_de_la_peticion(request),
                    # Otorgarla de nuevo limpia la revocación anterior: es una
                    # autorización nueva, no la resurrección de la vieja.
                    'revocada_en': None if otorgada else timezone.now(),
                },
            )

            huellas_eliminadas = 0
            if not otorgada:
                huellas_eliminadas, _ = HuellaCliente.objects.filter(cliente=cliente).delete()

            registrar_auditoria(
                tenant_id=request.tenant_id,
                usuario_id=request.user.id,
                sede_id=None,
                entidad='autorizaciones_datos',
                entidad_id=cliente.id,
                accion=Auditoria.AccionAuditoria.AUTORIZAR,
                valor_anterior={'autorizacion_biometria': estado_anterior},
                valor_nuevo={
                    'autorizacion_biometria': otorgada,
                    'huellas_eliminadas': huellas_eliminadas,
                },
            )

        return Response({
            'otorgada': otorgada,
            'huellas_eliminadas': huellas_eliminadas,
        })


class DispositivoBiometricoViewSet(viewsets.ModelViewSet):
    """``/api/dispositivos-biometricos/`` (``config.sedes``).

    Registrar un lector devuelve su token UNA vez: es lo que se pega en la
    configuración del agente. De la base solo sale su hash, así que si se
    pierde hay que generar otro -- igual que con las contraseñas.
    """

    permission_classes = [TienePermiso]
    permiso_requerido = 'config.sedes'
    serializer_class = DispositivoSerializer

    def get_queryset(self):
        # Acotado a las sedes del usuario, como el resto de la operación.
        return acotar_por_sede(
            self.request,
            DispositivoBiometrico.objects.select_related('sede').order_by('sede__nombre', 'nombre'),
        )

    def create(self, request, *args, **kwargs):
        entrada = self.get_serializer(data=request.data)
        entrada.is_valid(raise_exception=True)

        token, token_hash = nuevo_token(request.tenant_id)
        dispositivo = entrada.save(tenant_id=request.tenant_id, token_hash=token_hash)

        return Response(
            {
                **DispositivoSerializer(dispositivo).data,
                # Única vez que este token existe fuera de su hash.
                'token': token,
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=['post'], url_path='regenerar-token')
    def regenerar_token(self, request, pk=None):
        """Nuevo token para un lector. El anterior deja de servir en el acto,
        así que el agente hay que reconfigurarlo."""
        dispositivo = self.get_object()
        token, dispositivo.token_hash = nuevo_token(request.tenant_id)
        dispositivo.save(update_fields=['token_hash'])
        return Response({**DispositivoSerializer(dispositivo).data, 'token': token})

    def destroy(self, request, *args, **kwargs):
        """Baja lógica: `IntentoBiometricoFallido.dispositivo` lo referencia, y
        desactivar basta para que su token deje de valer."""
        dispositivo = self.get_object()
        dispositivo.activo = False
        dispositivo.save(update_fields=['activo'])
        return Response(status=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Endpoints del AGENTE. Autenticados por token de lector, no por persona.
# ---------------------------------------------------------------------------


class _VistaDeAgente(APIView):
    authentication_classes = [AutenticacionDispositivo]
    permission_classes = [EsDispositivo]


class SincronizarPlantillasView(_VistaDeAgente):
    """``GET /api/biometria/sincronizar/``: las plantillas que el lector debe
    poder reconocer.

    Van en claro (base64) porque el agente necesita compararlas sin conexión.
    Viajan por HTTPS y solo hacia un lector que se autenticó con su token.

    Se mandan las de TODO el gimnasio, no solo las de la sede del lector: un
    socio pertenece al gimnasio y puede entrenar donde quiera, así que acotar
    por sede dejaría fuera a quien se inscribió en otra y hoy viene a esta.
    Es la misma regla que ya siguen los clientes en el resto del sistema.

    Solo de clientes ACTIVOS y no eliminados: un socio dado de baja no debe
    poder abrir la puerta, y dejar su plantilla en el mostrador sería
    conservar un dato sensible sin motivo.
    """

    def get(self, request):
        if not hay_clave_configurada():
            return _sin_clave()

        dispositivo = request.user.dispositivo

        # Clientes de la SEDE del lector. `sede_origen` es donde se
        # inscribieron; un socio puede entrenar en cualquier sede, así que se
        # mandan todos los del gimnasio -- acotar por sede aquí dejaría fuera
        # a quien se inscribió en otra y hoy entrena aquí.
        huellas = (
            HuellaCliente.objects
            .filter(cliente__activo=True, cliente__eliminado_en__isnull=True)
            .select_related('cliente')
            .order_by('cliente_id', 'dedo')
        )

        filas = []
        for huella in huellas:
            filas.append({
                'cliente_id': huella.cliente_id,
                'cliente_nombre': huella.cliente.nombre,
                'huella_id': huella.id,
                'dedo': huella.dedo,
                'formato': huella.formato,
                'plantilla': base64.b64encode(
                    descifrar_plantilla(huella.plantilla_cifrada),
                ).decode(),
            })

        dispositivo.ultima_sincronizacion = timezone.now()
        dispositivo.save(update_fields=['ultima_sincronizacion'])

        return Response({
            'sede': {'id': dispositivo.sede_id, 'nombre': dispositivo.sede.nombre},
            'sincronizado_en': dispositivo.ultima_sincronizacion.isoformat(),
            'plantillas': PlantillaSincronizadaSerializer(filas, many=True).data,
        })


class AsistenciaPorHuellaView(_VistaDeAgente):
    """``POST /api/biometria/asistencia/``: el agente reconoció a alguien.

    Se delega en el MISMO servicio que la asistencia manual, para que el
    antipassback, la validación de membresía y el resto de reglas sean
    idénticas: una entrada por huella no puede saltarse lo que una entrada
    por cédula respeta.
    """

    def post(self, request):
        entrada = AsistenciaPorHuellaSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)

        dispositivo = request.user.dispositivo
        cliente = Cliente.objects.filter(
            pk=entrada.validated_data['cliente'], eliminado_en__isnull=True, activo=True,
        ).first()
        if cliente is None:
            return Response(
                {'detail': 'Ese cliente no existe o está inactivo.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        from apps.asistencia.services import AsistenciaError, registrar_asistencia

        try:
            asistencia = registrar_asistencia(
                tenant=request.tenant,
                # El lector no es una persona: no hay usuario que opere el
                # mostrador, y la sede sale del propio lector.
                usuario=None,
                sede_id=dispositivo.sede_id,
                metodo=Asistencia.MetodoAsistencia.HUELLA,
                cliente_id=cliente.id,
                fecha_hora=entrada.validated_data.get('fecha_hora'),
                registrado_offline=entrada.validated_data['registrado_offline'],
            )
        except AsistenciaError as exc:
            # Membresía vencida, antipassback... El agente lo enseña en
            # pantalla para que el socio sepa por qué no pasa.
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'asistencia_id': asistencia.id,
                'cliente_nombre': cliente.nombre,
                'fecha_hora': asistencia.fecha_hora.isoformat(),
            },
            status=status.HTTP_201_CREATED,
        )


class IntentoFallidoView(_VistaDeAgente):
    """``POST /api/biometria/intento-fallido/``: no se reconoció a nadie.

    No se manda la captura, ni se guarda: conservar biometría de alguien sin
    identificar no tendría base legal. Queda el hecho y la calidad, que es lo
    que permite detectar que un sensor se está ensuciando antes de que la
    gente empiece a quejarse.
    """

    def post(self, request):
        entrada = IntentoFallidoSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)

        dispositivo = request.user.dispositivo
        IntentoBiometricoFallido.objects.create(
            tenant_id=request.tenant_id,
            sede_id=dispositivo.sede_id,
            dispositivo=dispositivo,
            calidad_captura=entrada.validated_data.get('calidad_captura'),
        )
        return Response(status=status.HTTP_201_CREATED)
