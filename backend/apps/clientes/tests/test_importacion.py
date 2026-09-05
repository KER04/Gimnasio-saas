"""Pruebas del comando ``importar_clientes``.

El comando escribe en producción, así que lo que se comprueba aquí es
exactamente lo que puede salir caro si falla: que el modo de prueba NO
escriba, que una segunda pasada no duplique a nadie, y que las membresías ya
vencidas se queden fuera.

El .xlsx se construye a mano (un zip con XML dentro, igual que lo lee el
comando) en vez de meter un archivo de ejemplo en el repositorio: los datos
reales de esta importación son nombres de personas y no deben vivir en git.
"""
import datetime
import tempfile
import zipfile
from decimal import Decimal
from pathlib import Path

from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase

from apps.clientes.models import Cliente
from apps.core.tenant import tenant_context
from apps.membresias.models import Membresia, Plan
from apps.ventas.tests.factories import crear_escenario_pos

EPOCA_EXCEL = datetime.date(1899, 12, 30)


def serial(fecha):
    """Fecha -> serial de Excel, la forma en que viaja en el archivo real."""
    return (fecha - EPOCA_EXCEL).days


def escribir_xlsx(ruta, filas):
    """Construye el .xlsx mínimo que sabe leer el comando: cadenas en
    ``sharedStrings`` (como las escribe Excel de verdad) y números sueltos
    para fechas e importes."""
    textos, indice_texto = [], {}

    def indice(valor):
        if valor not in indice_texto:
            indice_texto[valor] = len(textos)
            textos.append(valor)
        return indice_texto[valor]

    filas_xml = []
    for numero, fila in enumerate(filas, start=1):
        celdas = []
        for columna, valor in enumerate(fila):
            if valor is None or valor == '':
                continue
            ref = f'{chr(65 + columna)}{numero}'
            if isinstance(valor, str):
                celdas.append(f'<c r="{ref}" t="s"><v>{indice(valor)}</v></c>')
            else:
                celdas.append(f'<c r="{ref}"><v>{valor}</v></c>')
        filas_xml.append(f'<row r="{numero}">{"".join(celdas)}</row>')

    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    hoja = f'<?xml version="1.0"?><worksheet xmlns="{ns}"><sheetData>{"".join(filas_xml)}</sheetData></worksheet>'
    compartidas = ''.join(f'<si><t>{t}</t></si>' for t in textos)
    cadenas = (
        f'<?xml version="1.0"?><sst xmlns="{ns}" count="{len(textos)}" '
        f'uniqueCount="{len(textos)}">{compartidas}</sst>'
    )

    with zipfile.ZipFile(ruta, 'w') as z:
        z.writestr('xl/worksheets/sheet1.xml', hoja)
        z.writestr('xl/sharedStrings.xml', cadenas)


