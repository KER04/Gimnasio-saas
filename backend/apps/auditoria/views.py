"""Consulta de la traza de auditoría (RF-02).

Solo lectura, y no por comodidad: una traza que se pueda modificar desde la
aplicación no sirve para lo que existe. Se escribe con
``apps.auditoria.services.registrar_auditoria`` desde cada operación
auditable, y desde aquí únicamente se mira.
"""
import datetime

from django.db.models import Q
from django.utils import timezone
from rest_framework import generics

from apps.core.permissions import TienePermiso
from apps.core.sedes import sedes_visibles

from .models import Auditoria
from .serializers import AuditoriaSerializer

#: Ventana por defecto cuando no se pide un rango.
#:
#: `auditoria` está particionada por mes y es la tabla que más crece del
#: sistema. Sin un límite, abrir la pantalla pediría la historia entera del
#: gimnasio para enseñar veinte filas, y el coste subiría cada mes sin que
#: nadie lo notara hasta que fuera un problema.
DIAS_POR_DEFECTO = 30


class AuditoriaListView(generics.ListAPIView):
    """``GET /api/auditoria/`` (``config.auditoria``).

    Filtros: ``desde``, ``hasta`` (fechas), ``usuario``, ``accion``,
    ``entidad`` y ``sede``. Todos opcionales y combinables.
    """

    permission_classes = [TienePermiso]
    permiso_requerido = 'config.auditoria'
    serializer_class = AuditoriaSerializer

    def get_queryset(self):
        parametros = self.request.query_params

        desde = self._fecha(parametros.get('desde'))
        hasta = self._fecha(parametros.get('hasta'))

        if desde is None and hasta is None:
            desde = timezone.now().date() - datetime.timedelta(days=DIAS_POR_DEFECTO)

        # RLS ya acota al gimnasio; esto acota además a las sedes del usuario.
        #
        # No se usa `acotar_por_sede` tal cual: ese filtra con `sede_id__in`,
        # y en esta tabla `sede_id` es NULO en todo lo que no ocurre en una
        # sede concreta —un cambio de configuración, un restablecimiento hecho
        # por soporte—. Un `__in` descartaría precisamente esas filas, que son
        # las que más importa poder auditar.
        consulta = Auditoria.objects.all()
        permitidas = sedes_visibles(self.request)
        if permitidas is not None:
            consulta = consulta.filter(
                Q(sede_id__in=permitidas) | Q(sede_id__isnull=True)
            )

        if desde is not None:
            consulta = consulta.filter(fecha_hora__date__gte=desde)
        if hasta is not None:
            consulta = consulta.filter(fecha_hora__date__lte=hasta)

        usuario = parametros.get('usuario')
        if usuario and usuario.isdigit():
            consulta = consulta.filter(usuario_id=int(usuario))

        accion = parametros.get('accion')
        if accion:
            consulta = consulta.filter(accion=accion)

        entidad = parametros.get('entidad')
        if entidad:
            consulta = consulta.filter(entidad=entidad)

        # Por `id` además de la fecha: dos filas del mismo segundo tendrían un
        # orden indefinido, y con la paginación eso significa una repetida en
        # una página y otra que no sale en ninguna.
        return consulta.order_by('-fecha_hora', '-id')

    @staticmethod
    def _fecha(valor):
        """``YYYY-MM-DD`` o ``None``. Una fecha ilegible se ignora en vez de
        reventar: es un filtro, no un dato que se guarde."""
        if not valor:
            return None
        try:
            return datetime.date.fromisoformat(valor)
        except ValueError:
            return None

    def get_serializer_context(self):
        """Resuelve en LOTE los nombres de la página que se va a devolver.

        Ver el docstring de `serializers.py`: sin esto serían dos consultas
        por fila.
        """
        contexto = super().get_serializer_context()

        pagina = getattr(self, '_pagina_actual', None)
        if pagina is None:
            return contexto

        from apps.organizacion.models import Sede, Usuario

        ids_usuarios = {fila.usuario_id for fila in pagina if fila.usuario_id}
        ids_sedes = {fila.sede_id for fila in pagina if fila.sede_id}

        contexto['usuarios'] = dict(
            Usuario.objects.filter(id__in=ids_usuarios).values_list('id', 'nombre')
        ) if ids_usuarios else {}
        contexto['sedes'] = dict(
            Sede.objects.filter(id__in=ids_sedes).values_list('id', 'nombre')
        ) if ids_sedes else {}

        return contexto

    def paginate_queryset(self, queryset):
        # Se guarda la página para poder resolver los nombres de SUS filas y
        # no de toda la consulta.
        pagina = super().paginate_queryset(queryset)
        self._pagina_actual = pagina
        return pagina
