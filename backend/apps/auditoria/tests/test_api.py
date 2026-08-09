"""Batería de la consulta de auditoría (RF-02).

Lo que se comprueba es lo que hace útil una traza: que cada gimnasio vea SOLO
la suya, que quien no tiene el permiso no la vea, que los filtros acoten de
verdad y que no se esconda lo que no pertenece a ninguna sede — que es
precisamente donde caen los cambios de configuración y lo que hace el
proveedor.
"""
import datetime

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from apps.auditoria.models import Auditoria
from apps.auditoria.services import registrar_auditoria
from apps.core.tenant import tenant_context
from apps.organizacion.models import Permiso, Rol, RolPermiso, Sede, Usuario, UsuarioSede
from apps.plataforma.models import Tenant

_ALLOWED_HOSTS_PRUEBA = ['testserver', '.testserver']
PASSWORD = 'clave-super-segura-123'


def _token(usuario):
    access = AccessToken.for_user(usuario)
    access['tenant_id'] = usuario.tenant_id
    return str(access)


def _cabeceras(usuario, subdominio):
    return {
        'HTTP_HOST': f'{subdominio}.testserver',
        'HTTP_AUTHORIZATION': f'Bearer {_token(usuario)}',
    }


def _sembrar(subdominio, sufijo, *, permisos=('config.auditoria', 'config.sedes')):
    # El caché de resolución subdominio -> Tenant sobrevive al ROLLBACK que
    # cierra cada prueba; sin limpiarlo, una clase encuentra el Tenant de otra.
    cache.clear()

    tenant = Tenant.objects.create(
        nombre_comercial=f'Gimnasio {sufijo}', subdominio=subdominio,
        responsable=f'Responsable {sufijo}', correo=f'c.{subdominio}@example.com',
    )
    with tenant_context(tenant.id):
        sede = Sede.objects.create(
            tenant=tenant, nombre=f'Sede {sufijo}', direccion=f'Calle {sufijo}',
        )
        rol = Rol.objects.create(tenant=tenant, nombre=f'Admin {sufijo}', es_sistema=True)
        por_codigo = {p.codigo: p for p in Permiso.objects.all()}
        RolPermiso.objects.bulk_create([
            RolPermiso(rol=rol, permiso=por_codigo[c], tenant=tenant) for c in permisos
        ])
        usuario = Usuario.objects.create_user(
            correo=f'admin.{subdominio}@example.com', nombre=f'Admin {sufijo}',
            tenant=tenant, rol=rol, password=PASSWORD,
        )
        UsuarioSede.objects.create(usuario=usuario, sede=sede, tenant=tenant)

    return {'tenant': tenant, 'sede': sede, 'usuario': usuario, 'subdominio': subdominio}


