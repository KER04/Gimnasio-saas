import { Component, OnDestroy, inject, output, signal } from '@angular/core';

import {
  EstadoLectorLocal,
  LectorLocalService,
  UltimoIngreso,
} from '../../../core/services/lector-local.service';

/**
 * Quién acaba de entrar por la huella, en la pantalla del mostrador.
 *
 * ## Por qué está en el navegador y no en una ventana del agente
 *
 * El reconocimiento y la decisión ya ocurren sin que nadie mire: el agente
 * identifica y el servidor decide. Lo único que falta es que se VEA, y la
 * pantalla de control de acceso ya está abierta en el mostrador todo el día.
 * Meter una interfaz de escritorio entera en el agente para repetir eso
 * habría sido otro programa que mantener, actualizar y explicar.
 *
 * ## Solo aparece donde hay lector
 *
 * Se pregunta a `127.0.0.1`, así que en el portátil del dueño o en un móvil
 * no hay nada que enseñar y el panel no se dibuja. No es un error: es que
 * ese equipo no es una puerta.
 */
@Component({
  selector: 'app-puerta-huella',
  imports: [],
  templateUrl: './puerta.html',
})
export class PuertaHuella implements OnDestroy {
  private readonly lectorLocal = inject(LectorLocalService);

  /** Alguien entró: la pantalla de al lado refresca su historial. */
  readonly ingresoRegistrado = output<void>();

  protected readonly estado = signal<EstadoLectorLocal | null>(null);
  protected readonly ultimo = signal<UltimoIngreso | null>(null);

  /** Hasta que se sepa si hay agente no se dibuja nada: enseñar "no hay
   * lector" durante un segundo en cada carga sería ruido. */
  protected readonly comprobado = signal(false);

  /** Momento del último ingreso ya mostrado, para no avisar dos veces del
   * mismo: el agente devuelve siempre el último, no una cola de novedades. */
  private ultimoVisto: string | null = null;

  private readonly sondeo: ReturnType<typeof setInterval>;

  constructor() {
    this.consultar();
    // Un segundo: lo bastante rápido para que el socio no llegue al mostrador
    // antes que su nombre, y lo bastante lento para no castigar al equipo. La
    // petición no sale de la máquina.
    this.sondeo = setInterval(() => this.consultar(), 1000);
  }

  ngOnDestroy(): void {
    clearInterval(this.sondeo);
  }

  private consultar(): void {
    this.lectorLocal.estado().subscribe((estado) => {
      this.comprobado.set(true);
      this.estado.set(estado);

      const ingreso = estado?.ultimo_ingreso ?? null;
      if (!ingreso) {
        return;
      }

      this.ultimo.set(ingreso);

      if (ingreso.momento !== this.ultimoVisto) {
        this.ultimoVisto = ingreso.momento;
        if (ingreso.paso) {
          // Solo cuando alguien pasó de verdad: refrescar el historial por
          // un intento fallido no cambiaría nada y haría parpadear la lista.
          this.ingresoRegistrado.emit();
        }
      }
    });
  }

  protected hora(iso: string): string {
    return new Date(iso).toLocaleTimeString('es-CO', {
      hour: '2-digit',
      minute: '2-digit',
    });
  }

  /** Hace cuánto fue, para que se note si el panel se quedó congelado. */
  protected haceCuanto(iso: string): string {
    const segundos = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
    if (segundos < 60) {
      return 'ahora mismo';
    }
    const minutos = Math.floor(segundos / 60);
    if (minutos < 60) {
      return `hace ${minutos} min`;
    }
    return `a las ${this.hora(iso)}`;
  }
}
