"""Batería de biometría (RF-15): cifrado, enrolamiento, lectores y la API del
agente del mostrador.

## Qué se comprueba y qué no

Todo lo que NO toca el hardware. La comparación 1:N la hace el agente en el
PC del mostrador contra el SDK de ZKTeco, que solo corre en Windows y exige
el lector físico conectado: eso no se puede probar aquí y se prueba con el
lector delante. Lo que sí se puede fijar es el contrato del servidor —qué
acepta, qué niega y qué no deja salir nunca— que es donde vive el riesgo
legal y el de seguridad.

## Por qué TestCase y no TransactionTestCase

Mismo razonamiento que ``apps/asistencia/tests/test_api.py``: todo se pega
por HTTP, y ``TenantMiddleware`` resuelve el tenant y abre su propio
``tenant_context`` en CADA petición. ``tenant_context`` aquí solo se usa para
sembrar o para leer al final, nunca para verificar el resultado de un POST.
"""
import base64
import datetime
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from apps.asistencia.models import Asistencia, IntentoBiometricoFallido
from apps.clientes.auth_dispositivo import nuevo_token
from apps.clientes.biometria import cifrar_plantilla, descifrar_plantilla
from apps.clientes.models import (
    AutorizacionDatos,
    Cliente,
    DispositivoBiometrico,
    HuellaCliente,
)
from apps.core.tenant import tenant_context
from apps.membresias.models import Membresia
from apps.organizacion.models import Permiso, Rol, RolPermiso, Sede, Usuario, UsuarioSede
from apps.plataforma.models import Tenant

_ALLOWED_HOSTS_PRUEBA = ['testserver', '.testserver']

# Clave de juguete, generada para estas pruebas. No es la de ningún entorno:
# `BIOMETRIA_KEY` real vive en el entorno y no está en el repositorio.
_CLAVE_PRUEBA = 'oJ8Vd0jHqVGFdRZ0v5uK1hRr2mYb9nJ0dWQpT5kXcLg='

PASSWORD = 'clave-super-segura-123'

#: Bytes cualesquiera: al servidor la plantilla le es opaca. Quien la
#: interpreta es el SDK, en el mostrador.
PLANTILLA = b'\x00ZKFP-plantilla-de-prueba\xff\xfe' * 4


def _b64(datos):
    return base64.b64encode(datos).decode()


def _token_para(usuario):
    access = AccessToken.for_user(usuario)
    access['tenant_id'] = usuario.tenant_id
    return str(access)


def _cabeceras(usuario, subdominio):
    return {
        'HTTP_HOST': f'{subdominio}.testserver',
        'HTTP_AUTHORIZATION': f'Bearer {_token_para(usuario)}',
    }


def _cabeceras_lector(token, subdominio='sin-subdominio'):
    """El agente NO manda subdominio de gimnasio a propósito: en producción
    apunta al dominio único del PaaS. Que funcione así es justo lo que hay que
    comprobar -- el gimnasio tiene que salir del token."""
    return {
        'HTTP_HOST': f'{subdominio}.testserver',
        'HTTP_AUTHORIZATION': f'Dispositivo {token}',
    }


