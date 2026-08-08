import { Component, OnDestroy, computed, inject, input, output, signal } from '@angular/core';

import { DEDOS, DedoHuella } from '../../core/services/biometria.service';
import { ErrorLectorLocal, LectorLocalService } from '../../core/services/lector-local.service';
import { PuertaService } from '../../core/services/puerta.service';

/** Una huella recién tomada, todavía sin guardar en ningún sitio. */
export interface HuellaCapturada {
  dedo: DedoHuella;
  /** Plantilla del SDK en base64. */
  plantilla: string;
  calidad: number;
}

/**
 * Elegir dedo y tomar la huella. No la guarda: la entrega.
 *
 * ## Por qué está aparte
 *
 * Lo usan dos pantallas con necesidades distintas: la ficha del cliente, que
 * enrola contra un cliente que ya existe, y el alta, donde el cliente todavía
 * NO existe y la plantilla tiene que esperar en memoria hasta que se guarde.
 * Lo único común es la captura, y es justo lo que tiene enjundia —las tres
 * muestras, el progreso, los mensajes del lector—, así que tener dos copias
 * habría garantizado que se separaran.
 *
 * Quien lo usa decide qué hacer con el resultado. Este componente no sabe
 * nada de clientes ni de autorizaciones.
 */
@Component({
  selector: 'app-captura-huella',
  imports: [],
  templateUrl: './captura-huella.html',
})
export class CapturaHuella implements OnDestroy {
  private readonly lectorLocal = inject(LectorLocalService);
  private readonly puerta = inject(PuertaService);

  /** Dedos ya tomados, para marcarlos. Vacío en el alta. */
  readonly dedosTomados = input<ReadonlySet<DedoHuella>>(new Set<DedoHuella>());

  /** Lo que hay que hacer con la huella, dicho por quien usa el componente. */
  readonly textoBoton = input('Tomar huella');

  readonly capturada = output<HuellaCapturada>();

  protected readonly dedos = DEDOS;
  protected readonly dedoElegido = signal<DedoHuella>('indice_derecho');

  protected readonly capturando = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly muestrasTomadas = signal(0);
  protected readonly muestrasNecesarias = signal(3);

  private seguimiento: ReturnType<typeof setInterval> | null = null;

  /** El estado del lector sale del sondeo que ya existe para la puerta: no
   * hace falta un segundo reloj preguntando lo mismo. */
  protected readonly estadoLector = this.puerta.estado;
  protected readonly comprobado = this.puerta.comprobado;

  protected readonly hayLector = computed(
    () => this.puerta.estado()?.lector_conectado === true,
  );

  constructor() {
    this.puerta.iniciar();
  }

  ngOnDestroy(): void {
    this.dejarDeSeguirElProgreso();
  }

  protected elegirDedo(dedo: DedoHuella): void {
    this.dedoElegido.set(dedo);
  }

  /**
   * Clases de un botón de dedo.
   *
   * El borde es de 2 px SIEMPRE, también sin seleccionar: si solo lo tuviera
   * el elegido, cada clic movería un píxel toda la rejilla.
   */
  protected claseDedo(seleccionado: boolean): string {
    const base =
      'rounded-lg px-3 py-2.5 text-sm text-left transition-colors ' +
      'flex items-center justify-between gap-2 border-2';
    return seleccionado
      ? `${base} border-primary bg-primary-container/10 font-medium text-on-surface`
      : `${base} border-outline-variant text-on-surface hover:bg-surface-container-low`;
  }

  protected capturar(): void {
    if (!this.hayLector() || this.capturando()) {
      return;
    }
    this.error.set(null);
    this.capturando.set(true);
    this.muestrasTomadas.set(0);
    this.seguirElProgreso();

    this.lectorLocal.capturar().subscribe({
      next: (captura) => {
        this.dejarDeSeguirElProgreso();
        this.capturando.set(false);
        this.capturada.emit({
          dedo: this.dedoElegido(),
          plantilla: captura.plantilla,
          calidad: captura.calidad,
        });
      },
      error: (fallo: unknown) => {
        this.dejarDeSeguirElProgreso();
        this.capturando.set(false);
        this.error.set(
          fallo instanceof ErrorLectorLocal
            ? fallo.message
            : 'No se pudo leer la huella. Vuelve a intentarlo.',
        );
      },
    });
  }

  /**
   * Pregunta al agente cuántas muestras lleva, mientras `capturar()` espera.
   *
   * Sin esto la pantalla diría "pon el dedo" una vez y se quedaría muda
   * durante las otras dos, así que la gente deja el dedo apoyado esperando a
   * que pase algo — y apoyado no se toman tres muestras, se toma una.
   */
  private seguirElProgreso(): void {
    this.dejarDeSeguirElProgreso();
    this.seguimiento = setInterval(() => {
      this.lectorLocal.progreso().subscribe((progreso) => {
        if (progreso) {
          this.muestrasTomadas.set(progreso.paso);
          this.muestrasNecesarias.set(progreso.de);
        }
      });
    }, 400);
  }

  private dejarDeSeguirElProgreso(): void {
    if (this.seguimiento !== null) {
      clearInterval(this.seguimiento);
      this.seguimiento = null;
    }
  }

  /** La usa quien nos contiene para reintentar tras un fallo suyo. */
  mostrarError(mensaje: string): void {
    this.error.set(mensaje);
  }
}
