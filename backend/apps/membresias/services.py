"""Capa de servicio de membresías (Parte A del encargo de membresías).

Igual que ``apps.ventas.services`` para el POS: la lógica de negocio vive
aquí, las vistas (``apps/membresias/views.py``) solo traducen HTTP <->
Python y delegan por completo en estas funciones.

``calcular_fechas_renovacion`` es la pieza más sensible del módulo (RF-16):
centraliza el cálculo de encadenado de una renovación para que exista en
UN SOLO lugar. Antes de este módulo, esa cuenta vivía duplicada en
``apps.ventas.services._registrar_membresia_si_aplica`` (renovar vendiendo
de nuevo el mismo plan) y hubiera vuelto a aparecer en
``renovar_membresia`` de aquí (endpoint dedicado
``POST /api/membresias/{id}/renovar/``) si no se hubiera extraído: dos
copias de la misma regla que, si un día divergen, hacen que un cliente
pierda días ya pagados sin que nadie lo note. Ahora ``apps.ventas.services``
importa esta función en vez de recalcularla.

``MembresiaError`` es la excepción de negocio de este módulo (equivalente a
``VentaError`` en ventas): la vista la atrapa y la traduce a 400 con
``str(exc)`` como mensaje, en español.
"""
import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.auditoria.models import Auditoria
from apps.auditoria.services import registrar_auditoria
from apps.ventas.models import Pago, Venta

from .models import Membresia, Plan


class MembresiaError(Exception):
    """Violación de una regla de negocio del módulo de membresías. Se lanza
    deliberadamente (nunca es un bug); la vista la convierte en un 400 con
    ``str(exc)`` como mensaje."""


def _mensaje_limpio_postgres(exc):
    """Postgres antepone contexto ('CONTEXT: ...') al mensaje real de un
    RAISE EXCEPTION o de un CHECK violado. Nos quedamos con la primera
    línea. (Copia deliberadamente pequeña de la misma utilidad en
    ``apps.ventas.services``: es manipulación de cadenas, no una regla de
    negocio que pueda divergir con consecuencias.)
    """
    texto = str(exc).strip()
    return texto.split('\n')[0].strip()


# ---------------------------------------------------------------------------
# RF-16: cálculo de encadenado de una renovación (punto único, ver docstring
# de módulo).
# ---------------------------------------------------------------------------

def calcular_fechas_renovacion(*, membresia_anterior, plan, fecha_referencia):
    """Calcula ``(fecha_inicio, fecha_fin)`` de una membresía que renueva a
    ``membresia_anterior`` (puede ser ``None``: primera membresía del
    cliente para ese plan, sin nada que encadenar).

    Si ``membresia_anterior`` sigue vigente en ``fecha_referencia`` (su
    ``fecha_fin`` todavía no pasó), la nueva membresía NO arranca en
    ``fecha_referencia``: arranca justo donde terminaba la anterior, para no
    perder días ya pagados. Si ya venció (o no había anterior), arranca en
    ``fecha_referencia``.
    """
    if membresia_anterior is not None and membresia_anterior.fecha_fin >= fecha_referencia:
        nueva_fecha_inicio = membresia_anterior.fecha_fin
    else:
        nueva_fecha_inicio = fecha_referencia

    nueva_fecha_fin = nueva_fecha_inicio + datetime.timedelta(days=plan.duracion_dias)
    return nueva_fecha_inicio, nueva_fecha_fin


# ---------------------------------------------------------------------------
# A2. Asignación directa (sin venta): cortesías, traspasos, correcciones.
# ---------------------------------------------------------------------------