def _sembrar(subdominio, sufijo, *, permisos=('clientes.biometria', 'config.sedes')):
    """Un gimnasio con sede, usuario con permisos, cliente y su autorización
    biométrica otorgada."""
    # `TenantMiddleware` cachea la resolución subdominio -> Tenant durante un
    # minuto, y ese caché sobrevive al ROLLBACK que cierra cada prueba: sin
    # limpiarlo, una clase encuentra el Tenant (ya inexistente) que sembró
    # otra y el middleware rechaza con 403 por "el tenant del token no
    # coincide con el del subdominio".
    cache.clear()

    tenant = Tenant.objects.create(
        nombre_comercial=f'Gimnasio {sufijo}', subdominio=subdominio,
        responsable=f'Responsable {sufijo}', correo=f'contacto.{subdominio}@example.com',
    )

    with tenant_context(tenant.id):
        sede = Sede.objects.create(
            tenant=tenant, nombre=f'Sede {sufijo}', direccion=f'Calle {sufijo} 1-11',
        )
        rol = Rol.objects.create(tenant=tenant, nombre=f'Admin {sufijo}', es_sistema=True)
        por_codigo = {p.codigo: p for p in Permiso.objects.all()}
        RolPermiso.objects.bulk_create([
            RolPermiso(rol=rol, permiso=por_codigo[codigo], tenant=tenant)
            for codigo in permisos
        ])
        usuario = Usuario.objects.create_user(
            correo=f'admin.{subdominio}@example.com', nombre=f'Admin {sufijo}',
            tenant=tenant, rol=rol, password=PASSWORD,
        )
        UsuarioSede.objects.create(usuario=usuario, sede=sede, tenant=tenant)

        cliente = Cliente.objects.create(
            tenant=tenant, sede_origen=sede, nombre=f'Cliente {sufijo}',
            cedula=f'CED-{sufijo}-1', telefono='3000000000', direccion='Calle 1 # 2-3',
        )
        AutorizacionDatos.objects.create(
            tenant=tenant, cliente=cliente,
            tipo=AutorizacionDatos.TipoAutorizacion.BIOMETRIA, otorgada=True,
        )

    return {
        'tenant': tenant, 'sede': sede, 'usuario': usuario, 'cliente': cliente,
        'subdominio': subdominio,
    }


def _crear_lector(datos, nombre='Lector puerta'):
    token, token_hash = nuevo_token(datos['tenant'].id)
    with tenant_context(datos['tenant'].id):
        dispositivo = DispositivoBiometrico.objects.create(
            tenant=datos['tenant'], sede=datos['sede'], nombre=nombre,
            identificador=f'{nombre}-{datos["tenant"].id}', token_hash=token_hash,
        )
    return dispositivo, token


def _enrolar(datos, dedo=HuellaCliente.DedoHuella.INDICE_DERECHO, plantilla=PLANTILLA):
    with tenant_context(datos['tenant'].id):
        return HuellaCliente.objects.create(
            tenant=datos['tenant'], cliente=datos['cliente'], dedo=dedo,
            plantilla_cifrada=cifrar_plantilla(plantilla), calidad=85,
        )


