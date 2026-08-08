"""URLs de la API de clientes (Parte B del encargo, RF-03). Se incluye en
``config/urls.py`` bajo el prefijo ``api/``, quedando en
``/api/clientes/...`` -- exactamente donde vivía antes el endpoint de apoyo
del POS (ahora movido aquí por completo, ver Parte B1 / apps/ventas/urls.py).

Aquí viven también las rutas de BIOMETRÍA (RF-15), en dos bloques con
audiencias distintas:

* las que usan las personas (enrolar una huella, registrar un lector), con el
  JWT de siempre;
* ``/api/biometria/...``, que consume el AGENTE del mostrador con el token de
  su lector. Ver ``apps.clientes.auth_dispositivo``.
"""
from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import ClienteViewSet
from .views_biometria import (
    AsistenciaPorHuellaView,
    AutorizacionBiometricaView,
    DispositivoBiometricoViewSet,
    HuellasClienteViewSet,
    IntentoFallidoView,
    SincronizarPlantillasView,
)

router = DefaultRouter()
router.register('clientes', ClienteViewSet, basename='cliente')
router.register(
    'dispositivos-biometricos', DispositivoBiometricoViewSet, basename='dispositivo-biometrico',
)

# Las huellas cuelgan del cliente porque no existen sin él: no tiene sentido
# un listado global de plantillas, y anidarlas deja claro a quién pertenecen.
_huellas = HuellasClienteViewSet.as_view({'get': 'list', 'post': 'create'})
_huella = HuellasClienteViewSet.as_view({'delete': 'destroy'})

urlpatterns = [
    path('clientes/<int:cliente_id>/huellas/', _huellas, name='cliente-huellas'),
    path('clientes/<int:cliente_id>/huellas/<int:pk>/', _huella, name='cliente-huella'),
    path(
        'clientes/<int:cliente_id>/autorizacion-biometrica/',
        AutorizacionBiometricaView.as_view(), name='cliente-autorizacion-biometrica',
    ),

    # --- Agente del mostrador ---
    path('biometria/sincronizar/', SincronizarPlantillasView.as_view(), name='biometria-sincronizar'),
    path('biometria/asistencia/', AsistenciaPorHuellaView.as_view(), name='biometria-asistencia'),
    path(
        'biometria/intento-fallido/', IntentoFallidoView.as_view(), name='biometria-intento-fallido',
    ),

    *router.urls,
]
