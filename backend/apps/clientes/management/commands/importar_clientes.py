"""Importación de clientes (y sus membresías vigentes) desde el Excel que el
gimnasio llevaba a mano antes de estrenar el sistema.

    python manage.py importar_clientes gimnasio_agosto_1.xlsx --subdominio prueba
    python manage.py importar_clientes gimnasio_agosto_1.xlsx --subdominio prueba --confirmar

**Sin ``--confirmar`` no escribe nada**: hace el trabajo entero dentro de una
transacción, informa de lo que haría y la deshace. Ese es el modo por defecto
a propósito -- una importación a producción se mira antes de hacerla, y aquí
no hay forma de deshacerla con un ``git revert``.

## Qué espera del archivo

Una hoja con estas columnas, con o sin acentos y en cualquier orden:

    Nombre | Fecha ENTRADA | Tipo de sesión | Fecha de finalización | Pago | Estado

Se lee con ``zipfile`` + ``ElementTree`` (un .xlsx es un zip con XML dentro)
en vez de con ``openpyxl``: no merece la pena añadir una dependencia a
producción por una carga puntual.

## Qué crea, y qué NO

- **Clientes**: uno por persona, deduplicando por nombre normalizado (sin
  tildes, sin mayúsculas, sin espacios de más). Su ``fecha_registro`` es la
  de su primera entrada en el archivo, no la de la importación: así el alta
  del cliente refleja cuándo empezó de verdad en el gimnasio.
- **Membresías todavía vigentes** (``fecha_fin >= hoy``), por asignación
  directa: ``venta = NULL``. Las ya vencidas NO se cargan; solo estorbarían.
- **NO crea planes**: los busca por nombre en el catálogo del gimnasio y
  aborta si falta alguno. Un plan creado al vuelo por un script se queda con
  el precio y la duración que adivinó el script, y eso se vende luego a
  clientes reales.
- **NO crea ventas ni pagos**: el dinero de esas quincenas se cobró fuera del
  sistema, antes de estrenarlo. Inventar ventas cuadraría el histórico de
  membresías a cambio de descuadrar la caja y los informes de ingresos, que
  es peor. El importe sí se conserva en ``Membresia.precio_pagado``.
- **NO registra autorizaciones de la Ley 1581**: el archivo no dice quién
  firmó. Quedan en "no se sabe" (``null``), que es distinto de "negó" y no
  impide dar de alta a nadie (RF-15). Poner ``true`` sería falsear un
  consentimiento.

## Idempotencia

Se puede ejecutar dos veces sin duplicar: un cliente cuyo nombre normalizado
ya existe en el gimnasio se salta, y una membresía con el mismo cliente, plan
y fecha de inicio también.

**Pero ojo**: la deduplicación es POR NOMBRE porque el archivo no trae
cédulas. Dos socios que se llamen igual se fusionarían en uno solo, y un
cliente que ya estuviera en el sistema escrito de otra forma se duplicaría.
Por eso el modo de prueba imprime la lista de personas que crearía: es para
leerla.

## Por qué corre por la conexión normal y no por 'ddl'

Inserta datos de UN gimnasio, no toca el esquema. Ir por la conexión de la
aplicación (sometida a RLS) hace que las políticas comprueben el
``tenant_id`` de cada fila: si el tenant estuviera mal resuelto, PostgreSQL
rechazaría la inserción en vez de escribir los clientes de un gimnasio en
otro. Con 'ddl' (superusuario) esa red de seguridad no existe.
"""
import datetime
import re
import unicodedata
import zipfile
from decimal import Decimal
from xml.etree import ElementTree as ET

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.clientes.models import Cliente
from apps.core.tenant import tenant_context
from apps.membresias.models import Membresia, Plan
from apps.organizacion.models import Sede, Usuario, UsuarioSede
from apps.plataforma.models import Tenant

NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'

# Un serial de fecha de Excel cuenta días desde el 30/12/1899 (el desfase de
# dos días respecto al 1/1/1900 es el bug histórico de Lotus 1-2-3 que Excel
# conserva por compatibilidad).
EPOCA_EXCEL = datetime.date(1899, 12, 30)

