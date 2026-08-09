"""URLs de la traza de auditoría (RF-02). Se incluye bajo ``api/``.

Solo hay listado: la traza no se crea, ni se edita, ni se borra desde la
aplicación. Se escribe desde cada operación auditable con
``apps.auditoria.services.registrar_auditoria``.
"""
from django.urls import path

from .views import AuditoriaListView

urlpatterns = [
    path('auditoria/', AuditoriaListView.as_view(), name='auditoria-listado'),
]