class ImportarClientesTestCase(TestCase):
    databases = {'default', 'ddl'}
    SUBDOMINIO = 'import-cli'
    HOY = datetime.date(2026, 8, 29)

    @classmethod
    def setUpTestData(cls):
        cache.clear()
        cls.datos = crear_escenario_pos(cls.SUBDOMINIO, 'IM')
        with tenant_context(cls.datos['tenant'].id):
            cls.plan_quincenal = Plan.objects.create(
                tenant=cls.datos['tenant'], nombre='Quincenal', tipo='quincenal',
                duracion_dias=15, precio=Decimal('33000.00'),
            )
            cls.plan_semanal = Plan.objects.create(
                tenant=cls.datos['tenant'], nombre='Semanal', tipo='Semanal',
                duracion_dias=7, precio=Decimal('20000.00'),
            )

    def setUp(self):
        self.directorio = tempfile.TemporaryDirectory()
        self.addCleanup(self.directorio.cleanup)
        self.archivo = str(Path(self.directorio.name) / 'clientes.xlsx')
        escribir_xlsx(self.archivo, [
            ['Nombre', 'Fecha ENTRADA', 'Tipo de sesión', 'Fecha de finalización', 'Pago', '', 'Estado'],
            # Vigente.
            ['Ana Delgado', serial(datetime.date(2026, 8, 20)), 'Quincenal',
             serial(datetime.date(2026, 9, 4)), 33000, '', 'ACTIVO'],
            # Vigente, frecuencia propia del gimnasio.
            ['Ader Rojas', serial(datetime.date(2026, 8, 25)), 'Semanal',
             serial(datetime.date(2026, 9, 1)), 20000, '', 'ACTIVO'],
            # Ya vencida: la persona sí se crea, la membresía no.
            ['Kelly Atencio', serial(datetime.date(2026, 8, 3)), 'Quincenal',
             serial(datetime.date(2026, 8, 18)), 33000, '', 'Finalizo'],
            # Misma persona que la primera fila, escrita con otra grafía.
            ['ANA  DELGADO', serial(datetime.date(2026, 8, 5)), 'Quincenal',
             serial(datetime.date(2026, 8, 20)), 33000, '', 'Finalizo'],
            # Nota al pie: no es una persona.
            ['Nota: faltan las filas de la semana pasada', '', '', '', '', '', ''],
        ])

    def _importar(self, **extra):
        opciones = {
            'subdominio': self.SUBDOMINIO,
            'sede': str(self.datos['sede'].id),
            'vendedor': self.datos['usuario_admin'].correo,
            'hoy': self.HOY.isoformat(),
            'verbosity': 0,
        }
        opciones.update(extra)
        call_command('importar_clientes', self.archivo, **opciones)

    def _contar(self):
        with tenant_context(self.datos['tenant'].id):
            nombres = {'Ana Delgado', 'ANA  DELGADO', 'Ader Rojas', 'Kelly Atencio'}
            clientes = [c for c in Cliente.objects.all() if c.nombre in nombres]
            membresias = Membresia.objects.filter(cliente__in=clientes).count()
            return len(clientes), membresias

    def test_sin_confirmar_no_escribe_nada(self):
        self._importar()
        self.assertEqual(self._contar(), (0, 0))

    def test_confirmar_crea_clientes_y_solo_las_membresias_vigentes(self):
        self._importar(confirmar=True)
        clientes, membresias = self._contar()
        # Tres personas: "ANA DELGADO" es la misma Ana Delgado de la primera
        # fila, y la nota al pie no es nadie.
        self.assertEqual(clientes, 3)
        # Dos membresías: la quincenal vigente y la semanal. La de Kelly
        # venció el 18 de agosto y no se carga.
        self.assertEqual(membresias, 2)

        with tenant_context(self.datos['tenant'].id):
            ana = Cliente.objects.get(nombre='Ana Delgado')
            # Sin cédula, teléfono ni dirección: el archivo no los trae y son
            # opcionales.
            self.assertIsNone(ana.cedula)
            self.assertIsNone(ana.telefono)
            self.assertIsNone(ana.direccion)
            # Fecha de alta = su primera entrada en el archivo (5 de agosto,
            # la fila vencida), no la de la importación.
            self.assertEqual(ana.fecha_registro, datetime.date(2026, 8, 5))
            # No se le inventa ninguna autorización de la Ley 1581.
            self.assertEqual(ana.autorizaciones.count(), 0)

            membresia = Membresia.objects.get(cliente=ana)
            # Sin venta: el cobro ocurrió fuera del sistema.
            self.assertIsNone(membresia.venta)
            self.assertEqual(membresia.precio_pagado, Decimal('33000.00'))
            self.assertEqual(membresia.fecha_fin, datetime.date(2026, 9, 4))

    def test_una_segunda_pasada_no_duplica(self):
        self._importar(confirmar=True)
        self._importar(confirmar=True)
        self.assertEqual(self._contar(), (3, 2))

    def test_la_fecha_de_fin_del_archivo_manda_sobre_la_duracion_del_plan(self):
        """En el Excel real hay quincenales de 13, 14 y 16 días. Se respeta la
        vigencia que se le prometió a la persona, no la del catálogo."""
        escribir_xlsx(self.archivo, [
            ['Nombre', 'Fecha ENTRADA', 'Tipo de sesión', 'Fecha de finalización', 'Pago', '', 'Estado'],
            ['Hector Ortiz', serial(datetime.date(2026, 8, 24)), 'Quincenal',
             serial(datetime.date(2026, 9, 7)), 33000, '', 'ACTIVO'],
        ])
        self._importar(confirmar=True)
        with tenant_context(self.datos['tenant'].id):
            membresia = Membresia.objects.get(cliente__nombre='Hector Ortiz')
            self.assertEqual(membresia.fecha_fin, datetime.date(2026, 9, 7))
            self.assertEqual((membresia.fecha_fin - membresia.fecha_inicio).days, 14)

    def test_un_tipo_de_sesion_sin_plan_aborta_sin_escribir(self):
        escribir_xlsx(self.archivo, [
            ['Nombre', 'Fecha ENTRADA', 'Tipo de sesión', 'Fecha de finalización', 'Pago', '', 'Estado'],
            ['Juan Marin', serial(datetime.date(2026, 8, 20)), 'Caso especial',
             serial(datetime.date(2026, 9, 4)), 30000, '', 'ACTIVO'],
        ])
        with self.assertRaises(CommandError) as capturado:
            self._importar(confirmar=True)
        self.assertIn('Caso especial', str(capturado.exception))
        with tenant_context(self.datos['tenant'].id):
            self.assertFalse(Cliente.objects.filter(nombre='Juan Marin').exists())

    def test_el_mapeo_de_plan_permite_usar_uno_que_se_llama_distinto(self):
        escribir_xlsx(self.archivo, [
            ['Nombre', 'Fecha ENTRADA', 'Tipo de sesión', 'Fecha de finalización', 'Pago', '', 'Estado'],
            ['Juan Marin', serial(datetime.date(2026, 8, 20)), 'Caso especial',
             serial(datetime.date(2026, 9, 4)), 30000, '', 'ACTIVO'],
        ])
        self._importar(confirmar=True, plan=['Caso especial=Quincenal'])
        with tenant_context(self.datos['tenant'].id):
            membresia = Membresia.objects.get(cliente__nombre='Juan Marin')
            self.assertEqual(membresia.plan_id, self.plan_quincenal.id)
            # El importe es el que se pagó de verdad, no el del catálogo.
            self.assertEqual(membresia.precio_pagado, Decimal('30000.00'))

    def test_el_alias_une_dos_grafias_del_mismo_nombre(self):
        escribir_xlsx(self.archivo, [
            ['Nombre', 'Fecha ENTRADA', 'Tipo de sesión', 'Fecha de finalización', 'Pago', '', 'Estado'],
            ['Rosmery Zambrano', serial(datetime.date(2026, 8, 3)), 'Quincenal',
             serial(datetime.date(2026, 8, 18)), 33000, '', 'Finalizo'],
            ['Rossmary Zambrano', serial(datetime.date(2026, 8, 20)), 'Quincenal',
             serial(datetime.date(2026, 9, 5)), 33000, '', 'ACTIVO'],
        ])
        self._importar(confirmar=True, alias=['Rosmery Zambrano=Rossmary Zambrano'])
        with tenant_context(self.datos['tenant'].id):
            self.assertEqual(Cliente.objects.filter(nombre__endswith='Zambrano').count(), 1)

    def test_la_correccion_de_importe_se_aplica(self):
        escribir_xlsx(self.archivo, [
            ['Nombre', 'Fecha ENTRADA', 'Tipo de sesión', 'Fecha de finalización', 'Pago', '', 'Estado'],
            ['Milena Ortiz', serial(datetime.date(2026, 8, 26)), 'Quincenal',
             serial(datetime.date(2026, 9, 9)), 33003, '', 'ACTIVO'],
        ])
        self._importar(confirmar=True, corregir_importe=['33003=33000'])
        with tenant_context(self.datos['tenant'].id):
            membresia = Membresia.objects.get(cliente__nombre='Milena Ortiz')
            self.assertEqual(membresia.precio_pagado, Decimal('33000.00'))