# Cabeceras aceptadas para cada campo, ya normalizadas.
COLUMNAS = {
    'nombre': ('nombre',),
    'inicio': ('fecha entrada', 'fecha de entrada', 'entrada', 'fecha inicio'),
    'tipo': ('tipo de sesion', 'tipo', 'plan', 'frecuencia'),
    'fin': ('fecha de finalizacion', 'fecha finalizacion', 'finalizacion', 'fecha fin'),
    'pago': ('pago', 'valor', 'precio'),
    'estado': ('estado',),
}


class FilaInvalida(Exception):
    """Una fila que no se puede importar. Se acumulan y se informan todas
    juntas al final, en vez de abortar en la primera."""


def normalizar(texto):
    """Minúsculas, sin tildes y con los espacios colapsados: la forma en que
    se comparan nombres y cabeceras."""
    sin_tildes = ''.join(
        c for c in unicodedata.normalize('NFD', str(texto).lower())
        if unicodedata.category(c) != 'Mn'
    )
    return ' '.join(sin_tildes.split())


def _columna_a_indice(referencia):
    """'C7' -> 2. Las celdas vacías no aparecen en el XML, así que hay que
    colocar cada valor por su letra de columna y no por su orden."""
    letras = re.match(r'[A-Z]+', referencia).group(0)
    indice = 0
    for letra in letras:
        indice = indice * 26 + (ord(letra) - 64)
    return indice - 1


def leer_hoja(ruta):
    """Devuelve la primera hoja del .xlsx como lista de listas de cadenas."""
    try:
        archivo = zipfile.ZipFile(ruta)
    except (OSError, zipfile.BadZipFile) as exc:
        raise CommandError(f'No se pudo abrir "{ruta}" como archivo .xlsx: {exc}') from exc

    with archivo as z:
        compartidas = []
        if 'xl/sharedStrings.xml' in z.namelist():
            raiz = ET.fromstring(z.read('xl/sharedStrings.xml'))
            for si in raiz.findall(f'{NS}si'):
                compartidas.append(''.join(t.text or '' for t in si.iter(f'{NS}t')))

        hojas = [n for n in z.namelist() if n.startswith('xl/worksheets/sheet')]
        if not hojas:
            raise CommandError('El archivo no contiene ninguna hoja.')
        raiz = ET.fromstring(z.read(sorted(hojas)[0]))

        filas = []
        for fila in raiz.iter(f'{NS}row'):
            celdas = {}
            for celda in fila.findall(f'{NS}c'):
                valor_xml = celda.find(f'{NS}v')
                if celda.get('t') == 's':
                    valor = compartidas[int(valor_xml.text)] if valor_xml is not None else ''
                elif celda.get('t') == 'inlineStr':
                    valor = ''.join(t.text or '' for t in celda.iter(f'{NS}t'))
                else:
                    valor = valor_xml.text if valor_xml is not None else ''
                celdas[_columna_a_indice(celda.get('r'))] = (valor or '').strip()
            ancho = max(celdas) + 1 if celdas else 0
            filas.append([celdas.get(i, '') for i in range(ancho)])
    return filas


def mapear_cabecera(filas):
    """Localiza la fila de cabecera y devuelve (índice de la fila, {campo:
    columna}). No se da por hecho que sea la primera ni que el orden de las
    columnas sea el de siempre."""
    for numero, fila in enumerate(filas):
        encontrado = {}
        for indice, celda in enumerate(fila):
            clave = normalizar(celda)
            for campo, alias in COLUMNAS.items():
                if clave in alias and campo not in encontrado:
                    encontrado[campo] = indice
        if 'nombre' in encontrado and 'inicio' in encontrado and 'tipo' in encontrado:
            return numero, encontrado
    raise CommandError(
        'No se encontró la fila de cabecera: hacen falta al menos las columnas '
        '"Nombre", "Fecha ENTRADA" y "Tipo de sesión".'
    )


