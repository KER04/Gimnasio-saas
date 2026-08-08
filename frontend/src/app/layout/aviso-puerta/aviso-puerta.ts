import { Component, OnDestroy, computed, effect, inject, signal, untracked } from '@angular/core';
import { NavigationEnd, Router } from '@angular/router';
import { toSignal } from '@angular/core/rxjs-interop';
import { filter, map, startWith } from 'rxjs';

import { PuertaService } from '../../core/services/puerta.service';
import { UltimoIngreso } from '../../core/services/lector-local.service';

/** Cuánto se queda el aviso en pantalla. */
const DURACION_MS = 6_000;

/**
 * Aviso de que alguien acaba de entrar por la huella, en CUALQUIER pantalla.
 *
 * ## Para qué
 *
 * La puerta funciona sola: el lector reconoce y el servidor decide, sin que
 * nadie mire. Eso está bien hasta que hay alguien atascado en la entrada y en
 * la oficina nadie se entera porque están mirando el inventario. Este aviso
 * es el hilo entre las dos cosas.
 *
 * ## También cuando NO pasan
 *
 * Y en rojo. Un socio con la membresía vencida esperando en la puerta es
 * justo lo que hay que saber; enseñar solo los ingresos correctos convertiría
 * esto en un adorno.
 *
 * ## No sale en Control de acceso
 *
 * Allí ya está el panel grande con lo mismo, y el aviso taparía la pantalla
 * repitiendo lo que se ve encima.
 */
@Component({
  selector: 'app-aviso-puerta',
  imports: [],
  templateUrl: './aviso-puerta.html',
  styles: `
    /* La duración se declara aquí y en DURACION_MS. Si se separan, la barra
       miente: llega al final antes o después de que el aviso se vaya. */
    .barra-tiempo {
      animation: agotarse 6s linear forwards;
    }

    @keyframes agotarse {
      from { width: 100%; }
      to { width: 0%; }
    }

    /* Quien tenga puesto "reducir movimiento" no necesita la animación; se
       le deja la barra llena y el aviso se va igual. */
    @media (prefers-reduced-motion: reduce) {
      .barra-tiempo { animation: none; width: 100%; }
    }
  `,
})
export class AvisoPuerta implements OnDestroy {
  private readonly puerta = inject(PuertaService);
  private readonly router = inject(Router);

  protected readonly visible = signal(false);
  protected readonly ingreso = signal<UltimoIngreso | null>(null);

  /** La usa la plantilla para recrear la barra de tiempo en cada ingreso. */
  protected readonly novedades = this.puerta.novedades;

  private readonly enControlDeAcceso = toSignal(
    this.router.events.pipe(
      filter((evento): evento is NavigationEnd => evento instanceof NavigationEnd),
      map((evento) => evento.urlAfterRedirects.startsWith('/asistencia')),
      startWith(this.router.url.startsWith('/asistencia')),
    ),
    { initialValue: false },
  );

  private cierre: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    this.puerta.iniciar();

    effect(() => {
      // `novedades` es lo que suscribe este efecto: dos personas distintas
      // pueden entrar con el mismo resultado, y comparar el contenido del
      // ingreso no lo detectaría.
      const cuantas = this.puerta.novedades();
      if (cuantas === 0) {
        return;
      }

      // `untracked`: leerlo normal ataría el efecto también a esa señal y el
      // aviso volvería a saltar cada vez que cambiara, no solo cuando entra
      // alguien nuevo.
      const ingreso = untracked(() => this.puerta.ultimoIngreso());
      if (!ingreso) {
        return;
      }

      this.ingreso.set(ingreso);
      // Se muestra aunque estemos en Control de acceso o no; quien decide si
      // se dibuja es la plantilla. Así, al salir de esa pantalla no aparece
      // de golpe un aviso viejo.
      this.mostrar();
    });
  }

  ngOnDestroy(): void {
    this.limpiarCierre();
  }

  private mostrar(): void {
    this.visible.set(true);
    this.limpiarCierre();
    this.cierre = setTimeout(() => this.visible.set(false), DURACION_MS);
  }

  private limpiarCierre(): void {
    if (this.cierre !== null) {
      clearTimeout(this.cierre);
      this.cierre = null;
    }
  }

  protected cerrar(): void {
    this.limpiarCierre();
    this.visible.set(false);
  }

  /** Computada y no un getter: así la plantilla se entera del cambio sin
   * depender de cuándo le toque revisar. */
  protected readonly sePinta = computed(() => this.visible() && !this.enControlDeAcceso());

  /**
   * Una línea, no el mensaje entero.
   *
   * El del servidor está escrito para que lo lea el SOCIO en la pantalla del
   * lector: explica el antipassback y hasta aclara que no es un error. Ahí
   * hace falta; en una esquina de la pantalla de otra persona, no. Aquí solo
   * importa saber que alguien se quedó fuera y por qué, en un vistazo.
   */
  protected resumen(entrada: UltimoIngreso): string {
    if (entrada.paso) {
      return `Entró a las ${this.hora(entrada.momento)}`;
    }
    const mensaje = entrada.mensaje ?? '';
    if (mensaje.includes('antipassback')) {
      return 'Ya había entrado hace poco';
    }
    if (mensaje.includes('membresía')) {
      return 'Sin membresía vigente';
    }
    if (entrada.titulo === 'No reconocido') {
      return 'No se le identificó';
    }
    // Cualquier otro motivo: la primera frase, que es la que dice qué pasa.
    return mensaje.split('.')[0] || 'No pudo entrar';
  }

  protected hora(iso: string): string {
    return new Date(iso).toLocaleTimeString('es-CO', {
      hour: '2-digit',
      minute: '2-digit',
    });
  }
}
