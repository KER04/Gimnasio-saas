"""Acceso concedido a mano por el proveedor, con caducidad.

Es la llave manual, aparte de la facturación. Lo que se comprueba es que
CORTA de verdad —si no, no es una llave— y que no deja fuera ni a los
gimnasios que ya existían ni al propio proveedor.
"""
import datetime

from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from rest_framework_simplejwt.tokens import AccessToken

from apps.core.fechas import hoy_del_gimnasio
from apps.core.tenant import tenant_context
from apps.organizacion.models import Permiso, Rol, RolPermiso, Sede, Usuario, UsuarioSede
from apps.plataforma.models import Tenant, UsuarioPlataforma

_HOSTS = ['testserver', '.testserver']
PASSWORD = 'clave-super-segura-123'


def _sembrar(subdominio, sufijo):
    cache.clear()
    tenant = Tenant.objects.create(
        nombre_comercial=f'Gimnasio {sufijo}', subdominio=subdominio,
        responsable=f'R {sufijo}', correo=f'c.{subdominio}@example.com',
        estado=Tenant.EstadoTenant.ACTIVO,
    )
    with tenant_context(tenant.id):
        sede = Sede.objects.create(tenant=tenant, nombre='Sede', direccion='Calle 1')
        rol = Rol.objects.create(tenant=tenant, nombre='Admin', es_sistema=True)
        RolPermiso.objects.create(
            rol=rol, permiso=Permiso.objects.get(codigo='clientes.ver'), tenant=tenant)
        usuario = Usuario.objects.create_user(
            correo=f'a.{subdominio}@example.com', nombre='Admin',
            tenant=tenant, rol=rol, password=PASSWORD)
        UsuarioSede.objects.create(usuario=usuario, sede=sede, tenant=tenant)
    return tenant, usuario


