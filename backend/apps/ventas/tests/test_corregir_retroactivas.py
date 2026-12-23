"""Comando ``corregir_ventas_retroactivas``: mueve el ingreso al día de inicio
de la membresía, sin tocar renovaciones y solo con ``--confirmar``."""
import datetime
from io import StringIO
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from apps.auditoria.models import Auditoria
from apps.core.tenant import tenant_context
from apps.membresias.models import Membresia
from apps.ventas.models import Pago, Venta
from apps.ventas.services import registrar_venta

from .factories import crear_escenario_pos
from .test_services import _item_plan

ZONA = ZoneInfo('America/Bogota')


class CorregirVentasRetroactivasTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.datos = crear_escenario_pos('cmd-retro', 'CR')
        cls.hoy = timezone.now().astimezone(ZONA).date()

    def _venta_cargada_hoy_con_inicio(self, dias_atras, renovacion=False):
        d = self.datos
        with tenant_context(d['tenant'].id):
            venta = registrar_venta(
                tenant=d['tenant'], sede=d['sede'], usuario=d['usuario_admin'],
                items=[_item_plan(d['plan_mensual'])], cliente=d['cliente'],
                monto_pago_inicial=d['plan_mensual'].precio, forma_pago=Pago.FormaPago.EFECTIVO,
            )
            # Reproduce el comportamiento antiguo: venta de hoy, membresía antigua.
            inicio = self.hoy - datetime.timedelta(days=dias_atras)
            membresia = Membresia.objects.get(venta=venta)
            cambios = {'fecha_inicio': inicio, 'fecha_fin': inicio + datetime.timedelta(days=30)}
            if renovacion:
                cambios['membresia_anterior_id'] = Membresia.objects.exclude(pk=membresia.pk).first() \
                    and Membresia.objects.exclude(pk=membresia.pk).first().pk
            Membresia.objects.filter(pk=membresia.pk).update(**cambios)
            return venta, inicio

    def _correr(self, *extra):
        salida = StringIO()
        call_command(
            'corregir_ventas_retroactivas', '--subdominio', 'cmd-retro',
            *extra, stdout=salida,
        )
        return salida.getvalue()

    def _dia(self, instante):
        return instante.astimezone(ZONA).date()

    def test_simulacion_no_escribe(self):
        venta, _ = self._venta_cargada_hoy_con_inicio(5)
        texto = self._correr()
        self.assertIn('Se moverían 1 ventas', texto)
        with tenant_context(self.datos['tenant'].id):
            self.assertEqual(self._dia(Venta.objects.get(pk=venta.pk).fecha_hora), self.hoy)
            self.assertFalse(Auditoria.objects.filter(entidad='ventas', entidad_id=venta.id).exists())

    def test_confirmar_mueve_venta_y_pago_y_audita_y_es_repetible(self):
        venta, inicio = self._venta_cargada_hoy_con_inicio(5)
        hora_original = venta.fecha_hora.astimezone(ZONA).time().replace(microsecond=0)
        self._correr('--confirmar')
        with tenant_context(self.datos['tenant'].id):
            nueva = Venta.objects.get(pk=venta.pk)
            self.assertEqual(self._dia(nueva.fecha_hora), inicio)
            self.assertEqual(nueva.fecha_hora.astimezone(ZONA).time().replace(microsecond=0), hora_original)
            self.assertEqual(self._dia(Pago.objects.get(venta=venta).fecha_hora), inicio)
            self.assertEqual(
                Auditoria.objects.filter(entidad='ventas', entidad_id=venta.id, accion='actualizar').count(), 1,
            )
        # Segunda pasada: ya no hay nada que mover.
        self.assertIn('No hay ventas que corregir', self._correr('--confirmar'))

    def test_ventas_con_inicio_de_hoy_no_se_tocan(self):
        venta, _ = self._venta_cargada_hoy_con_inicio(0)
        self.assertIn('No hay ventas que corregir', self._correr('--confirmar'))