def asignar_membresia(
    *, tenant, sede, cliente, plan, vendedor, precio_pagado,
    fecha_inicio=None, entrenador_id=None, using='default',
):
    """Crea una membresía SIN pasar por una venta (``venta`` queda ``NULL``).

    El camino normal para adquirir una membresía es venderla (eso ya crea la
    membresía vía ``apps.ventas.services.registrar_venta``); esta función
    cubre lo que no pasa por caja: cortesías, traspasos entre sedes,
    correcciones administrativas. Por eso queda registrada en auditoría --
    dar acceso sin que medie un cobro es justo lo que alguien puede tener
    que justificar después.

    :raises MembresiaError: plan ``por_sesion`` (decisión 4: no generan
        membresía) o ``precio_pagado`` negativo.
    """
    if plan.tipo == Plan.TipoPlan.POR_SESION:
        raise MembresiaError(
            'Los planes "por sesión" no tienen vigencia y no generan membresía.'
        )
    if precio_pagado is None or precio_pagado < 0:
        raise MembresiaError('El precio pagado no puede ser negativo.')

    fecha_inicio = fecha_inicio or timezone.localdate()
    fecha_fin = fecha_inicio + datetime.timedelta(days=plan.duracion_dias)

    try:
        with transaction.atomic(using=using):
            membresia = Membresia.objects.using(using).create(
                tenant=tenant,
                cliente=cliente,
                plan=plan,
                sede=sede,
                venta=None,
                entrenador_id=entrenador_id,
                vendedor=vendedor,
                fecha_inicio=fecha_inicio,
                fecha_fin=fecha_fin,
                precio_pagado=precio_pagado,
            )

            registrar_auditoria(
                tenant_id=tenant.id,
                usuario_id=vendedor.id,
                sede_id=sede.id,
                entidad='membresias',
                entidad_id=membresia.id,
                accion=Auditoria.AccionAuditoria.CREAR,
                valor_anterior=None,
                valor_nuevo={
                    'asignacion_directa': True,
                    'cliente_id': cliente.id,
                    'plan_id': plan.id,
                    'fecha_inicio': str(fecha_inicio),
                    'fecha_fin': str(fecha_fin),
                    'precio_pagado': str(precio_pagado),
                },
                using=using,
            )
    except DatabaseError as exc:
        raise MembresiaError(_mensaje_limpio_postgres(exc)) from exc

    return membresia


# ---------------------------------------------------------------------------
# A3. Renovación por endpoint dedicado.
# ---------------------------------------------------------------------------

def renovar_membresia(*, membresia_anterior, usuario, precio_pagado, plan=None, using='default'):
    """Crea una membresía NUEVA encadenada a ``membresia_anterior``
    (``membresia_anterior_id``); nunca modifica la anterior.

    ``plan`` es opcional (por defecto, el mismo de ``membresia_anterior``).
    La fecha de inicio se calcula con ``calcular_fechas_renovacion`` (RF-16):
    si ``membresia_anterior`` sigue vigente hoy, la nueva arranca desde su
    ``fecha_fin``; si ya venció, arranca hoy.

    :raises MembresiaError: membresía ya cancelada, plan destino
        ``por_sesion``, o ``precio_pagado`` negativo.
    """
    if membresia_anterior.estado == Membresia.EstadoMembresia.CANCELADA:
        raise MembresiaError('No se puede renovar una membresía cancelada.')
    if precio_pagado is None or precio_pagado < 0:
        raise MembresiaError('El precio pagado no puede ser negativo.')

    plan = plan or membresia_anterior.plan
    if plan.tipo == Plan.TipoPlan.POR_SESION:
        raise MembresiaError(
            'Los planes "por sesión" no tienen vigencia y no generan membresía.'
        )

    fecha_referencia = timezone.localdate()
    nueva_fecha_inicio, nueva_fecha_fin = calcular_fechas_renovacion(
        membresia_anterior=membresia_anterior, plan=plan, fecha_referencia=fecha_referencia,
    )

    try:
        with transaction.atomic(using=using):
            membresia = Membresia.objects.using(using).create(
                tenant=membresia_anterior.tenant,
                cliente=membresia_anterior.cliente,
                plan=plan,
                sede=membresia_anterior.sede,
                venta=None,
                entrenador_id=membresia_anterior.entrenador_id,
                vendedor=usuario,
                fecha_inicio=nueva_fecha_inicio,
                fecha_fin=nueva_fecha_fin,
                precio_pagado=precio_pagado,
                membresia_anterior=membresia_anterior,
            )
    except DatabaseError as exc:
        raise MembresiaError(_mensaje_limpio_postgres(exc)) from exc

    return membresia


# ---------------------------------------------------------------------------
# A4. Cancelación.
# ---------------------------------------------------------------------------

