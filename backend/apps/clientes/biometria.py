"""Cifrado de las plantillas biométricas (RF-15, Ley 1581).

## Por qué se cifra en la aplicación y no en la base

``HuellaCliente.plantilla_cifrada`` lo dice desde el diseño: *"Cifrada en la
aplicación antes de llegar a la base de datos. La base nunca ve el valor en
claro; una copia de seguridad filtrada no expone biometría."*

Esa es la propiedad que se busca. Un volcado de PostgreSQL —el que hace
Railway cada noche, el que se descarga alguien con acceso al panel de
hosting— contiene bytes ilegibles sin la clave, que vive en el entorno de la
aplicación y NO en la base.

Cifrar dentro de PostgreSQL (pgcrypto) no daría eso: la clave acabaría en
una consulta y, por tanto, en los registros del servidor.

## La clave

``BIOMETRIA_KEY``, una clave Fernet en el entorno. Generarla:

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

**Si esa clave se pierde, las plantillas son IRRECUPERABLES y hay que
reenrolar a todos los socios.** No es un secreto que se pueda rotar a la
ligera: rotarlo exige descifrar con la vieja y volver a cifrar con la nueva,
en una migración de datos. Guárdala como guardas la del panel.

Que sea irrecuperable es deliberado y no un defecto: una plantilla biométrica
recuperable por el proveedor sería exactamente lo que la ley intenta evitar.

## Qué NO se guarda

La IMAGEN de la huella no se almacena nunca, ni cifrada. Solo la plantilla
—el conjunto de rasgos que extrae el SDK—, que no permite reconstruir el
dedo. Y de un intento fallido no se guarda nada más que el hecho y su
calidad: conservar biometría de alguien sin identificar no tendría base
legal.
"""
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

#: ``(clave, Fernet)``. Se guarda junto a la clave con la que se construyó, no
#: a secas: un caché que ignora el valor actual de ``BIOMETRIA_KEY`` mentiría
#: en cuanto la clave cambiara, y seguiría diciendo que la biometría está
#: configurada después de quitarla.
_FERNET = (None, None)


def _fernet():
    """Instancia perezosa y cacheada por clave.

    Perezosa a propósito: si se construyera al importar, un proyecto sin
    ``BIOMETRIA_KEY`` no arrancaría aunque no usara biometría, y el módulo lo
    importan las vistas de clientes.
    """
    global _FERNET

    from cryptography.fernet import Fernet

    clave = getattr(settings, 'BIOMETRIA_KEY', '') or ''

    clave_cacheada, instancia = _FERNET
    if instancia is not None and clave_cacheada == clave:
        return instancia

    if not clave:
        raise ImproperlyConfigured(
            'Falta BIOMETRIA_KEY en el entorno: sin ella no se pueden guardar '
            'ni leer huellas. Genérala con: python -c "from cryptography.fernet '
            'import Fernet; print(Fernet.generate_key().decode())"',
        )

    try:
        instancia = Fernet(clave.encode() if isinstance(clave, str) else clave)
    except (ValueError, TypeError) as exc:
        raise ImproperlyConfigured(
            'BIOMETRIA_KEY no es una clave Fernet válida (32 bytes en base64 '
            'url-safe). Genera una nueva en vez de inventarla a mano.',
        ) from exc

    _FERNET = (clave, instancia)
    return instancia


def cifrar_plantilla(plantilla_bytes):
    """Cifra la plantilla que llega del SDK. Devuelve bytes para la columna."""
    if not plantilla_bytes:
        raise ValueError('La plantilla está vacía.')
    return _fernet().encrypt(bytes(plantilla_bytes))


def descifrar_plantilla(cifrado):
    """Devuelve la plantilla en claro, para mandársela al agente.

    Solo debe llamarse al servir la sincronización del agente, y el resultado
    no debe registrarse en ningún log.
    """
    return _fernet().decrypt(bytes(cifrado))


def hay_clave_configurada():
    """``True`` si el entorno tiene una clave utilizable.

    Sirve para que la API pueda responder "la biometría no está configurada
    en este servidor" con un mensaje claro, en vez de reventar con un 500 la
    primera vez que alguien intente enrolar.
    """
    try:
        _fernet()
    except ImproperlyConfigured:
        return False
    return True
