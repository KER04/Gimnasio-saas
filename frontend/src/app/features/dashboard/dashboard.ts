import { Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { forkJoin, of } from 'rxjs';
import { catchError } from 'rxjs/operators';

import { AsistenciasService } from '../../core/services/asistencias.service';
import { AuthService } from '../../core/services/auth.service';
import { MembresiasService } from '../../core/services/membresias.service';
import { ProductosService } from '../../core/services/productos.service';
import { PuertaService } from '../../core/services/puerta.service';
import { ReportesService } from '../../core/services/reportes.service';
import { Asistencia } from '../../core/models/asistencia.model';
import { MembresiaPorVencer } from '../../core/models/membresia.model';
import { Producto } from '../../core/models/producto.model';
import { ReporteCaja, ReporteCartera } from '../../core/models/reporte.model';
import { precioParaMostrar } from '../../core/utils/precio.util';

function hoyISO(): string {
  const hoy = new Date();
  const mes = String(hoy.getMonth() + 1).padStart(2, '0');
  const dia = String(hoy.getDate()).padStart(2, '0');
  return `${hoy.getFullYear()}-${mes}-${dia}`;
}

/**
 * Panel de inicio: el estado del gimnasio hoy y lo que reclama atención.
 *
 * No añade ningún endpoint: reúne los que ya existen (caja, cartera,
 * vencimientos, inventario y asistencia) y enlaza a la pantalla donde se
 * ACTÚA sobre cada cosa. Un panel que solo informa obliga a buscar dónde se
 * resuelve lo que acaba de enseñarte; este lleva.
 *
 * Cada bloque depende de un permiso distinto, así que cada petición se pide
 * solo si corresponde y, si falla, se degrada sola: un informe caído deja su
 * tarjeta vacía en vez de tumbar la pantalla de entrada de la aplicación.
 */
@Component({
  selector: 'app-dashboard',
  imports: [RouterLink],
  templateUrl: './dashboard.html',
})
export class Dashboard {
  private readonly reportesService = inject(ReportesService);
  private readonly membresiasService = inject(MembresiasService);
  private readonly productosService = inject(ProductosService);
  private readonly asistenciasService = inject(AsistenciasService);
  private readonly authService = inject(AuthService);
  private readonly puerta = inject(PuertaService);

  protected readonly nombreGimnasio = computed(() => this.authService.nombreGimnasio() ?? '');
  protected readonly nombreUsuario = computed(() => this.authService.sesion()?.nombre ?? '');
  private readonly sedeId = computed(() => this.authService.sedeActual()?.id ?? null);

  /** Solo se nombra la sede si el gimnasio tiene más de una: con una sola,
   * decir "en Sede Principal" es ruido. */
  protected readonly nombreSede = computed(() => {
    const sedes = this.authService.sesion()?.sedes ?? [];
    return sedes.length > 1 ? (this.authService.sedeActual()?.nombre ?? null) : null;
  });

  protected readonly puedeVerReportes = computed(() => this.authService.tienePermiso('reportes.ver'));
  protected readonly puedeVerInventario = computed(() => this.authService.tienePermiso('inventario.ver'));

  protected readonly caja = signal<ReporteCaja | null>(null);
  protected readonly cartera = signal<ReporteCartera | null>(null);
  protected readonly porVencer = signal<MembresiaPorVencer[]>([]);
  protected readonly bajoMinimo = signal<Producto[]>([]);
  protected readonly ingresosHoy = signal<Asistencia[]>([]);
  protected readonly cargando = signal(true);

  /** Caja de hoy. Si no hubo movimiento no hay fila y el total es cero. */
  protected readonly cajaHoy = computed(() => this.caja()?.totales.total_recibido ?? '0');

  /** Las ya vencidas y las que vencen hoy: las que exigen llamar HOY. */
  protected readonly vencimientosUrgentes = computed(
    () => this.porVencer().filter((m) => m.dias_restantes <= 0).length,
  );

  /**
   * Cuántas filas se enseñan de cada lista antes de mandar a su pantalla.
   *
   * Un panel es un vistazo, no un listado: con veinte deudores en pantalla
   * deja de verse de un golpe cuál es el estado del gimnasio, que es lo
   * único que aporta frente a entrar en cada módulo.
   */
  private static readonly FILAS = 5;

  protected readonly porVencerVisibles = computed(() =>
    this.porVencer().slice(0, Dashboard.FILAS),
  );
  protected readonly porVencerRestantes = computed(() =>
    Math.max(0, this.porVencer().length - Dashboard.FILAS),
  );

  protected readonly deudores = computed(() => this.cartera()?.deudores ?? []);
  protected readonly deudoresVisibles = computed(() => this.deudores().slice(0, Dashboard.FILAS));
  protected readonly deudoresRestantes = computed(() =>
    Math.max(0, this.deudores().length - Dashboard.FILAS),
  );

  protected readonly bajoMinimoVisibles = computed(() =>
    this.bajoMinimo().slice(0, Dashboard.FILAS),
  );
  protected readonly bajoMinimoRestantes = computed(() =>
    Math.max(0, this.bajoMinimo().length - Dashboard.FILAS),
  );

  protected readonly ingresosVisibles = computed(() => this.ingresosHoy().slice(0, Dashboard.FILAS));
  protected readonly ingresosRestantes = computed(() =>
    Math.max(0, this.ingresosHoy().length - Dashboard.FILAS),
  );

  /** Fecha de hoy, escrita: encabeza el panel y sitúa lo que se está viendo. */
  protected readonly fechaDeHoy = computed(() =>
    new Date().toLocaleDateString('es-CO', { weekday: 'long', day: 'numeric', month: 'long' }),
  );

  constructor() {
    // Sin esto el sondeo no arranca en esta pantalla y el efecto de abajo no
    // se enteraría de nada.
    this.puerta.iniciar();

    const hoy = hoyISO();
    const sede = this.sedeId();

    // `catchError` por petición y no uno global: si un informe falla, su
    // tarjeta queda vacía pero las demás siguen mostrándose.
    forkJoin({
      // Acotado a TU sede, igual que las existencias de más abajo: "cobrado
      // hoy" es la caja que tienes delante, no la suma de todos los locales.
      // Sin esto, un gimnasio con dos sedes veía aquí el total de las dos
      // mientras la tarjeta daba a entender que era la suya.
      caja: this.puedeVerReportes()
        ? this.reportesService
            .caja({ desde: hoy, hasta: hoy, sede: sede ?? undefined })
            .pipe(catchError(() => of(null)))
        : of(null),
      cartera: this.puedeVerReportes()
        ? this.reportesService.cartera().pipe(catchError(() => of(null)))
        : of(null),
      porVencer: this.puedeVerReportes()
        ? this.membresiasService.porVencer().pipe(catchError(() => of<MembresiaPorVencer[]>([])))
        : of<MembresiaPorVencer[]>([]),
      productos:
        this.puedeVerInventario() && sede !== null
          ? this.productosService.listar(sede).pipe(catchError(() => of<Producto[]>([])))
          : of<Producto[]>([]),
      asistencias: this.puedeVerReportes()
        ? this.asistenciasService.listar({ desde: hoy }).pipe(catchError(() => of(null)))
        : of(null),
    }).subscribe(({ caja, cartera, porVencer, productos, asistencias }) => {
      this.caja.set(caja);
      this.cartera.set(cartera);
      this.porVencer.set(porVencer);
      this.bajoMinimo.set(productos.filter((p) => this.estaBajoMinimo(p)));
      this.ingresosHoy.set(asistencias?.results ?? []);
      this.cargando.set(false);
    });

    // El panel se cargaba UNA vez y no volvía a mirar, así que una entrada
    // por huella no aparecía hasta recargar o salir y volver: el lector
    // registra la asistencia contra el servidor sin que esta pantalla se
    // entere de nada.
    //
    // `novedades` es lo único que suscribe el efecto; el resto se lee con
    // `untracked` para no volver a dispararlo por cualquier otro cambio.
    effect(() => {
      const cuantas = this.puerta.novedades();
      if (cuantas === 0) {
        return;
      }
      const entro = untracked(() => this.puerta.ultimoIngreso());
      // Solo si pasó de verdad: un intento fallido no añade ninguna
      // asistencia y volver a pedir la lista haría parpadear la tarjeta.
      if (entro?.paso) {
        this.recargarIngresos();
      }
    });
  }

  /** Vuelve a pedir las asistencias de hoy, y solo eso.
   *
   * No se recarga el panel entero: la caja, la cartera y el inventario no
   * cambian porque alguien cruce la puerta, y pedirlos otra vez sería cuatro
   * consultas de más por cada persona que entra. */
  private recargarIngresos(): void {
    if (!this.puedeVerReportes()) {
      return;
    }
    this.asistenciasService
      .listar({ desde: hoyISO() })
      .pipe(catchError(() => of(null)))
      .subscribe((respuesta) => {
        if (respuesta) {
          this.ingresosHoy.set(respuesta.results);
        }
      });
  }

  /** Mismo criterio que la pantalla de inventario: solo avisa si hay un
   * mínimo configurado, porque con mínimo cero todo estaría "bajo mínimo". */
  private estaBajoMinimo(producto: Producto): boolean {
    const minimo = producto.stock_minimo === null ? 0 : Number(producto.stock_minimo);
    const stock = producto.stock === null ? 0 : Number(producto.stock);
    return minimo > 0 && stock <= minimo;
  }

  protected dinero(valor: string): string {
    return precioParaMostrar(valor);
  }

  protected cantidad(valor: string | null): string {
    const numero = Number(valor ?? '0');
    return Number.isInteger(numero) ? String(numero) : String(valor);
  }

  protected textoVencimiento(dias: number): string {
    if (dias < 0) {
      const vencidos = Math.abs(dias);
      return vencidos === 1 ? 'venció ayer' : `venció hace ${vencidos} días`;
    }
    if (dias === 0) {
      return 'vence hoy';
    }
    return dias === 1 ? 'vence mañana' : `vence en ${dias} días`;
  }

  protected claseVencimiento(dias: number): string {
    return dias <= 0 ? 'badge-danger' : 'badge-warning';
  }

  /**
   * Iniciales para el círculo que acompaña a cada nombre.
   *
   * Una foto no hay, pero dos letras bastan para que la lista se recorra con
   * la vista en vez de leyéndola entera: es lo que convierte un listado en
   * algo que se mira de un vistazo.
   */
  protected iniciales(nombre: string | null | undefined): string {
    const partes = (nombre ?? '').trim().split(/\s+/).filter(Boolean);
    if (partes.length === 0) {
      return '—';
    }
    const primera = partes[0][0];
    const segunda = partes.length > 1 ? partes[partes.length - 1][0] : '';
    return (primera + segunda).toUpperCase();
  }

  protected hora(iso: string): string {
    const f = new Date(iso);
    return Number.isNaN(f.getTime())
      ? iso
      : f.toLocaleTimeString('es-CO', { hour: '2-digit', minute: '2-digit', hour12: false });
  }

  /** Saludo según la hora: un panel que se abre decenas de veces al día
   * agradece no ser idéntico siempre. */
  protected readonly saludo = computed(() => {
    const hora = new Date().getHours();
    if (hora < 12) {
      return 'Buenos días';
    }
    return hora < 19 ? 'Buenas tardes' : 'Buenas noches';
  });
}
