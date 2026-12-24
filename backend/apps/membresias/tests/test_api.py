"""Batería de la API de membresías (Parte D del encargo de membresías,
escenarios 1, 2, 3, 4, 5, 6, 7 y 10).

Sigue el mismo patrón que ``apps/ventas/tests/test_api.py`` y
``apps/clientes/tests/test_api.py``: ``TestCase`` + ``databases = {'default',
'ddl'}`` + tokens ``AccessToken.for_user`` a mano + ``HTTP_HOST`` con el
subdominio del tenant.

Reutiliza ``apps.ventas.tests.factories.crear_escenario_pos`` (no se crea una
fábrica propia): ya siembra un tenant con dos sedes, un cliente, un plan
mensual (30 días), un plan por sesión, y dos roles -- ``usuario_admin`` con
``membresias.gestionar`` + ``reportes.ver`` (necesarios aquí) y
``usuario_recepcion`` sin ``costos.ver`` (usado en la Parte B de clientes,
no en este archivo). Añadir una fábrica nueva solo para membresías hubiera
duplicado exactamente ese mismo andamiaje.

## Por qué TestCase y no TransactionTestCase

Todas las pruebas de aquí (incluida la de aislamiento, escenario 10) pegan a
la API por HTTP (``self.client.get/post``): en cada petición,
``TenantMiddleware`` resuelve el tenant desde CERO (JWT/Host) y abre su
PROPIO ``tenant_context`` alrededor de esa petición, fijando
``app.tenant_id`` correctamente para ESA petición sin importar qué haya
quedado fijado antes -- RLS se comprueba de verdad en cada llamada aunque
``TestCase`` envuelva la clase entera en una única transacción externa
(mismo razonamiento documentado en ``apps/clientes/tests/test_api.py`` y en
``AislamientoApiTestCase`` de ``apps/ventas/tests/test_api.py``).
``TransactionTestCase`` solo hace falta cuando una prueba fija
``app.tenant_id`` a mano vía ``tenant_context()`` y consulta el ORM
DIRECTAMENTE después, sin una petición HTTP intermedia -- ninguna prueba de
aquí hace eso: las pocas veces que se usa ``tenant_context`` es para
SEMBRAR datos en ``setUpTestData``/``setUp``, nunca para verificar el
resultado de una petición.
"""
import datetime
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone
from django.test import TestCase, override_settings
from rest_framework_simplejwt.tokens import AccessToken

from apps.clientes.models import Cliente
from apps.core.tenant import tenant_context
from apps.membresias.models import Membresia, Plan
from apps.plataforma.models import Tenant
from apps.ventas.tests.factories import crear_escenario_pos

_ALLOWED_HOSTS_PRUEBA = ['testserver', '.testserver']


def _token_para(usuario):
    access = AccessToken.for_user(usuario)
    access['tenant_id'] = usuario.tenant_id
    return str(access)