def cancelar_membresia(*, membresia, usuario, motivo, using='default'):
    """Cancela una membresía (revoca el acceso). ``motivo`` es obligatorio
    (hay además un CHECK en la base, ``ck_membresias_cancel``, que lo exige a
    nivel de fila). No se puede cancelar una membresía ya cancelada.

    Queda registrada en auditoría: revocar el acceso de un cliente es una
    operación sensible que alguien puede tener que justificar.

    :raises MembresiaError: motivo vacío o membresía ya cancelada.
    """
    if not motivo or not motivo.strip():
        raise MembresiaError('Cancelar una membresía exige indicar un motivo.')
    if membresia.estado == Membresia.EstadoMembresia.CANCELADA:
        raise MembresiaError('Esta membresía ya está cancelada; no se puede cancelar dos veces.')

    estado_anterior = membresia.estado

    try:
        with transaction.atomic(using=using):
            membresia.estado = Membresia.EstadoMembresia.CANCELADA
            membresia.motivo_cancelacion = motivo
            membresia.save(using=using, update_fields=['estado', 'motivo_cancelacion'])

            registrar_auditoria(
                tenant_id=membresia.tenant_id,
                usuario_id=usuario.id,
                sede_id=membresia.sede_id,
                entidad='membresias',
                entidad_id=membresia.id,
                accion=Auditoria.AccionAuditoria.ANULAR,
                valor_anterior={'estado': str(estado_anterior)},
                valor_nuevo={
                    'estado': str(Membresia.EstadoMembresia.CANCELADA),
                    'motivo_cancelacion': motivo,
                },
                using=using,
            )
    except DatabaseError as exc:
        raise MembresiaError(_mensaje_limpio_postgres(exc)) from exc

    return membresia


# ---------------------------------------------------------------------------
# A5. Edición de una membresía: fecha de inicio y plan.
# ---------------------------------------------------------------------------

#: Margen para corregir la fecha en cualquiera de los dos sentidos. Más allá,
#: lo normal es un año mal escrito.
DIAS_MAXIMOS_CORRECCION = 365


def editar_membresia(
    *, membresia, fecha_inicio, usuario, plan=None, monto_pagado=None,
    forma_pago=None, using='default',
):
    """Corrige una membresía mal registrada: su fecha de inicio, su plan o
    ambos, y deja la venta, el pago y la deuda como si se hubiera cargado bien.

    **Fechas.** Sin cambio de plan conserva su duración; con plan nuevo, la de
    ese plan. Una renovación encadenada (empieza donde esta terminaba) se
    desplaza con ella, sin tocar su ingreso: se cobró cuando se cobró.

    **Ingreso.** Cuenta el día en que INICIA la membresía, no el día en que se
    cargó. Si el inicio es posterior a la carga, se queda en el día de la
    carga: ese dinero ya había entrado.

    **Dinero (solo al cambiar de plan).** La línea de la venta pasa al plan y
    precio nuevos y se recalculan total y estado. ``monto_pagado`` es lo que
    el cliente ha pagado en total; sin indicarlo, quien había pagado todo
    sigue al día y quien debía conserva lo abonado (hasta el total nuevo).
    Los abonos posteriores no se modifican: el ajuste recae en el pago inicial.

    :returns: fecha en la que queda el ingreso, o ``None`` si no hay venta.
    :raises MembresiaError: membresía cancelada, fecha fuera de margen, plan
        no válido o montos imposibles.
    """
    if membresia.estado == Membresia.EstadoMembresia.CANCELADA:
        raise MembresiaError('No se puede editar una membresía cancelada.')

    zona = ZoneInfo(membresia.tenant.zona_horaria)
    hoy = timezone.now().astimezone(zona).date()
    cambia_fecha = fecha_inicio != membresia.fecha_inicio
    if cambia_fecha and abs((hoy - fecha_inicio).days) > DIAS_MAXIMOS_CORRECCION:
        raise MembresiaError(
            'La fecha de inicio no puede estar a más de un año de hoy. Revisa el año.'
        )

    cambia_plan = plan is not None and plan.id != membresia.plan_id
    if cambia_plan:
        if plan.tipo == Plan.TipoPlan.POR_SESION or not plan.duracion_dias:
            raise MembresiaError('Ese plan no tiene vigencia; no se puede usar en una membresía.')
        if not plan.activo:
            raise MembresiaError('Ese plan está dado de baja.')
        if plan.sede_id and plan.sede_id != membresia.sede_id:
            raise MembresiaError('Ese plan no está disponible en la sede de la membresía.')
    elif monto_pagado is not None:
        raise MembresiaError('El monto pagado solo se ajusta al cambiar de plan.')

    anterior = {
        'plan_id': membresia.plan_id, 'precio_pagado': str(membresia.precio_pagado),
        'fecha_inicio': str(membresia.fecha_inicio), 'fecha_fin': str(membresia.fecha_fin),
    }
    fin_anterior = membresia.fecha_fin
    plan_anterior_id = membresia.plan_id
    duracion = (
        datetime.timedelta(days=plan.duracion_dias) if cambia_plan
        else membresia.fecha_fin - membresia.fecha_inicio
    )

    try:
        with transaction.atomic(using=using):
            membresia.fecha_inicio = fecha_inicio
            membresia.fecha_fin = fecha_inicio + duracion
            if cambia_plan:
                membresia.plan = plan
                membresia.precio_pagado = plan.precio
            membresia.save(
                using=using,
                update_fields=['plan', 'precio_pagado', 'fecha_inicio', 'fecha_fin'],
            )
            nuevo = {
                'plan_id': membresia.plan_id, 'precio_pagado': str(membresia.precio_pagado),
                'fecha_inicio': str(membresia.fecha_inicio), 'fecha_fin': str(membresia.fecha_fin),
            }
            _desplazar_encadenadas(membresia, fin_anterior, using)

            dia_ingreso = None
            if membresia.venta_id:
                venta = Venta.objects.using(using).select_for_update().get(pk=membresia.venta_id)
                if venta.estado != Venta.EstadoVenta.ANULADA:
                    if cambia_plan:
                        antes, despues = _cambiar_plan_en_venta(
                            venta, plan_anterior_id, plan, usuario, monto_pagado, forma_pago, using,
                        )
                        anterior.update(antes)
                        nuevo.update(despues)
                        venta.refresh_from_db(using=using)
                dia_ingreso, cambio = _mover_ingreso(venta, zona, using)
                if cambio:
                    anterior['fecha_venta'], nuevo['fecha_venta'] = cambio

            registrar_auditoria(
                tenant_id=membresia.tenant_id,
                usuario_id=usuario.id,
                sede_id=membresia.sede_id,
                entidad='membresias',
                entidad_id=membresia.id,
                accion=Auditoria.AccionAuditoria.ACTUALIZAR,
                valor_anterior=anterior,
                valor_nuevo=nuevo,
                using=using,
            )
    except DatabaseError as exc:
        raise MembresiaError(_mensaje_limpio_postgres(exc)) from exc

    return dia_ingreso


