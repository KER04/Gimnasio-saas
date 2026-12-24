"""``POST /api/membresias/{id}/editar/``: el ingreso sigue al inicio
de la membresía."""
import datetime
from zoneinfo import ZoneInfo

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.auditoria.models import Auditoria
from apps.core.tenant import tenant_context
from apps.membresias.models import Membresia, Plan
from apps.ventas.models import DetalleVenta, Pago, Venta
from apps.ventas.services import registrar_abono, registrar_venta
from apps.ventas.tests.factories import crear_escenario_pos
from apps.ventas.tests.test_services import _item_plan

from .test_api import _ALLOWED_HOSTS_PRUEBA, _auth_headers

ZONA = ZoneInfo('America/Bogota')


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA)
class CorregirFechaTestCase(TestCase):
    databases = {'default', 'ddl'}

    @classmethod
    def setUpTestData(cls):
        cls.datos = crear_escenario_pos('memb-fecha', 'CF')
        cls.hoy = timezone.now().astimezone(ZONA).date()

    def _dias(self, n):
        return self.hoy + datetime.timedelta(days=n)

    def _dia(self, instante):
        return instante.astimezone(ZONA).date()

    def _vender(self, pago=None):
        d = self.datos
        with tenant_context(d['tenant'].id):
            venta = registrar_venta(
                tenant=d['tenant'], sede=d['sede'], usuario=d['usuario_admin'],
                items=[_item_plan(d['plan_mensual'])], cliente=d['cliente'],
                monto_pago_inicial=d['plan_mensual'].precio if pago is None else pago,
                forma_pago=Pago.FormaPago.EFECTIVO,
            )
            return venta, Membresia.objects.get(venta=venta)

    def _corregir(self, membresia, fecha):
        return self.client.post(
            f'/api/membresias/{membresia.id}/editar/',
            data={'fecha_inicio': str(fecha)}, content_type='application/json',
            **_auth_headers(self.datos['usuario_admin'], 'memb-fecha'),
        )

    def _estado(self, venta, membresia):
        with tenant_context(self.datos['tenant'].id):
            v = Venta.objects.get(pk=venta.pk)
            m = Membresia.objects.get(pk=membresia.pk)
            pagos = [self._dia(p.fecha_hora) for p in Pago.objects.filter(venta=v).order_by('id')]
            return self._dia(v.fecha_hora), pagos, m

    def test_fecha_anterior_mueve_membresia_venta_y_pago(self):
        venta, m = self._vender()
        duracion = m.fecha_fin - m.fecha_inicio
        r = self._corregir(m, self._dias(-10))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['fecha_ingreso'], str(self._dias(-10)))
        dia_venta, pagos, m2 = self._estado(venta, m)
        self.assertEqual((dia_venta, pagos), (self._dias(-10), [self._dias(-10)]))
        self.assertEqual(m2.fecha_fin - m2.fecha_inicio, duracion)
        with tenant_context(self.datos['tenant'].id):
            self.assertTrue(Auditoria.objects.filter(
                entidad='membresias', entidad_id=m.id, accion='actualizar').exists())

    def test_corregir_dos_veces_el_ingreso_sigue_al_inicio(self):
        venta, m = self._vender()
        self._corregir(m, self._dias(-40))
        self._corregir(m, self._dias(-3))
        dia_venta, pagos, _ = self._estado(venta, m)
        self.assertEqual((dia_venta, pagos), (self._dias(-3), [self._dias(-3)]))

    def test_inicio_futuro_el_ingreso_se_queda_en_el_dia_de_carga(self):
        venta, m = self._vender()
        self._corregir(m, self._dias(-10))
        r = self._corregir(m, self._dias(7))
        self.assertEqual(r.status_code, 200, r.content)
        dia_venta, pagos, m2 = self._estado(venta, m)
        self.assertEqual((dia_venta, pagos), (self.hoy, [self.hoy]))
        self.assertEqual(m2.fecha_inicio, self._dias(7))

    def test_un_abono_posterior_no_se_mueve(self):
        venta, m = self._vender(pago=1000)
        with tenant_context(self.datos['tenant'].id):
            registrar_abono(venta=venta, usuario=self.datos['usuario_admin'],
                            monto=500, forma_pago=Pago.FormaPago.EFECTIVO)
        self._corregir(m, self._dias(-10))
        _, pagos, _ = self._estado(venta, m)
        self.assertEqual(pagos, [self._dias(-10), self.hoy])

    def test_mas_de_un_ano_se_rechaza_y_no_cambia_nada(self):
        venta, m = self._vender()
        r = self._corregir(m, self._dias(-400))
        self.assertEqual(r.status_code, 400)
        dia_venta, _, m2 = self._estado(venta, m)
        self.assertEqual((dia_venta, m2.fecha_inicio), (self.hoy, m.fecha_inicio))

    def test_sin_venta_solo_cambia_la_fecha(self):
        venta, m = self._vender()
        with tenant_context(self.datos['tenant'].id):
            suelta = Membresia.objects.create(
                tenant=m.tenant, cliente=m.cliente, plan=m.plan, sede=m.sede,
                vendedor=m.vendedor, precio_pagado=m.precio_pagado,
                fecha_inicio=self.hoy, fecha_fin=self._dias(30),
            )
        r = self._corregir(suelta, self._dias(-5))
        self.assertIsNone(r.json()['fecha_ingreso'])
        dia_venta, _, _ = self._estado(venta, m)
        self.assertEqual(dia_venta, self.hoy)

    # -- cambio de plan --------------------------------------------------

    def _plan(self, precio, dias, nombre):
        with tenant_context(self.datos['tenant'].id):
            base = self.datos['plan_mensual']
            return Plan.objects.create(
                tenant=base.tenant, nombre=nombre, tipo=base.tipo,
                precio=precio, duracion_dias=dias,
            )

    def _cambiar(self, m, plan, fecha=None, **extra):
        return self.client.post(
            f'/api/membresias/{m.id}/editar/',
            data={'fecha_inicio': str(fecha or m.fecha_inicio), 'plan_id': plan.id, **extra},
            content_type='application/json',
            **_auth_headers(self.datos['usuario_admin'], 'memb-fecha'),
        )

    def _dinero(self, venta):
        with tenant_context(self.datos['tenant'].id):
            v = Venta.objects.get(pk=venta.pk)
            pagos = [p.monto for p in Pago.objects.filter(venta=v, anulado=False).order_by('id')]
            linea = DetalleVenta.objects.get(venta=v)
            return v, pagos, linea

    def test_a_un_plan_mas_barato_actualiza_todo(self):
        venta, m = self._vender()
        barato = self._plan(30000, 15, 'Quincena barata')
        r = self._cambiar(m, barato, self._dias(-6))
        self.assertEqual(r.status_code, 200, r.content)
        v, pagos, linea = self._dinero(venta)
        self.assertEqual((v.subtotal, v.total, v.estado), (30000, 30000, 'pagada'))
        self.assertEqual(pagos, [30000])
        self.assertEqual((linea.plan_id, linea.precio_unitario, linea.descripcion),
                         (barato.id, 30000, 'Quincena barata'))
        _, _, m2 = self._estado(venta, m)
        self.assertEqual((m2.plan_id, m2.precio_pagado, m2.fecha_fin),
                         (barato.id, 30000, self._dias(9)))
        self.assertEqual(self._dia(v.fecha_hora), self._dias(-6))

    def test_a_un_plan_mas_caro_puede_quedar_debiendo(self):
        venta, m = self._vender()
        caro = self._plan(200000, 30, 'Premium')
        previo = self.datos['plan_mensual'].precio
        r = self._cambiar(m, caro, monto_pagado=str(previo))
        self.assertEqual(r.status_code, 200, r.content)
        v, pagos, _ = self._dinero(venta)
        self.assertEqual((v.total, v.estado, pagos), (200000, 'parcial', [previo]))

    def test_quien_habia_pagado_todo_sigue_al_dia_por_defecto(self):
        venta, m = self._vender()
        self._cambiar(m, self._plan(200000, 30, 'Premium'))
        v, pagos, _ = self._dinero(venta)
        self.assertEqual((v.estado, pagos), ('pagada', [200000]))

    def test_quien_no_pago_sigue_sin_pagos(self):
        venta, m = self._vender(pago=0)
        self._cambiar(m, self._plan(30000, 15, 'Q'))
        v, pagos, _ = self._dinero(venta)
        self.assertEqual((v.total, v.estado, pagos), (30000, 'pendiente', []))

    def test_no_se_puede_dejar_por_debajo_de_los_abonos(self):
        venta, m = self._vender(pago=1000)
        with tenant_context(self.datos['tenant'].id):
            registrar_abono(venta=venta, usuario=self.datos['usuario_admin'],
                            monto=40000, forma_pago=Pago.FormaPago.EFECTIVO)
        r = self._cambiar(m, self._plan(30000, 15, 'Q'))
        self.assertEqual(r.status_code, 400, r.content)
        v, pagos, linea = self._dinero(venta)
        self.assertEqual(linea.plan_id, self.datos['plan_mensual'].id)
        self.assertEqual(v.total, self.datos['plan_mensual'].precio)
        _, _, m2 = self._estado(venta, m)
        self.assertEqual(m2.plan_id, m.plan_id)

    def test_la_renovacion_encadenada_se_desplaza_sin_mover_su_ingreso(self):
        venta, m = self._vender()
        renovacion, m_renov = self._vender()
        self.assertEqual(m_renov.fecha_inicio, m.fecha_fin)
        self._cambiar(m, self._plan(30000, 15, 'Q'))
        dia_venta, _, m2 = self._estado(renovacion, m_renov)
        self.assertEqual(m2.fecha_inicio, self._dias(15))
        self.assertEqual(dia_venta, self.hoy)