class CifradoTestCase(TestCase):
    """El cifrado de plantillas, aislado de HTTP."""

    databases = {'default', 'ddl'}

    @override_settings(BIOMETRIA_KEY=_CLAVE_PRUEBA)
    def test_ida_y_vuelta(self):
        cifrada = cifrar_plantilla(PLANTILLA)
        self.assertEqual(descifrar_plantilla(cifrada), PLANTILLA)

    @override_settings(BIOMETRIA_KEY=_CLAVE_PRUEBA)
    def test_no_queda_nada_legible(self):
        """La plantilla no debe aparecer, ni entera ni por trozos, en el texto
        cifrado: si apareciera, cifrarla no serviría de nada."""
        cifrada = bytes(cifrar_plantilla(PLANTILLA))
        self.assertNotIn(PLANTILLA, cifrada)
        self.assertNotIn(PLANTILLA[:16], cifrada)

    @override_settings(BIOMETRIA_KEY=_CLAVE_PRUEBA)
    def test_dos_cifrados_de_lo_mismo_son_distintos(self):
        """Fernet lleva IV aleatorio. Importa: si dos cifrados iguales dieran
        el mismo resultado, un volcado de la base delataría qué socios
        comparten dedo enrolado sin necesidad de descifrar nada."""
        self.assertNotEqual(bytes(cifrar_plantilla(PLANTILLA)), bytes(cifrar_plantilla(PLANTILLA)))


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA, BIOMETRIA_KEY=_CLAVE_PRUEBA)
class EnrolamientoTestCase(TestCase):
    """``/api/clientes/{id}/huellas/``."""

    databases = {'default', 'ddl'}

    def setUp(self):
        self.datos = _sembrar('biogim', 'BIO')
        self.cabeceras = _cabeceras(self.datos['usuario'], 'biogim')
        self.url = f'/api/clientes/{self.datos["cliente"].id}/huellas/'

    def _cuerpo(self, **extra):
        return {
            'dedo': HuellaCliente.DedoHuella.INDICE_DERECHO,
            'plantilla': _b64(PLANTILLA),
            'calidad': 85,
            **extra,
        }

    def test_enrolar_guarda_la_plantilla_cifrada(self):
        respuesta = self.client.post(
            self.url, self._cuerpo(), content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)

        with tenant_context(self.datos['tenant'].id):
            huella = HuellaCliente.objects.get(cliente=self.datos['cliente'])
        guardado = bytes(huella.plantilla_cifrada)
        self.assertNotEqual(guardado, PLANTILLA)
        self.assertEqual(descifrar_plantilla(guardado), PLANTILLA)

    def test_la_respuesta_nunca_trae_la_plantilla(self):
        respuesta = self.client.post(
            self.url, self._cuerpo(), content_type='application/json', **self.cabeceras,
        )
        self.assertNotIn('plantilla', respuesta.json())
        self.assertNotIn('plantilla_cifrada', respuesta.json())

    def test_el_listado_tampoco(self):
        _enrolar(self.datos)
        respuesta = self.client.get(self.url, **self.cabeceras)
        self.assertEqual(respuesta.status_code, 200)
        cuerpo = respuesta.json()
        fila = cuerpo['results'][0] if isinstance(cuerpo, dict) else cuerpo[0]
        self.assertNotIn('plantilla', fila)
        self.assertNotIn('plantilla_cifrada', fila)
        self.assertEqual(fila['dedo'], HuellaCliente.DedoHuella.INDICE_DERECHO)

    def test_sin_autorizacion_biometrica_no_se_puede_enrolar(self):
        """Ley 1581: la biometría es dato sensible y exige autorización
        expresa. Es la comprobación más importante de este archivo."""
        with tenant_context(self.datos['tenant'].id):
            self.datos['cliente'].autorizaciones.filter(
                tipo=AutorizacionDatos.TipoAutorizacion.BIOMETRIA,
            ).delete()

        respuesta = self.client.post(
            self.url, self._cuerpo(), content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        with tenant_context(self.datos['tenant'].id):
            self.assertFalse(HuellaCliente.objects.filter(cliente=self.datos['cliente']).exists())

    def test_autorizacion_revocada_tampoco(self):
        from django.utils import timezone

        with tenant_context(self.datos['tenant'].id):
            self.datos['cliente'].autorizaciones.filter(
                tipo=AutorizacionDatos.TipoAutorizacion.BIOMETRIA,
            ).update(revocada_en=timezone.now())

        respuesta = self.client.post(
            self.url, self._cuerpo(), content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 400, respuesta.content)

    def test_calidad_baja_se_rechaza(self):
        """Aceptar una captura mala condena al socio a pelearse con el lector
        cada mañana; es mejor pedirle el dedo otra vez ahora."""
        respuesta = self.client.post(
            self.url, self._cuerpo(calidad=20), content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn('calidad', respuesta.json())

    def test_reenrolar_el_mismo_dedo_sustituye(self):
        _enrolar(self.datos, plantilla=b'plantilla-vieja')
        respuesta = self.client.post(
            self.url, self._cuerpo(), content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)

        with tenant_context(self.datos['tenant'].id):
            huellas = list(HuellaCliente.objects.filter(cliente=self.datos['cliente']))
        self.assertEqual(len(huellas), 1)
        self.assertEqual(descifrar_plantilla(bytes(huellas[0].plantilla_cifrada)), PLANTILLA)

    def test_borrar_una_huella_la_elimina_de_verdad(self):
        """Baja REAL, no lógica: un dato biométrico revocado tiene que
        desaparecer, no quedarse marcado."""
        huella = _enrolar(self.datos)
        respuesta = self.client.delete(f'{self.url}{huella.id}/', **self.cabeceras)
        self.assertEqual(respuesta.status_code, 204)
        with tenant_context(self.datos['tenant'].id):
            self.assertFalse(HuellaCliente.objects.filter(pk=huella.id).exists())

    def test_sin_el_permiso_no_se_enrola(self):
        otro = _sembrar('biogimb', 'BIOB', permisos=('clientes.ver',))
        respuesta = self.client.post(
            f'/api/clientes/{otro["cliente"].id}/huellas/', self._cuerpo(),
            content_type='application/json', **_cabeceras(otro['usuario'], 'biogimb'),
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.content)

    @override_settings(BIOMETRIA_KEY='')
    def test_sin_clave_configurada_responde_503_y_no_un_500(self):
        respuesta = self.client.post(
            self.url, self._cuerpo(), content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 503)
        self.assertIn('clave de cifrado', respuesta.json()['detail'])


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA, BIOMETRIA_KEY=_CLAVE_PRUEBA)
class AutorizacionBiometricaTestCase(TestCase):
    """``/api/clientes/{id}/autorizacion-biometrica/``."""

    databases = {'default', 'ddl'}

    def setUp(self):
        self.datos = _sembrar('bioaut', 'AUT')
        self.cabeceras = _cabeceras(self.datos['usuario'], 'bioaut')
        self.url = f'/api/clientes/{self.datos["cliente"].id}/autorizacion-biometrica/'

    def _autorizacion(self):
        with tenant_context(self.datos['tenant'].id):
            return self.datos['cliente'].autorizaciones.get(
                tipo=AutorizacionDatos.TipoAutorizacion.BIOMETRIA,
            )

    def test_otorgarla_a_un_cliente_que_no_la_tenia(self):
        """El caso del día en que se instala el lector: todos los socios ya
        existentes se crearon sin ella."""
        with tenant_context(self.datos['tenant'].id):
            self.datos['cliente'].autorizaciones.all().delete()

        respuesta = self.client.post(
            self.url, {'otorgada': True}, content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertTrue(self._autorizacion().otorgada)

        # Y ahora sí se le puede enrolar.
        enrolamiento = self.client.post(
            f'/api/clientes/{self.datos["cliente"].id}/huellas/',
            {
                'dedo': HuellaCliente.DedoHuella.INDICE_DERECHO,
                'plantilla': _b64(PLANTILLA), 'calidad': 85,
            },
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(enrolamiento.status_code, 201, enrolamiento.content)

    def test_retirarla_borra_las_huellas(self):
        """Retirar el consentimiento obliga a dejar de tratar el dato:
        conservar la plantilla "por si acaso" sería justo lo que el socio
        acaba de prohibir."""
        _enrolar(self.datos)
        respuesta = self.client.post(
            self.url, {'otorgada': False}, content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(respuesta.json()['huellas_eliminadas'], 1)

        with tenant_context(self.datos['tenant'].id):
            self.assertFalse(HuellaCliente.objects.filter(cliente=self.datos['cliente']).exists())
        self.assertIsNotNone(self._autorizacion().revocada_en)

    def test_tras_retirarla_ya_no_se_puede_enrolar(self):
        self.client.post(
            self.url, {'otorgada': False}, content_type='application/json', **self.cabeceras,
        )
        respuesta = self.client.post(
            f'/api/clientes/{self.datos["cliente"].id}/huellas/',
            {
                'dedo': HuellaCliente.DedoHuella.INDICE_DERECHO,
                'plantilla': _b64(PLANTILLA), 'calidad': 85,
            },
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 400, respuesta.content)

    def test_volver_a_otorgarla_limpia_la_revocacion(self):
        """Es una autorización NUEVA, no la resurrección de la vieja: si
        quedara `revocada_en`, el socio que se arrepiente no podría
        enrolarse."""
        self.client.post(
            self.url, {'otorgada': False}, content_type='application/json', **self.cabeceras,
        )
        self.client.post(
            self.url, {'otorgada': True}, content_type='application/json', **self.cabeceras,
        )
        autorizacion = self._autorizacion()
        self.assertTrue(autorizacion.otorgada)
        self.assertIsNone(autorizacion.revocada_en)

    def test_queda_en_la_auditoria(self):
        """Alguien puede tener que demostrar años después que el socio
        autorizó, o que pidió que se le borrara."""
        from apps.auditoria.models import Auditoria

        _enrolar(self.datos)
        self.client.post(
            self.url, {'otorgada': False}, content_type='application/json', **self.cabeceras,
        )
        with tenant_context(self.datos['tenant'].id):
            fila = Auditoria.objects.filter(
                entidad='autorizaciones_datos', entidad_id=self.datos['cliente'].id,
            ).order_by('-fecha_hora').first()
        self.assertIsNotNone(fila)
        self.assertEqual(fila.accion, Auditoria.AccionAuditoria.AUTORIZAR)
        self.assertIs(fila.valor_nuevo['autorizacion_biometria'], False)
        self.assertEqual(fila.valor_nuevo['huellas_eliminadas'], 1)

    def test_sin_el_permiso_no_se_toca(self):
        otro = _sembrar('bioaut2', 'AUT2', permisos=('clientes.ver',))
        respuesta = self.client.post(
            f'/api/clientes/{otro["cliente"].id}/autorizacion-biometrica/',
            {'otorgada': False}, content_type='application/json',
            **_cabeceras(otro['usuario'], 'bioaut2'),
        )
        self.assertEqual(respuesta.status_code, 403, respuesta.content)


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA, BIOMETRIA_KEY=_CLAVE_PRUEBA)
class LectoresTestCase(TestCase):
    """``/api/dispositivos-biometricos/``."""

    databases = {'default', 'ddl'}

    def setUp(self):
        self.datos = _sembrar('biolec', 'LEC')
        self.cabeceras = _cabeceras(self.datos['usuario'], 'biolec')

    def test_registrar_devuelve_el_token_una_sola_vez(self):
        respuesta = self.client.post(
            '/api/dispositivos-biometricos/',
            {'nombre': 'Puerta', 'identificador': 'PC-MOSTRADOR-1', 'sede': self.datos['sede'].id},
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        token = respuesta.json()['token']

        listado = self.client.get('/api/dispositivos-biometricos/', **self.cabeceras).json()
        filas = listado['results'] if isinstance(listado, dict) else listado
        self.assertNotIn('token', filas[0])
        self.assertNotIn('token_hash', filas[0])
        # Y el token que se entregó tiene que servir de verdad para entrar.
        self.assertEqual(
            self.client.get('/api/biometria/sincronizar/', **_cabeceras_lector(token)).status_code,
            200,
        )

    def test_el_token_lleva_el_gimnasio_delante(self):
        """Es lo que permite que el agente se autentique en un dominio único,
        sin subdominio del que deducir el gimnasio."""
        _dispositivo, token = _crear_lector(self.datos)
        self.assertTrue(token.startswith(f'{self.datos["tenant"].id}.'))

    def test_regenerar_invalida_el_anterior(self):
        dispositivo, token_viejo = _crear_lector(self.datos)
        respuesta = self.client.post(
            f'/api/dispositivos-biometricos/{dispositivo.id}/regenerar-token/',
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        token_nuevo = respuesta.json()['token']

        self.assertEqual(
            self.client.get(
                '/api/biometria/sincronizar/', **_cabeceras_lector(token_viejo),
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.get(
                '/api/biometria/sincronizar/', **_cabeceras_lector(token_nuevo),
            ).status_code,
            200,
        )

    def test_dar_de_baja_un_lector_apaga_su_token(self):
        dispositivo, token = _crear_lector(self.datos)
        self.assertEqual(
            self.client.delete(
                f'/api/dispositivos-biometricos/{dispositivo.id}/', **self.cabeceras,
            ).status_code,
            204,
        )
        self.assertEqual(
            self.client.get('/api/biometria/sincronizar/', **_cabeceras_lector(token)).status_code,
            401,
        )


@override_settings(ALLOWED_HOSTS=_ALLOWED_HOSTS_PRUEBA, BIOMETRIA_KEY=_CLAVE_PRUEBA)
class AgenteTestCase(TestCase):
    """``/api/biometria/...``: lo que consume el agente del mostrador."""

    databases = {'default', 'ddl'}

    def setUp(self):
        self.datos = _sembrar('bioage', 'AGE')
        self.dispositivo, self.token = _crear_lector(self.datos)
        self.cabeceras = _cabeceras_lector(self.token)

    # --- Autenticación ---

    def test_el_jwt_de_una_persona_no_abre_los_endpoints_del_agente(self):
        """Aunque sea el dueño del gimnasio. La sincronización entrega
        plantillas biométricas en claro: solo la abre un lector."""
        respuesta = self.client.get(
            '/api/biometria/sincronizar/', **_cabeceras(self.datos['usuario'], 'bioage'),
        )
        self.assertIn(respuesta.status_code, (401, 403), respuesta.content)

    def test_token_inventado_no_entra(self):
        falso = f'{self.datos["tenant"].id}.token-que-me-acabo-de-inventar'
        self.assertEqual(
            self.client.get('/api/biometria/sincronizar/', **_cabeceras_lector(falso)).status_code,
            401,
        )

    def test_token_sin_gimnasio_no_entra(self):
        self.assertEqual(
            self.client.get(
                '/api/biometria/sincronizar/', **_cabeceras_lector('token-suelto-sin-punto'),
            ).status_code,
            401,
        )

    def test_el_secreto_de_un_gimnasio_no_sirve_con_el_id_de_otro(self):
        """Cambiar el número de delante no debe abrir la puerta de otro
        gimnasio: el secreto se sigue verificando contra el hash guardado."""
        otro = _sembrar('bioage2', 'AGE2')
        _tenant_id, secreto = self.token.split('.', 1)
        suplantado = f'{otro["tenant"].id}.{secreto}'
        self.assertEqual(
            self.client.get(
                '/api/biometria/sincronizar/', **_cabeceras_lector(suplantado),
            ).status_code,
            401,
        )

    # --- Sincronización ---

    def test_sincronizar_devuelve_las_plantillas_descifradas(self):
        _enrolar(self.datos)
        respuesta = self.client.get('/api/biometria/sincronizar/', **self.cabeceras)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)

        cuerpo = respuesta.json()
        self.assertEqual(len(cuerpo['plantillas']), 1)
        fila = cuerpo['plantillas'][0]
        self.assertEqual(fila['cliente_id'], self.datos['cliente'].id)
        self.assertEqual(base64.b64decode(fila['plantilla']), PLANTILLA)
        self.assertEqual(cuerpo['sede']['id'], self.datos['sede'].id)

    def test_no_se_manda_la_huella_de_un_cliente_dado_de_baja(self):
        """Un socio inactivo no debe poder abrir la puerta, y dejar su
        plantilla en un PC del mostrador sería conservar un dato sensible sin
        motivo."""
        _enrolar(self.datos)
        with tenant_context(self.datos['tenant'].id):
            Cliente.objects.filter(pk=self.datos['cliente'].id).update(activo=False)

        cuerpo = self.client.get('/api/biometria/sincronizar/', **self.cabeceras).json()
        self.assertEqual(cuerpo['plantillas'], [])

    def test_un_lector_no_ve_las_huellas_de_otro_gimnasio(self):
        _enrolar(self.datos)
        otro = _sembrar('bioage3', 'AGE3')
        _enrolar(otro)
        _dispositivo_otro, token_otro = _crear_lector(otro)

        cuerpo = self.client.get('/api/biometria/sincronizar/', **self.cabeceras).json()
        self.assertEqual([f['cliente_id'] for f in cuerpo['plantillas']],
                         [self.datos['cliente'].id])

        cuerpo_otro = self.client.get(
            '/api/biometria/sincronizar/', **_cabeceras_lector(token_otro),
        ).json()
        self.assertEqual([f['cliente_id'] for f in cuerpo_otro['plantillas']],
                         [otro['cliente'].id])

    def test_sincronizar_deja_constancia_de_cuando_fue(self):
        respuesta = self.client.get('/api/biometria/sincronizar/', **self.cabeceras)
        self.assertIsNotNone(respuesta.json()['sincronizado_en'])
        with tenant_context(self.datos['tenant'].id):
            self.dispositivo.refresh_from_db()
        self.assertIsNotNone(self.dispositivo.ultima_sincronizacion)

    # --- Asistencia por huella ---

    def _dar_membresia_vigente(self):
        import datetime

        from apps.membresias.models import Plan

        hoy = datetime.date.today()
        with tenant_context(self.datos['tenant'].id):
            plan = Plan.objects.create(
                tenant=self.datos['tenant'], nombre='Mensual', tipo=Plan.TipoPlan.MENSUAL,
                duracion_dias=30, precio=Decimal('80000.00'),
            )
            Membresia.objects.create(
                tenant=self.datos['tenant'], cliente=self.datos['cliente'], plan=plan,
                sede=self.datos['sede'], vendedor=self.datos['usuario'],
                precio_pagado=plan.precio,
                fecha_inicio=hoy - datetime.timedelta(days=1),
                fecha_fin=hoy + datetime.timedelta(days=20),
            )

    def test_asistencia_por_huella_se_registra_en_la_sede_del_lector(self):
        self._dar_membresia_vigente()
        respuesta = self.client.post(
            '/api/biometria/asistencia/', {'cliente': self.datos['cliente'].id},
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)

        with tenant_context(self.datos['tenant'].id):
            asistencia = Asistencia.objects.get(pk=respuesta.json()['asistencia_id'])
        self.assertEqual(asistencia.metodo, Asistencia.MetodoAsistencia.HUELLA)
        self.assertEqual(asistencia.sede_id, self.datos['sede'].id)
        self.assertEqual(asistencia.cliente_id, self.datos['cliente'].id)
        self.assertTrue(asistencia.con_membresia_vigente)
        # Un lector no es una persona: no puede quedar como si alguien del
        # mostrador hubiera registrado el ingreso.
        self.assertIsNone(asistencia.autorizado_por_id)

    def test_sin_membresia_vigente_se_le_manda_al_mostrador(self):
        """El mensaje lo lee el SOCIO en la pantalla del lector, así que no
        puede hablarle de `autorizado_por_id`: nadie puede autorizar desde la
        puerta."""
        respuesta = self.client.post(
            '/api/biometria/asistencia/', {'cliente': self.datos['cliente'].id},
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        detalle = respuesta.json()['detail']
        self.assertIn('mostrador', detalle)
        self.assertIn(self.datos['cliente'].nombre, detalle)
        self.assertNotIn('autorizado_por_id', detalle)

    def test_el_antipassback_tambien_aplica_por_huella(self):
        """Una entrada por huella no puede saltarse lo que una entrada por
        cédula respeta: las dos pasan por el mismo servicio."""
        self._dar_membresia_vigente()
        cuerpo = {'cliente': self.datos['cliente'].id}
        primera = self.client.post(
            '/api/biometria/asistencia/', cuerpo,
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(primera.status_code, 201, primera.content)

        segunda = self.client.post(
            '/api/biometria/asistencia/', cuerpo,
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(segunda.status_code, 400, segunda.content)
        self.assertIn('antipassback', segunda.json()['detail'])

    def test_un_lector_no_puede_registrar_a_un_cliente_de_otro_gimnasio(self):
        otro = _sembrar('bioage4', 'AGE4')
        respuesta = self.client.post(
            '/api/biometria/asistencia/', {'cliente': otro['cliente'].id},
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 404, respuesta.content)

    def test_una_entrada_encolada_se_registra_con_su_hora_real(self):
        """El agente guarda las entradas mientras no hay internet.

        Sin esto, una mañana entera de asistencias quedaría registrada a la
        hora en que volvió la conexión, y el informe de horas pico —que es
        para lo que se mira— diría cualquier cosa.
        """
        self._dar_membresia_vigente()
        hace_dos_horas = timezone.now() - datetime.timedelta(hours=2)

        respuesta = self.client.post(
            '/api/biometria/asistencia/',
            {
                'cliente': self.datos['cliente'].id,
                'fecha_hora': hace_dos_horas.isoformat(),
                'registrado_offline': True,
            },
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)

        with tenant_context(self.datos['tenant'].id):
            asistencia = Asistencia.objects.get(pk=respuesta.json()['asistencia_id'])

        self.assertAlmostEqual(
            asistencia.fecha_hora, hace_dos_horas, delta=datetime.timedelta(seconds=2),
        )
        # El esquema ya preveía distinguir el hecho de su llegada.
        self.assertTrue(asistencia.registrado_offline)
        self.assertIsNotNone(asistencia.sincronizado_en)

    def test_mandar_la_hora_no_marca_la_entrada_como_offline(self):
        """El lector manda la hora SIEMPRE, porque es más exacta que el
        momento en que llega la petición. Si de eso se dedujera que estuvo sin
        conexión, toda entrada por huella quedaría marcada y la columna
        dejaría de distinguir nada."""
        self._dar_membresia_vigente()
        ahora = timezone.now()

        respuesta = self.client.post(
            '/api/biometria/asistencia/',
            {'cliente': self.datos['cliente'].id, 'fecha_hora': ahora.isoformat()},
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)

        with tenant_context(self.datos['tenant'].id):
            asistencia = Asistencia.objects.get(pk=respuesta.json()['asistencia_id'])

        self.assertAlmostEqual(asistencia.fecha_hora, ahora, delta=datetime.timedelta(seconds=2))
        self.assertFalse(asistencia.registrado_offline)
        self.assertIsNone(asistencia.sincronizado_en)

    def test_una_entrada_sin_hora_tampoco(self):
        self._dar_membresia_vigente()
        respuesta = self.client.post(
            '/api/biometria/asistencia/', {'cliente': self.datos['cliente'].id},
            content_type='application/json', **self.cabeceras,
        )
        with tenant_context(self.datos['tenant'].id):
            asistencia = Asistencia.objects.get(pk=respuesta.json()['asistencia_id'])

        self.assertFalse(asistencia.registrado_offline)
        self.assertIsNone(asistencia.sincronizado_en)

    def test_no_se_puede_fechar_una_entrada_en_el_futuro(self):
        """El reloj del PC del mostrador lo pone cualquiera: la hora se acepta
        para corregir un retraso de reporte, no para inventar historia."""
        self._dar_membresia_vigente()
        respuesta = self.client.post(
            '/api/biometria/asistencia/',
            {
                'cliente': self.datos['cliente'].id,
                'fecha_hora': (timezone.now() + datetime.timedelta(hours=3)).isoformat(),
            },
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 400, respuesta.content)
        self.assertIn('futuro', str(respuesta.json()))

    def test_no_se_acepta_una_entrada_de_hace_mas_de_un_dia(self):
        self._dar_membresia_vigente()
        respuesta = self.client.post(
            '/api/biometria/asistencia/',
            {
                'cliente': self.datos['cliente'].id,
                'fecha_hora': (timezone.now() - datetime.timedelta(days=3)).isoformat(),
            },
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 400, respuesta.content)

    def test_el_antipassback_se_mide_desde_el_momento_del_ingreso(self):
        """Dos entradas encoladas separadas por horas NO son un passback.

        Si se comparara con la hora actual en vez de con la del ingreso, un
        lote de asistencias que llega junto tras un corte de red se rechazaría
        entero salvo la primera.
        """
        self._dar_membresia_vigente()
        ahora = timezone.now()

        primera = self.client.post(
            '/api/biometria/asistencia/',
            {
                'cliente': self.datos['cliente'].id,
                'fecha_hora': (ahora - datetime.timedelta(hours=5)).isoformat(),
            },
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(primera.status_code, 201, primera.content)

        segunda = self.client.post(
            '/api/biometria/asistencia/',
            {
                'cliente': self.datos['cliente'].id,
                'fecha_hora': (ahora - datetime.timedelta(hours=1)).isoformat(),
            },
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(segunda.status_code, 201, segunda.content)

    # --- Intentos fallidos ---

    def test_intento_fallido_guarda_el_hecho_sin_la_captura(self):
        respuesta = self.client.post(
            '/api/biometria/intento-fallido/', {'calidad_captura': 31},
            content_type='application/json', **self.cabeceras,
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)

        with tenant_context(self.datos['tenant'].id):
            intento = IntentoBiometricoFallido.objects.get()
        self.assertEqual(intento.calidad_captura, 31)
        self.assertEqual(intento.sede_id, self.datos['sede'].id)
        self.assertEqual(intento.dispositivo_id, self.dispositivo.id)
        # No existe ningún campo donde pudiera haber quedado la captura.
        self.assertFalse(hasattr(intento, 'plantilla'))
        self.assertFalse(hasattr(intento, 'imagen'))
