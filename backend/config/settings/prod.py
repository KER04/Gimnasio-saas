"""Settings de producción.

Para usarlos hay que fijar ``DJANGO_SETTINGS_MODULE=config.settings.prod`` en
el entorno: tanto ``manage.py`` como ``config/wsgi.py`` traen
``config.settings.dev`` como valor por defecto, así que un despliegue que no
la defina arrancaría con la configuración de DESARROLLO sin avisar de nada.
"""

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F401,F403
from .base import env

# Apagado salvo que el entorno diga lo contrario.
#
# Estuvo fijado a `True` a mano desde el commit "debug temporal a true", y un
# temporal que nadie revierte deja en producción una página de error que
# enseña la traza completa, la configuración y las consultas SQL a cualquiera
# que provoque un fallo. Además, con `DEBUG` encendido Django guarda en
# memoria TODAS las consultas de cada proceso: el consumo sube solo, sin que
# nada lo explique.
#
# Se deja gobernado por el entorno para no quitar la salida de emergencia: si
# tras un despliegue algo falla y no se ve el motivo, `DJANGO_DEBUG=True` en
# las variables lo enciende un rato, sin tocar el código ni volver a
# desplegar. Apágalo en cuanto lo veas.
DEBUG = env.bool('DJANGO_DEBUG', default=False)

ALLOWED_HOSTS = env.list('DJANGO_ALLOWED_HOSTS', default=[])


# ---------------------------------------------------------------------------
# Detrás de un proxy (Railway, Render, Fly, cualquier PaaS)
# ---------------------------------------------------------------------------
#
# El proxy termina el TLS y reenvía la petición a la aplicación por HTTP
# plano. Sin esta cabecera, Django ve `request.is_secure() == False`, y como
# `SECURE_SSL_REDIRECT` está activo responde con una redirección a HTTPS...
# que el proxy vuelve a entregar por HTTP: bucle infinito de redirecciones y
# el sitio entero caído con ERR_TOO_MANY_REDIRECTS.
#
# Solo es seguro porque quien pone `X-Forwarded-Proto` es el proxy del
# proveedor, que sobrescribe lo que mande el cliente. Si algún día la
# aplicación queda expuesta SIN proxy delante, esta línea deja de ser válida:
# cualquiera podría mandar la cabecera y hacerse pasar por una conexión
# segura.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

# El origen de las peticiones POST del admin llega con el dominio real, no
# con el interno del contenedor. Sin esto, entrar al admin da 403 CSRF.
CSRF_TRUSTED_ORIGINS = env.list('DJANGO_CSRF_TRUSTED_ORIGINS', default=[])


# ---------------------------------------------------------------------------
# Que los errores dejen rastro
# ---------------------------------------------------------------------------
#
# Django trae un handler de consola para `django.request`, pero con el filtro
# `require_debug_true`: con DEBUG apagado —o sea, en producción— NO escribe
# nada. El resultado es que un 500 se responde al usuario y desaparece: los
# logs del contenedor solo enseñan el arranque de gunicorn.
#
# Se descubrió con el sitio entero caído devolviendo 500 a todo, incluida `/`,
# y sin una sola línea que dijera por qué. La única salida entonces es
# encender DEBUG en producción para leer la traza, que se la enseña también a
# cualquiera que pase por allí mientras dure.
#
# `propagate: False` evita que el mismo error salga dos veces (una por
# `django.request` y otra por el logger raíz `django`).
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'consola': {
            'format': '[{asctime}] {levelname} {name}: {message}',
            'style': '{',
        },
    },
    'handlers': {
        'consola': {
            'class': 'logging.StreamHandler',
            'formatter': 'consola',
        },
    },
    'loggers': {
        # La traza completa de cualquier excepción no capturada en una vista.
        'django.request': {
            'handlers': ['consola'],
            'level': 'ERROR',
            'propagate': False,
        },
        # Fallos al arrancar, en las conexiones o en el servidor.
        'django.server': {
            'handlers': ['consola'],
            'level': 'ERROR',
            'propagate': False,
        },
        'django': {
            'handlers': ['consola'],
            'level': env('DJANGO_LOG_LEVEL', default='WARNING'),
        },
        # El código propio. Deja el nivel gobernado por el entorno para poder
        # subirlo a INFO un rato sin desplegar.
        'apps': {
            'handlers': ['consola'],
            'level': env('DJANGO_LOG_LEVEL', default='INFO'),
            'propagate': False,
        },
    },
}


# ---------------------------------------------------------------------------
# Estáticos del admin de Django
# ---------------------------------------------------------------------------
#
# La API no sirve páginas, pero el admin sí, y sin esto se ve sin estilos.
# WhiteNoise los sirve desde el propio proceso: evita montar un nginx para
# cuatro archivos CSS. Va inmediatamente DESPUÉS de SecurityMiddleware, como
# exige su documentación.
MIDDLEWARE = list(MIDDLEWARE)  # noqa: F405
MIDDLEWARE.insert(
    MIDDLEWARE.index('django.middleware.security.SecurityMiddleware') + 1,
    'whitenoise.middleware.WhiteNoiseMiddleware',
)

STATIC_ROOT = BASE_DIR / 'staticfiles'  # noqa: F405

STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
}


# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------
#
# `base.py` solo autoriza localhost, que es lo correcto en desarrollo. Aquí se
# SUSTITUYE por el dominio real del frontend, tomado del entorno.
#
# Nunca se pone un comodín: `CORS_ALLOW_ALL_ORIGINS` dejaría que cualquier
# página de internet hiciera peticiones a esta API con las credenciales del
# usuario que la tenga abierta.
CORS_ALLOWED_ORIGINS = env.list('DJANGO_CORS_ALLOWED_ORIGINS', default=[])

# Para cuando cada gimnasio entre por su propio subdominio
# (`^https://[a-z0-9-]+\.midominio\.com$`). Mientras se sirva todo desde un
# dominio único, se queda vacío y basta con la lista de arriba.
CORS_ALLOWED_ORIGIN_REGEXES = env.list('DJANGO_CORS_ALLOWED_ORIGIN_REGEXES', default=[])


# ---------------------------------------------------------------------------
# Comprobación de arranque: el rol de la aplicación NO puede ser superusuario
# ---------------------------------------------------------------------------
#
# Todo el aislamiento entre gimnasios son 35 políticas de Row Level Security
# dentro de PostgreSQL, y un superusuario SE LAS SALTA TODAS, incluso con
# FORCE ROW LEVEL SECURITY. Si `DB_APP_USER` apuntara al superusuario del
# proveedor de hosting (que es el único rol que suele darte), la aplicación
# arrancaría, los tests pasarían y todo parecería funcionar mientras cada
# gimnasio ve los clientes, las ventas y la caja de todos los demás.
#
# No hay error, no hay aviso y no se nota hasta que lo nota un cliente. Por
# eso se comprueba aquí, al arrancar, en vez de confiar en que nadie se
# equivoque configurando el entorno.
if env('DB_APP_USER') == env('DB_DDL_USER'):
    raise ImproperlyConfigured(
        'DB_APP_USER y DB_DDL_USER son el mismo rol. El rol de la aplicación '
        'debe ser uno SIN privilegios de superusuario: los superusuarios de '
        'PostgreSQL ignoran Row Level Security, y con esta configuración cada '
        'gimnasio vería los datos de todos los demás. Crea un rol aparte '
        '(ver DESPLIEGUE.md) y apunta DB_APP_USER a él.'
    )