def _olvidar_el_gimnasio_actual():
    """Borra `app.tenant_id` de la conexión.

    Sin esto, las pruebas de este archivo daban un falso verde. `TestCase`
    envuelve el método entero en UNA transacción, y `tenant_context` fija el
    valor con `SET LOCAL`: el `with` de la siembra lo deja puesto hasta que
    esa transacción exterior termina. Así, el endpoint del panel escribía en
    `auditoria` amparado por un contexto que en producción NO existe —
    `/api/plataforma/` está exento del middleware— y el 500 por RLS solo
    aparecía al usarlo de verdad.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.tenant_id', '', true)")


def _cabeceras(usuario, subdominio):
    token = AccessToken.for_user(usuario)
    token['tenant_id'] = usuario.tenant_id
    return {'HTTP_HOST': f'{subdominio}.testserver',
            'HTTP_AUTHORIZATION': f'Bearer {token}'}


@override_settings(ALLOWED_HOSTS=_HOSTS)
class AccesoManualTestCase(TestCase):
    databases = {'default', 'ddl'}

    def setUp(self):
        self.tenant, self.usuario = _sembrar('acc', 'ACC')
        self.cabeceras = _cabeceras(self.usuario, 'acc')

    def _entrar(self):
        return self.client.get('/api/clientes/', **self.cabeceras)

    def _fijar_acceso(self, dias_desde_hoy):
        hoy = hoy_del_gimnasio(self.tenant)
        Tenant.objects.filter(pk=self.tenant.pk).update(
            acceso_hasta=hoy + datetime.timedelta(days=dias_desde_hoy))
        cache.clear()

    def test_sin_limite_se_entra_con_normalidad(self):
        """`NULL` significa SIN LÍMITE. Es como quedan todos los gimnasios que
        ya existían: una migración no puede dejar a nadie fuera."""
        self.assertIsNone(self.tenant.acceso_hasta)
        self.assertEqual(self._entrar().status_code, 200)

    def test_con_acceso_vigente_se_entra(self):
        self._fijar_acceso(5)
        self.assertEqual(self._entrar().status_code, 200)

    def test_el_ultimo_dia_todavia_se_entra(self):
        """Vencer "hasta hoy" tiene que incluir hoy entero. Comparado en UTC,
        a partir de las 19:00 en Bogotá caducaría medio día antes."""
        self._fijar_acceso(0)
        self.assertEqual(self._entrar().status_code, 200)

    def test_vencido_no_se_entra_ni_con_token_valido(self):
        """El corte va en el middleware y no en la resolución por subdominio:
        hay tres formas de resolver el gimnasio y solo una pasa por allí. Con
        el corte mal puesto, un token todavía válido seguiría entrando."""
        self._fijar_acceso(-1)
        respuesta = self._entrar()
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(respuesta.json()['codigo'], 'acceso_vencido')


@override_settings(ALLOWED_HOSTS=_HOSTS)
class ConcederAccesoTestCase(TestCase):
    """La acción del panel del proveedor."""

    databases = {'default', 'ddl'}

    def setUp(self):
        cache.clear()
        self.tenant, self.usuario = _sembrar('conc', 'CONC')
        cuenta = UsuarioPlataforma(nombre='Soporte', correo='sop@proveedor.example.com')
        cuenta.set_password(PASSWORD)
        cuenta.save()
        # Deja la conexión como la encuentra una petición al panel de verdad.
        _olvidar_el_gimnasio_actual()

    def _cab(self):
        respuesta = self.client.post(
            '/api/plataforma/login/',
            data={'correo': 'sop@proveedor.example.com', 'password': PASSWORD},
            content_type='application/json')
        return {'HTTP_AUTHORIZATION': f'Bearer {respuesta.json()["access"]}'}

    def _conceder(self, dias):
        return self.client.post(
            f'/api/plataforma/tenants/{self.tenant.uuid_publico}/acceso/',
            {'dias': dias}, content_type='application/json', **self._cab())

    def test_conceder_fija_la_fecha(self):
        respuesta = self._conceder(30)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.acceso_hasta,
                         hoy_del_gimnasio(self.tenant) + datetime.timedelta(days=30))
        self.assertEqual(respuesta.json()['dias_de_acceso'], 30)

    def test_renovar_antes_de_tiempo_suma_sobre_lo_que_queda(self):
        """Dar 15 a quien tiene 3 deja 18. Reiniciar le quitaría tres días por
        el hecho de renovar antes de tiempo."""
        self._conceder(3)
        self._conceder(15)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.acceso_hasta,
                         hoy_del_gimnasio(self.tenant) + datetime.timedelta(days=18))

    def test_renovar_uno_vencido_cuenta_desde_hoy(self):
        """Sumar sobre una fecha pasada regalaría un acceso más corto del
        concedido, o incluso ya vencido."""
        hoy = hoy_del_gimnasio(self.tenant)
        Tenant.objects.filter(pk=self.tenant.pk).update(
            acceso_hasta=hoy - datetime.timedelta(days=40))
        self._conceder(10)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.acceso_hasta, hoy + datetime.timedelta(days=10))

    def test_cero_revoca_hoy_mismo(self):
        self._conceder(30)
        self._conceder(0)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.acceso_hasta, hoy_del_gimnasio(self.tenant))

    def test_null_quita_el_limite(self):
        self._conceder(30)
        self._conceder(None)
        self.tenant.refresh_from_db()
        self.assertIsNone(self.tenant.acceso_hasta)

    def test_el_listado_tambien_dice_cuanto_acceso_queda(self):
        """No solo la ficha.

        El acceso lo concede el proveedor a mano y caduca solo, así que "¿a
        quién se le acaba esta semana?" es la pregunta con la que se entra al
        panel. Estando el dato solo en la ficha había que abrir los gimnasios
        de uno en uno para responderla, que es tanto como no tenerlo.
        """
        self._conceder(4)

        respuesta = self.client.get('/api/plataforma/tenants/', **self._cab())
        self.assertEqual(respuesta.status_code, 200, respuesta.content)

        filas = respuesta.json()['results']
        fila = next(f for f in filas if f['subdominio'] == self.tenant.subdominio)
        self.assertEqual(fila['dias_de_acceso'], 4)
        self.assertEqual(
            fila['acceso_hasta'],
            str(hoy_del_gimnasio(self.tenant) + datetime.timedelta(days=4)),
        )

    def test_en_el_listado_sin_limite_es_null_y_no_cero(self):
        """`None` es SIN LÍMITE. Enviarlo como 0 pintaría "vence hoy" a
        gimnasios que no tienen ninguna fecha, que son todos los que ya
        existían antes de esta funcionalidad."""
        respuesta = self.client.get('/api/plataforma/tenants/', **self._cab())
        fila = next(f for f in respuesta.json()['results']
                    if f['subdominio'] == self.tenant.subdominio)
        self.assertIsNone(fila['dias_de_acceso'])
        self.assertIsNone(fila['acceso_hasta'])

    def test_conceder_reactiva_un_gimnasio_suspendido(self):
        """Si no, sería darle una llave para una puerta tapiada."""
        Tenant.objects.filter(pk=self.tenant.pk).update(
            estado=Tenant.EstadoTenant.SUSPENDIDO)
        self._conceder(30)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.estado, Tenant.EstadoTenant.ACTIVO)

    def test_un_numero_absurdo_se_rechaza(self):
        """Un cero de más convertiría 30 días en ocho siglos y el acceso
        dejaría de caducar sin que nadie lo note."""
        self.assertEqual(self._conceder(999999).status_code, 400)

    def test_el_proveedor_puede_renovar_un_gimnasio_ya_vencido(self):
        """`/api/plataforma/` está exento del corte: si no, el único que puede
        arreglarlo se quedaría fuera junto con el cliente."""
        Tenant.objects.filter(pk=self.tenant.pk).update(
            acceso_hasta=hoy_del_gimnasio(self.tenant) - datetime.timedelta(days=5))
        cache.clear()
        self.assertEqual(self._conceder(30).status_code, 200)

    def test_queda_en_la_auditoria(self):
        """La traza se escribe desde el panel, que está EXENTO del middleware.

        Sin abrir contexto de gimnasio, RLS rechaza el INSERT y la petición
        revienta con un 500 después de haber concedido el acceso: el cambio
        aplicado y la respuesta rota.
        """
        from apps.auditoria.models import Auditoria

        self.assertEqual(self._conceder(30).status_code, 200)

        with tenant_context(self.tenant.id):
            fila = Auditoria.objects.filter(entidad='tenants').order_by('-fecha_hora').first()

        self.assertIsNotNone(fila)
        self.assertEqual(fila.valor_nuevo['dias_concedidos'], 30)
        # Marcada como acción del PROVEEDOR, no del gimnasio.
        self.assertIsNotNone(fila.usuario_plataforma_id)

    def test_el_gimnasio_ve_cuantos_dias_le_quedan(self):
        """`/api/auth/me/` los devuelve para poder avisarle ANTES del corte.

        Sin este dato, un gimnasio se encuentra un lunes a las seis con que
        nadie puede entrar y el lector no responde, sin aviso previo.
        """
        self._conceder(5)

        respuesta = self.client.get('/api/auth/me/', **_cabeceras(self.usuario, 'conc'))

        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(respuesta.json()['tenant']['dias_de_acceso'], 5)

    def test_sin_limite_no_hay_dias_que_contar(self):
        """`null` y no cero: cero significaría "vence hoy" y dispararía el
        aviso en todos los gimnasios que no usan esto."""
        respuesta = self.client.get('/api/auth/me/', **_cabeceras(self.usuario, 'conc'))
        self.assertIsNone(respuesta.json()['tenant']['dias_de_acceso'])
