"""Corrige el día de ingreso de ventas de membresía cargadas tarde.

    python manage.py corregir_ventas_retroactivas --subdominio gym
    python manage.py corregir_ventas_retroactivas --subdominio gym --confirmar
    python manage.py corregir_ventas_retroactivas --subdominio gym --desde 2026-12-01 --hasta 2026-12-22

Antes de que el sistema fechara la venta con el inicio de la membresía, todo
lo que se cargaba de golpe quedaba con la fecha de carga. Este comando mueve
la venta y su pago de ESE día al día en que empieza la membresía vendida,
conservando la hora.

**Sin ``--confirmar`` no escribe nada**: hace el trabajo dentro de una
transacción, informa y la deshace (mismo criterio que ``importar_clientes``).

## Qué mueve

Ventas no anuladas cuya membresía empiece ANTES del día de la venta. Por
defecto se revisan todas; ``--desde`` / ``--hasta`` acotan por el día en que
se cargaron (zona horaria del gimnasio). De
cada una se mueven la cabecera y los pagos hechos ese mismo día; un abono
posterior se queda donde está porque se cobró de verdad después.

## Qué NO mueve sin que lo pidas

Las **renovaciones** (la membresía encadena con una anterior): su inicio es el
fin de la anterior, no el día del pago, así que "empieza antes" no significa
que se cobrara antes. Se listan aparte. Si alguna sí es una carga tardía,
inclúyela con ``--ids``.

``--ids 12,15`` restringe la corrección a esas ventas (y permite las
renovaciones indicadas expresamente).

Cada venta movida deja una fila en ``auditoria`` con la fecha anterior y la
nueva. El comando se puede repetir: una venta ya corregida no vuelve a
aparecer.
"""
import datetime
from collections import defaultdict
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.auditoria.models import Auditoria
from apps.auditoria.services import registrar_auditoria
from apps.core.tenant import tenant_context
from apps.plataforma.models import Tenant
from apps.ventas.models import Pago, Venta


def _fecha(texto):
    try:
        return datetime.date.fromisoformat(texto)
    except ValueError as exc:
        raise CommandError(f'Fecha inválida "{texto}": usa AAAA-MM-DD.') from exc


