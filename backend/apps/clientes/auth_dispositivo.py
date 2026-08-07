"""Autenticación del agente biométrico por token de dispositivo.

## Por qué no usa el JWT del gimnasio

El agente corre desatendido en el PC del mostrador, arranca con Windows y no
tiene a nadie que escriba una contraseña. Darle las credenciales de un
usuario significaría dejar en un archivo de configuración una cuenta capaz de
vender, cobrar y ver la caja; y si ese equipo se compromete, se pierde mucho
más que el lector.

Un token propio del DISPOSITIVO solo abre tres puertas —sincronizar las
plantillas de su sede, reportar una asistencia y reportar un intento
fallido— y se revoca desactivando ese lector, sin tocar a ninguna persona.

## El token nunca se guarda en claro

En la base vive ``token_hash``, igual que una contraseña. El token se enseña
UNA vez al registrar el lector y no se puede volver a consultar: si se
pierde, se genera otro. Comprobar cuál es exige recorrer los dispositivos
activos del gimnasio, que son unos pocos por sede.
"""
import secrets

from django.contrib.auth.hashers import check_password, make_password
from rest_framework import authentication, exceptions, permissions

from .models import DispositivoBiometrico

#: Prefijo del encabezado, para no confundirlo con el Bearer de las personas.
ESQUEMA = 'Dispositivo'


def generar_token(tenant_id):
    """Token de un lector, con la forma ``<tenant_id>.<secreto>``.

    ## Por qué el gimnasio va DENTRO del token

    ``TenantMiddleware`` resuelve el gimnasio del claim de un JWT, de la
    sesión o del subdominio del Host. El agente no manda ninguna de las tres:
    su credencial no es un JWT, no tiene sesión, y con un dominio único —el
    que da Railway hasta que haya uno propio con comodín— tampoco hay
    subdominio del que deducirlo. Sin gimnasio resuelto, RLS no devuelve
    ningún lector y el token jamás validaría.

    Llevarlo en el token es seguro porque el token ES la credencial: quien lo
    tiene ya demuestra pertenecer a ese gimnasio, y el secreto sigue
    verificándose contra su hash. No es una cabecera que el cliente pueda
    inventarse, como sí lo era ``X-Tenant``.

    32 bytes url-safe para el secreto: no se teclea a mano, se pega en la
    configuración del agente, así que se prefiere longitud a comodidad.
    """
    return f'{tenant_id}.{secrets.token_urlsafe(32)}'


def partir_token(token):
    """Separa ``<tenant_id>.<secreto>``. Devuelve ``(None, None)`` si no tiene
    esa forma: un token mal formado se trata como uno inválido, sin reventar."""
    tenant_str, _, secreto = token.partition('.')
    if not secreto or not tenant_str.isdigit():
        return None, None
    return int(tenant_str), secreto


def nuevo_token(tenant_id):
    """Devuelve ``(token_completo, hash)`` para un lector.

    En una sola función a propósito: lo que se guarda es el hash del SECRETO,
    no el del token completo, y tenerlo separado invitaba a hashear el token
    entero y dejar un lector que nunca podría autenticarse.
    """
    token = generar_token(tenant_id)
    _tenant_id, secreto = partir_token(token)
    return token, make_password(secreto)


class DispositivoAutenticado:
    """Lo que queda en ``request.user`` cuando quien llama es un lector.

    NO es un ``Usuario``: un lector no es una persona y no debe poder pasar
    por una. Se expone lo mínimo para que las vistas sepan de qué sede y qué
    gimnasio se trata, y ``is_authenticated`` para que DRF lo acepte.
    """

    is_authenticated = True

    def __init__(self, dispositivo):
        self.dispositivo = dispositivo
        self.tenant_id = dispositivo.tenant_id
        self.sede_id = dispositivo.sede_id

    def __str__(self):
        return f'Lector {self.dispositivo.nombre}'


class AutenticacionDispositivo(authentication.BaseAuthentication):
    """``Authorization: Dispositivo <token>``."""

    def authenticate(self, request):
        encabezado = request.META.get('HTTP_AUTHORIZATION', '')
        if not encabezado.startswith(f'{ESQUEMA} '):
            # Sin este esquema no es asunto nuestro: se deja que lo intente
            # la siguiente clase de autenticación.
            return None

        token = encabezado[len(ESQUEMA) + 1:].strip()
        if not token:
            raise exceptions.AuthenticationFailed('Falta el token del lector.')

        _tenant_id, secreto = partir_token(token)
        if secreto is None:
            raise exceptions.AuthenticationFailed('Token de lector mal formado.')

        # El gimnasio ya lo fijó `TenantMiddleware` leyendo el mismo token, así
        # que RLS acota esta consulta a sus lectores. Se comparan los hashes de
        # los activos: son unos pocos por sede.
        for dispositivo in DispositivoBiometrico.objects.filter(activo=True).select_related('sede'):
            if check_password(secreto, dispositivo.token_hash):
                return (DispositivoAutenticado(dispositivo), None)

        raise exceptions.AuthenticationFailed(
            'Token de lector no válido o lector desactivado.',
        )

    def authenticate_header(self, request):
        return ESQUEMA


class EsDispositivo(permissions.BasePermission):
    """Solo pasa un lector autenticado.

    Se comprueba el TIPO y no `is_authenticated`: si bastara con eso, el
    token de cualquier usuario del gimnasio abriría la sincronización de
    plantillas, que es justo lo que no debe pasar.
    """

    message = 'Este endpoint es solo para lectores biométricos.'

    def has_permission(self, request, view):
        return isinstance(getattr(request, 'user', None), DispositivoAutenticado)