def leer_fecha(valor, campo, fila):
    if not valor:
        return None
    try:
        return EPOCA_EXCEL + datetime.timedelta(days=int(float(valor)))
    except ValueError:
        pass
    for formato in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y'):
        try:
            return datetime.datetime.strptime(valor, formato).date()
        except ValueError:
            continue
    raise FilaInvalida(f'fila {fila}: no entiendo la fecha "{valor}" de la columna {campo}')


def leer_importe(valor, fila):
    if not valor:
        return None
    try:
        return Decimal(str(valor).replace('.', '').replace(',', '.').replace('$', '').strip())
    except Exception as exc:  # noqa: BLE001 -- Decimal lanza varias
        raise FilaInvalida(f'fila {fila}: no entiendo el importe "{valor}"') from exc


class Command(BaseCommand):
    help = (
        'Importa clientes y sus membresías vigentes desde un .xlsx. Sin '
        '--confirmar no escribe nada: informa de lo que haría y lo deshace.'
    )

    def add_arguments(self, parser):
        parser.add_argument('archivo', help='Ruta del .xlsx a importar.')
        parser.add_argument(
            '--subdominio', required=True,
            help='Subdominio del gimnasio destino (p. ej. "prueba" para prueba.trainessfit.com).',
        )
        parser.add_argument(
            '--sede',
            help='Nombre o id de la sede de origen. Se puede omitir si el gimnasio tiene una sola.',
        )
        parser.add_argument(
            '--vendedor',
            help=(
                'Correo del usuario al que se atribuyen las membresías '
                '(columna vendedor_id, obligatoria). Se puede omitir si el '
                'gimnasio tiene un solo administrador.'
            ),
        )
        parser.add_argument(
            '--alias', action='append', default=[],
            help=(
                'Une dos grafías del mismo nombre: --alias "Rosmery Zambrano=Rossmary '
                'Zambrano". Repetible.'
            ),
        )
        parser.add_argument(
            '--plan', action='append', default=[],
            help=(
                'Asocia un "Tipo de sesión" del Excel a un plan del catálogo cuando no '
                'se llaman igual: --plan "Caso especial=caso especial quincenal". '
                'Repetible.'
            ),
        )
        parser.add_argument(
            '--corregir-importe', action='append', default=[],
            help=(
                'Sustituye un importe por otro en todo el archivo: '
                '--corregir-importe 33001=33000. Repetible.'
            ),
        )
        parser.add_argument(
            '--hoy',
            help='Fecha de referencia (YYYY-MM-DD) para decidir qué membresías siguen vigentes.',
        )
        parser.add_argument(
            '--confirmar', action='store_true',
            help='Escribe de verdad. Sin esta bandera, todo se deshace al terminar.',
        )

    # -- resolución del destino -------------------------------------------

    def _resolver_tenant(self, subdominio):
        tenant = Tenant.objects.filter(subdominio=subdominio).first()
        if tenant is None:
            existentes = ', '.join(
                Tenant.objects.order_by('subdominio').values_list('subdominio', flat=True)[:20]
            )
            raise CommandError(
                f'No existe ningún gimnasio con el subdominio "{subdominio}". '
                f'Los que hay: {existentes or "ninguno"}.'
            )
        return tenant

    def _resolver_sede(self, tenant, indicada):
        sedes = list(Sede.objects.filter(tenant=tenant).order_by('id'))
        if not sedes:
            raise CommandError(f'El gimnasio "{tenant.subdominio}" no tiene ninguna sede.')
        if indicada:
            for sede in sedes:
                if str(sede.id) == str(indicada) or normalizar(sede.nombre) == normalizar(indicada):
                    return sede
            nombres = ', '.join(f'{s.id}: {s.nombre}' for s in sedes)
            raise CommandError(f'No encuentro la sede "{indicada}". Las que hay: {nombres}.')
        if len(sedes) == 1:
            return sedes[0]
        nombres = ', '.join(f'{s.id}: {s.nombre}' for s in sedes)
        raise CommandError(
            f'El gimnasio tiene {len(sedes)} sedes: indica cuál con --sede. Las que hay: {nombres}.'
        )

    def _resolver_vendedor(self, tenant, sede, correo):
        if correo:
            usuario = Usuario.objects.filter(tenant=tenant, correo=correo.strip().lower()).first()
            if usuario is None:
                raise CommandError(f'No existe el usuario "{correo}" en este gimnasio.')
            return usuario
        candidatos = list(
            Usuario.objects.filter(tenant=tenant, activo=True).order_by('id')[:5]
        )
        if len(candidatos) == 1:
            return candidatos[0]
        correos = ', '.join(u.correo for u in candidatos)
        raise CommandError(
            'Indica a qué usuario se atribuyen las membresías con --vendedor. '
            f'Usuarios del gimnasio: {correos}.'
        )

    def _resolver_planes(self, tenant, tipos_usados, mapeo):
        """Busca cada "Tipo de sesión" del archivo entre los planes del
        gimnasio: primero por el mapeo explícito de ``--plan``, y si no, por
        nombre normalizado. No crea ninguno."""
        planes = list(Plan.objects.filter(tenant=tenant))
        por_nombre = {normalizar(p.nombre): p for p in planes}

        resueltos, faltan = {}, []
        for tipo in sorted(tipos_usados):
            clave = normalizar(tipo)
            destino = mapeo.get(clave)
            if destino is not None:
                plan = por_nombre.get(normalizar(destino))
                if plan is None:
                    raise CommandError(
                        f'--plan apunta a "{destino}", que no existe en el catálogo '
                        f'de "{tenant.subdominio}".'
                    )
            else:
                # SOLO por nombre. Hubo un intento de caer en "cualquier plan
                # cuya frecuencia coincida", y es justo lo que no debe hacer:
                # en un catálogo con "Quincenal" y "Caso especial -
                # quincenal", un Excel que dice "Quincenal" se habría llevado
                # el que no era, sin avisar, y a un precio de catálogo
                # distinto. Si el nombre no coincide, se para y se pide
                # --plan: elegir el plan de 47 membresías reales no es algo
                # que deba adivinar un script.
                plan = por_nombre.get(clave)
            if plan is None:
                faltan.append(tipo)
            else:
                resueltos[tipo] = plan

        if faltan:
            catalogo = '\n'.join(
                f'    - {p.nombre} (frecuencia "{p.tipo}", {p.duracion_dias} días, $ {p.precio})'
                for p in sorted(planes, key=lambda p: p.nombre)
            )
            raise CommandError(
                'No encuentro un plan para: ' + ', '.join(f'"{t}"' for t in faltan) + '.\n'
                'Créalos primero en "Gestión de Membresías" (así eliges tú su precio y su '
                'duración), o asócialos a uno que ya exista con '
                '--plan "Tipo del Excel=Nombre del plan".\n'
                f'Planes actuales del gimnasio:\n{catalogo or "    (ninguno)"}'
            )
        return resueltos

    # -- lectura del archivo ----------------------------------------------

    def _leer_registros(self, ruta, alias, correcciones):
        filas = leer_hoja(ruta)
        inicio, columnas = mapear_cabecera(filas)

        registros, problemas, ignoradas = [], [], 0
        for numero, fila in enumerate(filas[inicio + 1:], start=inicio + 2):
            def valor(campo):
                indice = columnas.get(campo)
                return fila[indice] if indice is not None and indice < len(fila) else ''

            nombre = valor('nombre').strip()
            if not nombre:
                continue
            if normalizar(nombre).startswith('nota:'):
                # Las notas al pie del Excel no son personas.
                ignoradas += 1
                continue

            try:
                nombre = alias.get(normalizar(nombre), nombre)
                importe = leer_importe(valor('pago'), numero)
                if importe is not None and importe in correcciones:
                    importe = correcciones[importe]
                registros.append({
                    'fila': numero,
                    'nombre': nombre,
                    'inicio': leer_fecha(valor('inicio'), 'Fecha ENTRADA', numero),
                    'fin': leer_fecha(valor('fin'), 'Fecha de finalización', numero),
                    'tipo': valor('tipo').strip(),
                    'importe': importe,
                    'estado': valor('estado').strip(),
                })
            except FilaInvalida as exc:
                problemas.append(str(exc))

        return registros, problemas, ignoradas

    # -- ejecución ---------------------------------------------------------

    def handle(self, *args, **opciones):
        alias = {}
        for entrada in opciones['alias']:
            if '=' not in entrada:
                raise CommandError(f'--alias mal formado: "{entrada}". Usa "De=A".')
            de, a = entrada.split('=', 1)
            alias[normalizar(de)] = a.strip()

        mapeo_planes = {}
        for entrada in opciones['plan']:
            if '=' not in entrada:
                raise CommandError(
                    f'--plan mal formado: "{entrada}". Usa "Tipo del Excel=Nombre del plan".'
                )
            de, a = entrada.split('=', 1)
            mapeo_planes[normalizar(de)] = a.strip()

        correcciones = {}
        for entrada in opciones['corregir_importe']:
            if '=' not in entrada:
                raise CommandError(f'--corregir-importe mal formado: "{entrada}". Usa "33001=33000".')
            de, a = entrada.split('=', 1)
            correcciones[Decimal(de.strip())] = Decimal(a.strip())

        hoy = (
            datetime.datetime.strptime(opciones['hoy'], '%Y-%m-%d').date()
            if opciones['hoy'] else datetime.date.today()
        )

        registros, problemas, ignoradas = self._leer_registros(
            opciones['archivo'], alias, correcciones,
        )
        if not registros:
            raise CommandError('El archivo no tiene ninguna fila con nombre.')

        tenant = self._resolver_tenant(opciones['subdominio'])

        with tenant_context(tenant.id):
            sede = self._resolver_sede(tenant, opciones['sede'])
            vendedor = self._resolver_vendedor(tenant, sede, opciones['vendedor'])
            planes = self._resolver_planes(
                tenant, {r['tipo'] for r in registros if r['tipo']}, mapeo_planes,
            )

            resumen = self._importar(
                registros=registros, tenant=tenant, sede=sede, vendedor=vendedor,
                planes=planes, hoy=hoy,
            )
            if opciones['verbosity']:
                self._informar(
                    resumen, problemas, ignoradas, tenant, sede, vendedor, hoy,
                    confirmado=opciones['confirmar'],
                )

            if not opciones['confirmar']:
                # Deshace TODO lo escrito: el modo de prueba hace el trabajo
                # de verdad (así los errores salen aquí y no en la ejecución
                # buena) y luego lo tira.
                transaction.set_rollback(True)

    def _importar(self, *, registros, tenant, sede, vendedor, planes, hoy):
        creados, existentes = {}, {}
        membresias, saltadas, sin_plan = [], [], []

        # Una persona puede aparecer varias veces (renovó dentro del mes): se
        # crea UNA sola y se le cuelgan sus membresías.
        primera_entrada = {}
        for registro in registros:
            clave = normalizar(registro['nombre'])
            fecha = registro['inicio']
            if fecha and (clave not in primera_entrada or fecha < primera_entrada[clave]):
                primera_entrada[clave] = fecha

        for registro in registros:
            clave = normalizar(registro['nombre'])
            if clave in creados or clave in existentes:
                continue
            # `iexact` no basta: hay que comparar sin tildes, así que se
            # filtra en Python sobre los clientes del gimnasio (son pocos;
            # esto es una carga puntual, no una ruta caliente).
            existente = next(
                (
                    c for c in Cliente.objects.filter(eliminado_en__isnull=True)
                    if normalizar(c.nombre) == clave
                ),
                None,
            )
            if existente is not None:
                existentes[clave] = existente
                continue
            creados[clave] = Cliente.objects.create(
                tenant=tenant,
                sede_origen=sede,
                nombre=registro['nombre'],
                cedula=None,
                telefono=None,
                direccion=None,
                fecha_registro=primera_entrada.get(clave, hoy),
            )

        for registro in registros:
            if registro['fin'] is None or registro['inicio'] is None:
                saltadas.append((registro, 'le faltan fechas'))
                continue
            if registro['fin'] < hoy:
                saltadas.append((registro, f'vencida el {registro["fin"]}'))
                continue
            plan = planes.get(registro['tipo'])
            if plan is None:
                sin_plan.append(registro)
                continue
            if registro['importe'] is None:
                saltadas.append((registro, 'sin importe pagado'))
                continue

            clave = normalizar(registro['nombre'])
            cliente = creados.get(clave) or existentes.get(clave)

            repetida = Membresia.objects.filter(
                cliente=cliente, plan=plan, fecha_inicio=registro['inicio'],
            ).exists()
            if repetida:
                saltadas.append((registro, 'ya estaba importada'))
                continue

            membresias.append(Membresia.objects.create(
                tenant=tenant,
                cliente=cliente,
                plan=plan,
                sede=sede,
                venta=None,
                vendedor=vendedor,
                fecha_inicio=registro['inicio'],
                # La fecha del archivo manda sobre `plan.duracion_dias`: es
                # la vigencia que se le prometió a esa persona, aunque no
                # cuadre con la duración del plan (en el Excel hay
                # quincenales de 13, 14 y 16 días).
                fecha_fin=registro['fin'],
                precio_pagado=registro['importe'],
                estado=Membresia.EstadoMembresia.ACTIVA,
            ))

        return {
            'creados': creados, 'existentes': existentes,
            'membresias': membresias, 'saltadas': saltadas, 'sin_plan': sin_plan,
        }

    def _informar(self, resumen, problemas, ignoradas, tenant, sede, vendedor, hoy, *, confirmado):
        escribir = self.stdout.write
        exito, aviso = self.style.SUCCESS, self.style.WARNING

        escribir('')
        escribir(f'Gimnasio: {tenant.nombre_comercial} ({tenant.subdominio})')
        escribir(f'Sede:     {sede.nombre}')
        escribir(f'Vendedor: {vendedor.correo}')
        escribir(f'Hoy:      {hoy}')
        escribir('')

        creados = resumen['creados']
        escribir(exito(f'Clientes a crear: {len(creados)}'))
        for clave in sorted(creados):
            escribir(f'    + {creados[clave].nombre}')
        if resumen['existentes']:
            escribir(aviso(f'Ya existían (no se tocan): {len(resumen["existentes"])}'))
            for clave in sorted(resumen['existentes']):
                escribir(f'    = {resumen["existentes"][clave].nombre}')

        escribir('')
        escribir(exito(f'Membresías vigentes a crear: {len(resumen["membresias"])}'))
        for membresia in sorted(resumen['membresias'], key=lambda m: m.fecha_fin):
            escribir(
                f'    + {membresia.cliente.nombre:<22} {membresia.plan.nombre:<16} '
                f'{membresia.fecha_inicio} -> {membresia.fecha_fin}  $ {membresia.precio_pagado}'
            )

        if resumen['saltadas']:
            escribir('')
            escribir(f'Filas no cargadas: {len(resumen["saltadas"])}')
            for registro, motivo in resumen['saltadas']:
                escribir(f'    - fila {registro["fila"]:>3} {registro["nombre"]:<22} {motivo}')

        if resumen['sin_plan']:
            escribir('')
            escribir(aviso(f'Sin plan asignable: {len(resumen["sin_plan"])}'))

        if ignoradas:
            escribir('')
            escribir(f'Filas de notas ignoradas: {ignoradas}')

        if problemas:
            escribir('')
            escribir(aviso(f'Filas con datos que no entiendo: {len(problemas)}'))
            for problema in problemas:
                escribir(f'    ! {problema}')

        escribir('')
        if confirmado:
            escribir(exito('CONFIRMADO: los cambios quedan guardados.'))
        else:
            escribir(aviso(
                'PRUEBA: no se ha escrito nada. Revisa la lista de arriba y, si '
                'está bien, vuelve a ejecutar añadiendo --confirmar.'
            ))