def _desplazar_encadenadas(membresia, fin_anterior, using):
    """Las renovaciones que empezaban justo donde terminaba ``membresia``
    siguen empezando donde termina ahora: ni se pierden días pagados ni se
    solapan."""
    if membresia.fecha_fin == fin_anterior:
        return
    for siguiente in (
        Membresia.objects.using(using)
        .filter(membresia_anterior_id=membresia.id, fecha_inicio=fin_anterior)
        .exclude(estado=Membresia.EstadoMembresia.CANCELADA)
    ):
        fin_siguiente = siguiente.fecha_fin
        duracion = siguiente.fecha_fin - siguiente.fecha_inicio
        siguiente.fecha_inicio = membresia.fecha_fin
        siguiente.fecha_fin = siguiente.fecha_inicio + duracion
        siguiente.save(using=using, update_fields=['fecha_inicio', 'fecha_fin'])
        _desplazar_encadenadas(siguiente, fin_siguiente, using)


def resumen_venta_de_membresia(membresia, using='default'):
    """Cifras de la venta que la pantalla de edición necesita para proponer
    el monto pagado. ``None`` si la membresía no tiene venta vigente."""
    venta = membresia.venta
    if venta is None or venta.estado == Venta.EstadoVenta.ANULADA:
        return None
    pagos = list(Pago.objects.using(using).filter(venta_id=venta.id, anulado=False))
    linea = venta.detalles.using(using).filter(plan_id=membresia.plan_id).first()
    return {
        'total': venta.total,
        'pagado': sum((p.monto for p in pagos), Decimal('0')),
        'abonado': sum((p.monto for p in pagos if not p.es_pago_inicial), Decimal('0')),
        'precio_linea': linea.precio_unitario if linea else Decimal('0'),
        'descuento': venta.descuento,
    }