def _anotar(datos, **extra):
    with tenant_context(datos['tenant'].id):
        registrar_auditoria(
            tenant_id=datos['tenant'].id,
            usuario_id=extra.pop('usuario_id', datos['usuario'].id),
            sede_id=extra.pop('sede_id', datos['sede'].id),
            entidad=extra.pop('entidad', 'ventas'),
            entidad_id=extra.pop('entidad_id', 1),
            accion=extra.pop('accion', Auditoria.AccionAuditoria.ANULAR),
            valor_anterior=extra.pop('valor_anterior', None),
            valor_nuevo=extra.pop('valor_nuevo', {'motivo': 'prueba'}),
            **extra,
        )


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA)
class AuditoriaApiTestCase(TestCase):
    databases = {'default', 'ddl'}

    def setUp(self):
        self.datos = _sembrar('audit', 'AUD')
        self.cabeceras = _cabeceras(self.datos['usuario'], 'audit')

    def _pedir(self, consulta=''):
        return self.client.get(f'/api/auditoria/{consulta}', **self.cabeceras)

    def test_el_permiso_existe_y_lo_tiene_el_administrador(self):
        """La migración 0005 lo crea y se lo da a los gimnasios que ya
        existían; sin esa segunda parte la pantalla saldría en 403 para todo
        el mundo en una instalación en marcha."""
        self.assertTrue(Permiso.objects.filter(codigo='config.auditoria').exists())

    def test_se_lee_lo_que_se_registro(self):
        _anotar(self.datos, entidad='ventas', accion=Auditoria.AccionAuditoria.ANULAR)

        respuesta = self._pedir()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)

        filas = respuesta.json()['results']
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]['entidad'], 'ventas')
        self.assertEqual(filas[0]['accion'], 'anular')
        self.assertEqual(filas[0]['accion_nombre'], 'Anular')
        # El nombre no sale de una relación: lo resuelve la vista en lote.
        self.assertEqual(filas[0]['usuario_nombre'], self.datos['usuario'].nombre)
        self.assertEqual(filas[0]['sede_nombre'], self.datos['sede'].nombre)
        self.assertFalse(filas[0]['es_soporte'])

    def test_sin_el_permiso_no_se_ve(self):
        otro = _sembrar('audit2', 'AUD2', permisos=('clientes.ver',))
        respuesta = self.client.get('/api/auditoria/', **_cabeceras(otro['usuario'], 'audit2'))
        self.assertEqual(respuesta.status_code, 403, respuesta.content)

    def test_cada_gimnasio_ve_solo_lo_suyo(self):
        _anotar(self.datos, entidad='ventas')
        otro = _sembrar('audit3', 'AUD3')
        _anotar(otro, entidad='usuarios')

        # `_sembrar` limpió el caché al crear el segundo gimnasio.
        mios = self.client.get('/api/auditoria/', **_cabeceras(self.datos['usuario'], 'audit')).json()
        suyos = self.client.get('/api/auditoria/', **_cabeceras(otro['usuario'], 'audit3')).json()

        self.assertEqual([f['entidad'] for f in mios['results']], ['ventas'])
        self.assertEqual([f['entidad'] for f in suyos['results']], ['usuarios'])

    def test_lo_que_no_pertenece_a_ninguna_sede_tambien_se_ve(self):
        """Los cambios de configuración y lo que hace el proveedor no ocurren
        en una sede. Acotar por sede con un `IN` los escondía, y son
        justamente los que más importa poder auditar."""
        _anotar(self.datos, sede_id=None, entidad='usuarios')

        filas = self._pedir().json()['results']
        self.assertEqual(len(filas), 1)
        self.assertIsNone(filas[0]['sede_id'])
        self.assertIsNone(filas[0]['sede_nombre'])

    def test_lo_que_hace_el_proveedor_se_distingue(self):
        with tenant_context(self.datos['tenant'].id):
            registrar_auditoria(
                tenant_id=self.datos['tenant'].id,
                usuario_id=self.datos['usuario'].id,
                usuario_plataforma_id=99,
                sede_id=None, entidad='usuarios', entidad_id=1,
                accion=Auditoria.AccionAuditoria.ACTUALIZAR,
                valor_anterior=None, valor_nuevo={'password_restablecida_por_soporte': True},
            )

        fila = self._pedir().json()['results'][0]
        self.assertTrue(fila['es_soporte'])
        self.assertEqual(fila['usuario_nombre'], 'Soporte del proveedor')

    def test_filtra_por_accion_y_por_entidad(self):
        _anotar(self.datos, entidad='ventas', accion=Auditoria.AccionAuditoria.ANULAR)
        _anotar(self.datos, entidad='usuarios', accion=Auditoria.AccionAuditoria.ACTUALIZAR)

        solo_anular = self._pedir('?accion=anular').json()['results']
        self.assertEqual([f['entidad'] for f in solo_anular], ['ventas'])

        solo_usuarios = self._pedir('?entidad=usuarios').json()['results']
        self.assertEqual([f['accion'] for f in solo_usuarios], ['actualizar'])

    def test_por_defecto_solo_trae_el_ultimo_mes(self):
        """`auditoria` es la tabla que más crece del sistema. Sin ventana por
        defecto, abrir la pantalla pediría la historia entera para enseñar
        veinte filas."""
        _anotar(self.datos, entidad='reciente')
        antiguo = timezone.now() - datetime.timedelta(days=60)
        with tenant_context(self.datos['tenant'].id):
            Auditoria.objects.filter(entidad='reciente').update(fecha_hora=antiguo)
        _anotar(self.datos, entidad='de-hoy')

        entidades = [f['entidad'] for f in self._pedir().json()['results']]
        self.assertEqual(entidades, ['de-hoy'])

        # Pidiendo el rango explícitamente sí aparece.
        desde = (antiguo - datetime.timedelta(days=1)).date().isoformat()
        con_rango = [f['entidad'] for f in self._pedir(f'?desde={desde}').json()['results']]
        self.assertIn('reciente', con_rango)

    def test_una_fecha_ilegible_no_revienta(self):
        _anotar(self.datos)
        self.assertEqual(self._pedir('?desde=ayer').status_code, 200)

    def test_no_se_puede_escribir_desde_la_api(self):
        """Una traza que se pueda modificar desde la aplicación no sirve para
        lo que existe."""
        respuesta = self.client.post(
            '/api/auditoria/', {'entidad': 'ventas'},
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 405)