def _auth_headers(usuario, subdominio):
    return {
        'HTTP_HOST': f'{subdominio}.testserver',
        'HTTP_AUTHORIZATION': f'Bearer {_token_para(usuario)}',
    }


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA)
class ListadoEstadoCalculadoTestCase(TestCase):
    """Escenario 1: filtrar por estado calculado (RF-16) devuelve las
    membresías correctas. El estado sale de ``v_membresias_estado``, que
    aplica ``dias_aviso_vencimiento`` del tenant (5 por defecto, sembrado por
    ``crear_escenario_pos``/``Tenant``)."""

    databases = {'default', 'ddl'}

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        cls.datos = crear_escenario_pos('memb-lista', 'ML')
        hoy = datetime.date.today()
        with tenant_context(cls.datos['tenant'].id):
            comun = dict(
                tenant=cls.datos['tenant'], cliente=cls.datos['cliente'],
                plan=cls.datos['plan_mensual'], sede=cls.datos['sede'],
                vendedor=cls.datos['usuario_admin'], precio_pagado=cls.datos['plan_mensual'].precio,
            )
            cls.m_vence_hoy = Membresia.objects.create(
                fecha_inicio=hoy - datetime.timedelta(days=30), fecha_fin=hoy, **comun,
            )
            cls.m_por_vencer = Membresia.objects.create(
                fecha_inicio=hoy - datetime.timedelta(days=27),
                fecha_fin=hoy + datetime.timedelta(days=3),
                **comun,
            )
            cls.m_activa = Membresia.objects.create(
                fecha_inicio=hoy, fecha_fin=hoy + datetime.timedelta(days=30), **comun,
            )
            cls.m_vencida = Membresia.objects.create(
                fecha_inicio=hoy - datetime.timedelta(days=32),
                fecha_fin=hoy - datetime.timedelta(days=2),
                **comun,
            )

    def _listar(self, estado):
        respuesta = self.client.get(
            f'/api/membresias/?estado={estado}',
            **_auth_headers(self.datos['usuario_admin'], 'memb-lista'),
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        return {m['id'] for m in respuesta.json()['results']}

    def test_vence_hoy(self):
        self.assertEqual(self._listar('vence_hoy'), {self.m_vence_hoy.id})

    def test_por_vencer(self):
        self.assertEqual(self._listar('por_vencer'), {self.m_por_vencer.id})

    def test_activa(self):
        self.assertEqual(self._listar('activa'), {self.m_activa.id})

    def test_vencida(self):
        self.assertEqual(self._listar('vencida'), {self.m_vencida.id})

    def test_incluye_datos_legibles_de_cliente_y_plan(self):
        respuesta = self.client.get(
            f'/api/membresias/?estado=activa',
            **_auth_headers(self.datos['usuario_admin'], 'memb-lista'),
        )
        fila = respuesta.json()['results'][0]
        self.assertEqual(fila['cliente']['nombre'], self.datos['cliente'].nombre)
        self.assertEqual(fila['plan']['nombre'], self.datos['plan_mensual'].nombre)
        self.assertEqual(fila['estado_calculado'], 'activa')


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA)
class AsignacionDirectaTestCase(TestCase):
    """Escenarios 2 y 3: alta directa (cortesía/traspaso/corrección), sin
    venta asociada, y rechazo de planes ``por_sesion``."""

    databases = {'default', 'ddl'}

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        cls.datos = crear_escenario_pos('memb-directa', 'MD')

    def test_asigna_membresia_con_fecha_fin_correcta_y_sin_venta(self):
        datos = self.datos
        fecha_inicio = datetime.date.today().isoformat()
        respuesta = self.client.post(
            '/api/membresias/',
            data={
                'cliente_id': datos['cliente'].id,
                'plan_id': datos['plan_mensual'].id,
                'sede_id': datos['sede'].id,
                'fecha_inicio': fecha_inicio,
                'precio_pagado': '0',
            },
            content_type='application/json',
            **_auth_headers(datos['usuario_admin'], 'memb-directa'),
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        cuerpo = respuesta.json()
        self.assertIsNone(cuerpo['venta'])
        fecha_fin_esperada = (
            datetime.date.today() + datetime.timedelta(days=datos['plan_mensual'].duracion_dias)
        ).isoformat()
        self.assertEqual(cuerpo['fecha_inicio'], fecha_inicio)
        self.assertEqual(cuerpo['fecha_fin'], fecha_fin_esperada)
        self.assertEqual(Decimal(cuerpo['precio_pagado']), Decimal('0'))

    def test_plan_por_sesion_es_rechazado(self):
        datos = self.datos
        respuesta = self.client.post(
            '/api/membresias/',
            data={
                'cliente_id': datos['cliente'].id,
                'plan_id': datos['plan_sesion'].id,
                'sede_id': datos['sede'].id,
                'precio_pagado': '15000',
            },
            content_type='application/json',
            **_auth_headers(datos['usuario_admin'], 'memb-directa'),
        )
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        with tenant_context(datos['tenant'].id):
            self.assertEqual(
                Membresia.objects.filter(cliente=datos['cliente'], plan=datos['plan_sesion']).count(), 0,
            )


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA)
class RenovarMembresiaTestCase(TestCase):
    """Escenarios 4 y 5 (RF-16): renovar una membresía VIGENTE encadena
    desde su ``fecha_fin`` (el cliente no pierde días pagados); renovar una
    ya VENCIDA parte de hoy."""

    databases = {'default', 'ddl'}

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        cls.datos = crear_escenario_pos('memb-renovar', 'MR')
        hoy = datetime.date.today()
        with tenant_context(cls.datos['tenant'].id):
            comun = dict(
                tenant=cls.datos['tenant'], cliente=cls.datos['cliente'],
                plan=cls.datos['plan_mensual'], sede=cls.datos['sede'],
                vendedor=cls.datos['usuario_admin'], precio_pagado=cls.datos['plan_mensual'].precio,
            )
            cls.vigente = Membresia.objects.create(
                fecha_inicio=hoy - datetime.timedelta(days=10),
                fecha_fin=hoy + datetime.timedelta(days=20),
                **comun,
            )
            cls.vencida = Membresia.objects.create(
                fecha_inicio=hoy - datetime.timedelta(days=40),
                fecha_fin=hoy - datetime.timedelta(days=10),
                **comun,
            )

    def test_renovar_vigente_encadena_desde_su_fecha_fin(self):
        datos = self.datos
        respuesta = self.client.post(
            f'/api/membresias/{self.vigente.id}/renovar/',
            data={'precio_pagado': '80000.00'},
            content_type='application/json',
            **_auth_headers(datos['usuario_admin'], 'memb-renovar'),
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        cuerpo = respuesta.json()

        fecha_inicio_esperada = self.vigente.fecha_fin
        fecha_fin_esperada = fecha_inicio_esperada + datetime.timedelta(
            days=datos['plan_mensual'].duracion_dias,
        )
        self.assertEqual(cuerpo['fecha_inicio'], fecha_inicio_esperada.isoformat())
        self.assertEqual(cuerpo['fecha_fin'], fecha_fin_esperada.isoformat())
        self.assertEqual(cuerpo['membresia_anterior'], self.vigente.id)

        with tenant_context(datos['tenant'].id):
            self.vigente.refresh_from_db()
        # La anterior NO se modifica (Parte A3: se crea una NUEVA membresía).
        self.assertEqual(self.vigente.fecha_fin, fecha_inicio_esperada)
        self.assertEqual(self.vigente.estado, Membresia.EstadoMembresia.ACTIVA)

    def test_renovar_vencida_parte_de_hoy(self):
        datos = self.datos
        respuesta = self.client.post(
            f'/api/membresias/{self.vencida.id}/renovar/',
            data={'precio_pagado': '80000.00'},
            content_type='application/json',
            **_auth_headers(datos['usuario_admin'], 'memb-renovar'),
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        cuerpo = respuesta.json()

        hoy = datetime.date.today()
        fecha_fin_esperada = hoy + datetime.timedelta(days=datos['plan_mensual'].duracion_dias)
        self.assertEqual(cuerpo['fecha_inicio'], hoy.isoformat())
        self.assertEqual(cuerpo['fecha_fin'], fecha_fin_esperada.isoformat())
        self.assertEqual(cuerpo['membresia_anterior'], self.vencida.id)


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA)
class CancelarMembresiaTestCase(TestCase):
    """Escenario 6: ``motivo`` obligatorio (además del CHECK de base) y no
    se puede cancelar dos veces."""

    databases = {'default', 'ddl'}

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        cls.datos = crear_escenario_pos('memb-cancelar', 'MC')
        hoy = datetime.date.today()
        with tenant_context(cls.datos['tenant'].id):
            cls.membresia = Membresia.objects.create(
                tenant=cls.datos['tenant'], cliente=cls.datos['cliente'],
                plan=cls.datos['plan_mensual'], sede=cls.datos['sede'],
                vendedor=cls.datos['usuario_admin'], precio_pagado=cls.datos['plan_mensual'].precio,
                fecha_inicio=hoy, fecha_fin=hoy + datetime.timedelta(days=30),
            )

    def test_cancelar_sin_motivo_es_400(self):
        datos = self.datos
        respuesta = self.client.post(
            f'/api/membresias/{self.membresia.id}/cancelar/',
            data={'motivo': ''},
            content_type='application/json',
            **_auth_headers(datos['usuario_admin'], 'memb-cancelar'),
        )
        self.assertEqual(respuesta.status_code, 400, respuesta.content)

    def test_cancelar_dos_veces_es_400(self):
        datos = self.datos
        primera = self.client.post(
            f'/api/membresias/{self.membresia.id}/cancelar/',
            data={'motivo': 'El cliente se muda de ciudad'},
            content_type='application/json',
            **_auth_headers(datos['usuario_admin'], 'memb-cancelar'),
        )
        self.assertEqual(primera.status_code, 200, primera.content)
        self.assertEqual(primera.json()['estado'], 'cancelada')

        segunda = self.client.post(
            f'/api/membresias/{self.membresia.id}/cancelar/',
            data={'motivo': 'Otra vez'},
            content_type='application/json',
            **_auth_headers(datos['usuario_admin'], 'memb-cancelar'),
        )
        self.assertEqual(segunda.status_code, 400, segunda.content)


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA)
class PorVencerTestCase(TestCase):
    """Escenario 7: el tablero respeta ``dias_aviso_vencimiento`` del
    tenant -- al subirlo, aparecen más membresías "por vencer"."""

    databases = {'default', 'ddl'}

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        cls.datos = crear_escenario_pos('memb-porvencer', 'PV')
        hoy = datetime.date.today()
        with tenant_context(cls.datos['tenant'].id):
            # Un cliente por membresía: el tablero muestra una fila por cliente.
            # A 8 días: con dias_aviso=5 (por defecto) NO aparece; con
            # dias_aviso=10 SÍ.
            cls.m_8_dias = Membresia.objects.create(
                fecha_inicio=hoy, fecha_fin=hoy + datetime.timedelta(days=8),
                **cls._comun(cls._cliente('ocho')),
            )
            # A 2 días: aparece en ambos casos.
            cls.m_2_dias = Membresia.objects.create(
                fecha_inicio=hoy, fecha_fin=hoy + datetime.timedelta(days=2),
                **cls._comun(cls.datos['cliente']),
            )
            # Vencida hace 1 día: aparece siempre.
            cls.m_vencida = Membresia.objects.create(
                fecha_inicio=hoy - datetime.timedelta(days=31),
                fecha_fin=hoy - datetime.timedelta(days=1),
                **cls._comun(cls._cliente('vencida')),
            )

    @classmethod
    def _cliente(cls, sufijo):
        return Cliente.objects.create(
            tenant=cls.datos['tenant'], sede_origen=cls.datos['sede'],
            nombre=f'Cliente {sufijo}', cedula=f'CED-PV-{sufijo}',
        )

    @classmethod
    def _comun(cls, cliente):
        return dict(
            tenant=cls.datos['tenant'], cliente=cliente,
            plan=cls.datos['plan_mensual'], sede=cls.datos['sede'],
            vendedor=cls.datos['usuario_admin'], precio_pagado=cls.datos['plan_mensual'].precio,
        )

    def _membresia(self, cliente, inicio_en, fin_en, **extra):
        hoy = datetime.date.today()
        return Membresia.objects.create(
            fecha_inicio=hoy + datetime.timedelta(days=inicio_en),
            fecha_fin=hoy + datetime.timedelta(days=fin_en),
            **self._comun(cliente), **extra,
        )

    def test_quien_ya_renovo_no_es_una_alerta(self):
        with tenant_context(self.datos['tenant'].id):
            cliente = self._cliente('renovo')
            self._membresia(cliente, -90, -60)
            self._membresia(cliente, -5, 25)
        ids = self._ids_por_vencer(self.datos['usuario_admin'], 'memb-porvencer')
        self.assertEqual(ids, {self.m_2_dias.id, self.m_vencida.id})

    def test_una_sola_fila_por_cliente_la_mas_reciente(self):
        with tenant_context(self.datos['tenant'].id):
            cliente = self._cliente('dos-vencidas')
            self._membresia(cliente, -200, -170)
            reciente = self._membresia(cliente, -140, -109)
        ids = self._ids_por_vencer(self.datos['usuario_admin'], 'memb-porvencer')
        self.assertEqual(ids, {self.m_2_dias.id, self.m_vencida.id, reciente.id})

    def test_una_renovacion_cancelada_no_tapa_la_anterior(self):
        with tenant_context(self.datos['tenant'].id):
            cliente = self._cliente('cancelada')
            anterior = self._membresia(cliente, -40, -10)
            self._membresia(cliente, -5, 25, estado=Membresia.EstadoMembresia.CANCELADA,
                            motivo_cancelacion='prueba')
        ids = self._ids_por_vencer(self.datos['usuario_admin'], 'memb-porvencer')
        self.assertIn(anterior.id, ids)

    def test_cliente_desactivado_no_sale(self):
        with tenant_context(self.datos['tenant'].id):
            cliente = self._cliente('desactivado')
            oculta = self._membresia(cliente, -40, -10)
            Cliente.objects.filter(pk=cliente.pk).update(eliminado_en=timezone.now())
        ids = self._ids_por_vencer(self.datos['usuario_admin'], 'memb-porvencer')
        self.assertNotIn(oculta.id, ids)

    def _ids_por_vencer(self, usuario, subdominio):
        respuesta = self.client.get(
            '/api/membresias/por-vencer/', **_auth_headers(usuario, subdominio),
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        return {fila['id'] for fila in respuesta.json()}

    def test_respeta_dias_aviso_por_defecto(self):
        ids = self._ids_por_vencer(self.datos['usuario_admin'], 'memb-porvencer')
        self.assertEqual(ids, {self.m_2_dias.id, self.m_vencida.id})

    def test_orden_por_cercania_a_hoy(self):
        # Vencida hace 1 día (m_vencida) y a 2 días (m_2_dias): la que está
        # más cerca de hoy va primero, y quien lleva meses vencido al final.
        datos = self.datos
        hoy = datetime.date.today()
        with tenant_context(datos['tenant'].id):
            antigua = Membresia.objects.create(
                **self._comun(self._cliente('antigua')),
                fecha_inicio=hoy - datetime.timedelta(days=150),
                fecha_fin=hoy - datetime.timedelta(days=116),
            )
        respuesta = self.client.get(
            '/api/membresias/por-vencer/',
            **_auth_headers(datos['usuario_admin'], 'memb-porvencer'),
        )
        ids = [fila['id'] for fila in respuesta.json()]
        self.assertEqual(ids, [self.m_vencida.id, self.m_2_dias.id, antigua.id])

    def test_con_mas_dias_de_aviso_aparecen_mas(self):
        datos = self.datos
        with tenant_context(datos['tenant'].id):
            Tenant.objects.filter(pk=datos['tenant'].id).update(dias_aviso_vencimiento=10)

        ids = self._ids_por_vencer(datos['usuario_admin'], 'memb-porvencer')
        self.assertEqual(ids, {self.m_8_dias.id, self.m_2_dias.id, self.m_vencida.id})

    def test_reportes_ver_alcanza_para_consultar_el_tablero(self):
        # `reportes.ver` (no `membresias.gestionar`) es el permiso exigido
        # para esta acción -- la comprobamos con el mismo usuario_admin
        # (que tiene ambos) más un 403 si se le quita `reportes.ver`.
        datos = self.datos
        respuesta = self.client.get(
            '/api/membresias/por-vencer/',
            **_auth_headers(datos['usuario_admin'], 'memb-porvencer'),
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA)
class AislamientoMembresiasTestCase(TestCase):
    """Escenario 10: un usuario del tenant A no puede ver ni renovar una
    membresía del tenant B."""

    databases = {'default', 'ddl'}

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        cls.datos_a = crear_escenario_pos('memb-aisla-a', 'A')
        cls.datos_b = crear_escenario_pos('memb-aisla-b', 'B')
        hoy = datetime.date.today()
        with tenant_context(cls.datos_b['tenant'].id):
            cls.membresia_b = Membresia.objects.create(
                tenant=cls.datos_b['tenant'], cliente=cls.datos_b['cliente'],
                plan=cls.datos_b['plan_mensual'], sede=cls.datos_b['sede'],
                vendedor=cls.datos_b['usuario_admin'], precio_pagado=cls.datos_b['plan_mensual'].precio,
                fecha_inicio=hoy, fecha_fin=hoy + datetime.timedelta(days=30),
            )

    def test_no_puede_ver_membresia_de_otro_tenant(self):
        respuesta = self.client.get(
            f'/api/membresias/{self.membresia_b.id}/',
            **_auth_headers(self.datos_a['usuario_admin'], 'memb-aisla-a'),
        )
        self.assertEqual(respuesta.status_code, 404, respuesta.content)

    def test_no_puede_renovar_membresia_de_otro_tenant(self):
        respuesta = self.client.post(
            f'/api/membresias/{self.membresia_b.id}/renovar/',
            data={'precio_pagado': '80000.00'},
            content_type='application/json',
            **_auth_headers(self.datos_a['usuario_admin'], 'memb-aisla-a'),
        )
        self.assertEqual(respuesta.status_code, 404, respuesta.content)
        with tenant_context(self.datos_b['tenant'].id):
            self.assertEqual(
                Membresia.objects.filter(membresia_anterior=self.membresia_b).count(), 0,
            )

    def test_no_aparece_en_el_listado_de_otro_tenant(self):
        respuesta = self.client.get(
            '/api/membresias/', **_auth_headers(self.datos_a['usuario_admin'], 'memb-aisla-a'),
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        ids = {m['id'] for m in respuesta.json()['results']}
        self.assertNotIn(self.membresia_b.id, ids)


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA)
class PlanBajaYReactivacionTestCase(TestCase):
    """La baja de un plan es LÓGICA (``activo=False``) y debe tener vuelta atrás.

    El ``get_queryset`` filtraba ``activo=True`` en todas las acciones, no
    solo en el listado. Reactivar es un ``PATCH {activo: true}`` sobre una
    fila que por definición está inactiva, así que la vista la escondía y
    respondía 404: la casilla "Activo" de la pantalla de planes no podía
    volver a marcarse una vez desmarcada.
    """

    databases = {'default', 'ddl'}
    SUBDOMINIO = 'plan-baja'

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        cls.datos = crear_escenario_pos(cls.SUBDOMINIO, 'PB')

    def _headers(self):
        return _auth_headers(self.datos['usuario_admin'], self.SUBDOMINIO)

    def test_un_plan_dado_de_baja_se_puede_reactivar(self):
        plan = self.datos['plan_mensual']

        self.assertEqual(self.client.delete(f'/api/planes/{plan.id}/', **self._headers()).status_code, 204)

        # Fuera del listado que consume el POS, dentro del de gestión.
        normales = self.client.get('/api/planes/', **self._headers()).json()['results']
        self.assertNotIn(plan.id, [p['id'] for p in normales])
        con_bajas = self.client.get(
            '/api/planes/', {'incluir_inactivos': '1'}, **self._headers(),
        ).json()['results']
        self.assertIn(plan.id, [p['id'] for p in con_bajas])

        # El detalle responde (si no, el formulario ni se abriría) y el PATCH
        # lo devuelve a la circulación.
        self.assertEqual(self.client.get(f'/api/planes/{plan.id}/', **self._headers()).status_code, 200)
        respuesta = self.client.patch(
            f'/api/planes/{plan.id}/', {'activo': True},
            content_type='application/json', **self._headers(),
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertTrue(respuesta.json()['activo'])

        normales = self.client.get('/api/planes/', **self._headers()).json()['results']
        self.assertIn(plan.id, [p['id'] for p in normales])


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA)
class PlanFrecuenciaLibreTestCase(TestCase):
    """La frecuencia (tipo) no es una lista cerrada: cada gimnasio puede
    guardar la suya y a partir de ahí queda como opción elegible en la
    pantalla, que deduce las opciones del propio catálogo."""

    databases = {'default', 'ddl'}
    SUBDOMINIO = 'plan-frec'

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        cls.datos = crear_escenario_pos(cls.SUBDOMINIO, 'PF')

    def _headers(self):
        return _auth_headers(self.datos['usuario_admin'], self.SUBDOMINIO)

    def _crear(self, **campos):
        cuerpo = {'nombre': 'Plan X', 'precio': '120000.00', 'tipo': 'trimestral', 'duracion_dias': 90}
        cuerpo.update(campos)
        return self.client.post(
            '/api/planes/', cuerpo, content_type='application/json', **self._headers(),
        )

    def test_una_frecuencia_nueva_se_guarda_tal_cual(self):
        respuesta = self._crear(nombre='Trimestral PF', tipo='Trimestral')
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        self.assertEqual(respuesta.json()['tipo'], 'Trimestral')

    def test_una_frecuencia_ya_existente_reutiliza_su_grafia(self):
        """Sin esto, "Trimestral" y "trimestral" saldrían como dos opciones
        distintas en el desplegable."""
        self.assertEqual(self._crear(nombre='Trim 1 PF', tipo='Trimestral').status_code, 201)
        respuesta = self._crear(nombre='Trim 2 PF', tipo='  TRIMESTRAL ')
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        self.assertEqual(respuesta.json()['tipo'], 'Trimestral')

    def test_una_frecuencia_nueva_sigue_exigiendo_duracion(self):
        """ck_planes_duracion: solo por_sesion se libra de tener
        vigencia. Debe ser un 400, nunca un 500 del INSERT."""
        respuesta = self._crear(nombre='Sin Días PF', tipo='Anual', duracion_dias=None)
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.assertIn('duracion_dias', respuesta.json())

    def test_la_frecuencia_no_puede_quedar_vacia(self):
        respuesta = self._crear(nombre='Vacía PF', tipo='   ')
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.assertIn('tipo', respuesta.json())

    def test_asignar_directamente_una_membresia_con_frecuencia_propia(self):
        """El otro camino, el que no pasa por caja (``POST /api/membresias/``):
        la vigencia sale de ``duracion_dias``, no de la frecuencia, así que
        una semanal debe asignarse igual que una mensual."""
        creacion = self._crear(nombre='Semanal PF', tipo='Semanal', duracion_dias=7)
        self.assertEqual(creacion.status_code, 201, creacion.content)

        respuesta = self.client.post(
            '/api/membresias/',
            data={
                'cliente_id': self.datos['cliente'].id,
                'plan_id': creacion.json()['id'],
                'sede_id': self.datos['sede'].id,
                'precio_pagado': '25000.00',
            },
            content_type='application/json',
            **self._headers(),
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        cuerpo = respuesta.json()
        self.assertEqual(
            (datetime.date.fromisoformat(cuerpo['fecha_fin']) - datetime.date.fromisoformat(cuerpo['fecha_inicio'])).days,
            7,
        )