def _cambiar_plan_en_venta(venta, plan_anterior_id, plan, usuario, monto_pagado, forma_pago, using):
    """Reescribe la línea del plan y ajusta total, pago inicial y estado.
    Devuelve ``(antes, despues)`` para la auditoría."""
    # Import local: ``apps.ventas.services`` ya importa este módulo.
    from apps.ventas.services import _derivar_categoria_ingreso_plan

    linea = venta.detalles.using(using).filter(plan_id=plan_anterior_id).first()
    if linea is None:
        raise MembresiaError('No se encontró el plan dentro de la venta; anúlala y regístrala de nuevo.')

    pagos = list(Pago.objects.using(using).filter(venta_id=venta.id, anulado=False))
    pagado = sum((p.monto for p in pagos), Decimal('0'))
    abonado = sum((p.monto for p in pagos if not p.es_pago_inicial), Decimal('0'))
    iniciales = [p for p in pagos if p.es_pago_inicial]

    subtotal = venta.subtotal + (plan.precio - linea.precio_unitario) * linea.cantidad
    if venta.descuento > subtotal:
        raise MembresiaError('El descuento de la venta supera el precio del plan nuevo; anula la venta.')
    total = subtotal - venta.descuento

    if monto_pagado is None:
        monto_pagado = total if pagado >= venta.total else min(pagado, total)
    if monto_pagado > total:
        raise MembresiaError(f'Lo pagado (${monto_pagado:,.0f}) no puede superar el total (${total:,.0f}).')
    if monto_pagado < abonado:
        raise MembresiaError(
            f'Esta venta ya tiene abonos por ${abonado:,.0f}: lo pagado no puede ser menor.'
        )

    venta.detalles.using(using).filter(pk=linea.pk).update(
        plan=plan,
        descripcion=plan.nombre,
        precio_unitario=plan.precio,
        categoria_ingreso=_derivar_categoria_ingreso_plan(plan, venta.tenant, using=using),
    )

    inicial = monto_pagado - abonado
    ids = [p.pk for p in iniciales]
    if inicial == 0:
        # `ck_pagos_monto` no admite cero: se anula, no se borra.
        Pago.objects.using(using).filter(pk__in=ids).update(anulado=True)
    elif iniciales:
        Pago.objects.using(using).filter(pk=ids[0]).update(monto=inicial)
        Pago.objects.using(using).filter(pk__in=ids[1:]).update(anulado=True)
    else:
        Pago.objects.using(using).create(
            tenant=venta.tenant, venta=venta, usuario=usuario, monto=inicial,
            forma_pago=forma_pago or Pago.FormaPago.EFECTIVO, es_pago_inicial=True,
            fecha_hora=venta.fecha_hora,
        )
    if forma_pago:
        Pago.objects.using(using).filter(venta_id=venta.id, es_pago_inicial=True, anulado=False).update(
            forma_pago=forma_pago,
        )

    if monto_pagado >= total:
        estado = Venta.EstadoVenta.PAGADA
    elif monto_pagado > 0:
        estado = Venta.EstadoVenta.PARCIAL
    else:
        estado = Venta.EstadoVenta.PENDIENTE

    antes = {'total_venta': str(venta.total), 'pagado': str(pagado)}
    Venta.objects.using(using).filter(pk=venta.pk).update(subtotal=subtotal, total=total, estado=estado)
    return antes, {'total_venta': str(total), 'pagado': str(monto_pagado)}


def _mover_ingreso(venta, zona, using):
    """Pone la venta y su pago inicial en el día que corresponde según las
    membresías vigentes de esa venta. Devuelve ``(dia, cambio)``, donde
    ``cambio`` es ``(antes, despues)`` en ISO o ``None`` si no se movió."""
    dia_actual = venta.fecha_hora.astimezone(zona).date()
    inicios = list(
        Membresia.objects.using(using)
        .filter(venta_id=venta.id)
        .exclude(estado=Membresia.EstadoMembresia.CANCELADA)
        .values_list('fecha_inicio', flat=True)
    )
    if venta.estado == Venta.EstadoVenta.ANULADA or not inicios:
        return dia_actual, None

    dia = min(min(inicios), venta.creado_en.astimezone(zona).date())
    if dia == dia_actual:
        return dia, None

    def trasladar(instante):
        hora = instante.astimezone(zona).time()
        return datetime.datetime.combine(dia, hora, tzinfo=zona)

    nueva = trasladar(venta.fecha_hora)
    Venta.objects.using(using).filter(pk=venta.pk).update(fecha_hora=nueva)
    for pago in Pago.objects.using(using).filter(venta_id=venta.id, es_pago_inicial=True):
        Pago.objects.using(using).filter(pk=pago.pk).update(fecha_hora=trasladar(pago.fecha_hora))
    return dia, (venta.fecha_hora.isoformat(), nueva.isoformat())