class Command(BaseCommand):
    help = 'Mueve ventas de membresía cargadas tarde al día en que empieza la membresía.'

    def add_arguments(self, parser):
        parser.add_argument('--subdominio', required=True, help='Gimnasio a corregir.')
        parser.add_argument('--desde', help='Primer día de carga a revisar (AAAA-MM-DD). Por defecto, sin límite.')
        parser.add_argument('--hasta', help='Último día de carga a revisar (AAAA-MM-DD). Por defecto, sin límite.')
        parser.add_argument('--ids', help='IDs de venta separados por coma: solo esas.')
        parser.add_argument('--confirmar', action='store_true', help='Escribe los cambios. Sin esto, solo simula.')

    def handle(self, *args, **opciones):
        desde = _fecha(opciones['desde']) if opciones['desde'] else None
        hasta = _fecha(opciones['hasta']) if opciones['hasta'] else None
        if desde and hasta and hasta < desde:
            raise CommandError('--hasta no puede ser anterior a --desde.')
        ids = None
        if opciones['ids']:
            try:
                ids = {int(x) for x in opciones['ids'].split(',') if x.strip()}
            except ValueError as exc:
                raise CommandError('--ids debe ser una lista de números separada por comas.') from exc

        tenant = Tenant.objects.filter(subdominio=opciones['subdominio']).first()
        if tenant is None:
            raise CommandError(f'No existe el gimnasio "{opciones["subdominio"]}".')
        zona = ZoneInfo(tenant.zona_horaria)

        confirmar = opciones['confirmar']
        if not confirmar:
            self.stdout.write(self.style.WARNING('MODO SIMULACIÓN: no se escribe nada.\n'))

        limites = {}
        if desde:
            limites['fecha_hora__gte'] = datetime.datetime.combine(desde, datetime.time.min, tzinfo=zona)
        if hasta:
            limites['fecha_hora__lt'] = datetime.datetime.combine(
                hasta + datetime.timedelta(days=1), datetime.time.min, tzinfo=zona,
            )

        with tenant_context(tenant.id):
            ventas = (
                Venta.objects
                .filter(tenant=tenant, **limites)
                .exclude(estado=Venta.EstadoVenta.ANULADA)
                .select_related('cliente')
                .order_by('fecha_hora')
            )
            if ids is not None:
                ventas = ventas.filter(id__in=ids)

            movidas = []
            renovaciones = []
            for venta in ventas:
                membresias = list(venta.membresias.all())
                if not membresias:
                    continue
                inicio_membresia = min(m.fecha_inicio for m in membresias)
                dia_venta = venta.fecha_hora.astimezone(zona).date()
                if inicio_membresia >= dia_venta:
                    continue
                es_renovacion = any(m.membresia_anterior_id for m in membresias)
                if es_renovacion and (ids is None or venta.id not in ids):
                    renovaciones.append((venta, dia_venta, inicio_membresia))
                    continue
                self._mover(venta, dia_venta, inicio_membresia, zona)
                movidas.append((venta, dia_venta, inicio_membresia))

            self._informar(movidas, renovaciones, confirmar)

            if not confirmar:
                transaction.set_rollback(True)

    def _mover(self, venta, dia_venta, inicio_membresia, zona):
        anterior = venta.fecha_hora

        def trasladar(instante):
            hora = instante.astimezone(zona).timetz().replace(tzinfo=None)
            return datetime.datetime.combine(inicio_membresia, hora, tzinfo=zona)

        nueva = trasladar(anterior)
        Venta.objects.filter(pk=venta.pk).update(fecha_hora=nueva)

        dia_inicio = datetime.datetime.combine(dia_venta, datetime.time.min, tzinfo=zona)
        dia_fin = dia_inicio + datetime.timedelta(days=1)
        for pago in Pago.objects.filter(venta=venta, fecha_hora__gte=dia_inicio, fecha_hora__lt=dia_fin):
            Pago.objects.filter(pk=pago.pk).update(fecha_hora=trasladar(pago.fecha_hora))

        registrar_auditoria(
            # La tabla exige un autor; se usa quien registró la venta y el
            # 'motivo' deja claro que el cambio lo hizo este comando.
            tenant_id=venta.tenant_id, usuario_id=venta.usuario_id, sede_id=venta.sede_id,
            entidad='ventas', entidad_id=venta.id,
            accion=Auditoria.AccionAuditoria.ACTUALIZAR,
            valor_anterior={'fecha_hora': anterior.isoformat()},
            valor_nuevo={
                'fecha_hora': nueva.isoformat(),
                'motivo': 'Comando corregir_ventas_retroactivas: venta cargada con fecha posterior al inicio de la membresía',
            },
        )

    def _informar(self, movidas, renovaciones, confirmar):
        def fila(venta, dia_venta, inicio):
            cliente = venta.cliente.nombre if venta.cliente_id else '(sin cliente)'
            return (
                f'  #{venta.consecutivo:<6} id {venta.id:<6} {cliente[:28]:<28} '
                f'{venta.total:>12,.0f}  {dia_venta} -> {inicio}  ({(dia_venta - inicio).days} días)'
            )

        if movidas:
            verbo = 'Movidas' if confirmar else 'Se moverían'
            self.stdout.write(self.style.SUCCESS(f'{verbo} {len(movidas)} ventas:'))
            por_dia = defaultdict(lambda: Decimal(0))
            for venta, dia_venta, inicio in movidas:
                self.stdout.write(fila(venta, dia_venta, inicio))
                por_dia[inicio] += venta.total
            self.stdout.write('\nIngreso por día tras la corrección (solo lo movido):')
            for dia in sorted(por_dia):
                self.stdout.write(f'  {dia}  {por_dia[dia]:>12,.0f}')
            self.stdout.write(f'  TOTAL       {sum(por_dia.values()):>12,.0f}')
        else:
            self.stdout.write('No hay ventas que corregir en ese rango.')

        if renovaciones:
            self.stdout.write(self.style.WARNING(
                f'\n{len(renovaciones)} renovaciones NO se tocaron (su inicio es el fin de la membresía '
                'anterior, no necesariamente el día del pago). Si alguna sí fue carga tardía, '
                'repite con --ids:'
            ))
            for venta, dia_venta, inicio in renovaciones:
                self.stdout.write(fila(venta, dia_venta, inicio))

        if not confirmar and movidas:
            self.stdout.write(self.style.WARNING('\nNada se guardó. Revisa la lista y repite con --confirmar.'))
