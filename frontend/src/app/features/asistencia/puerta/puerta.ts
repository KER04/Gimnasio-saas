import { Component, effect, inject, output } from '@angular/core';

import { PuertaService } from '../../../core/services/puerta.service';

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
 *
 * El sondeo no vive aquí sino en `PuertaService`, compartido con el aviso
 * que sale en el resto de pantallas.
 */
@Component({
  selector: 'app-puerta-huella',
  imports: [],
  templateUrl: './puerta.html',
})
export class PuertaHuella {
  private readonly puerta = inject(PuertaService);

  /** Alguien entró: la pantalla de al lado refresca su historial. */
  readonly ingresoRegistrado = output<void>();

  protected readonly estado = this.puerta.estado;
  protected readonly ultimo = this.puerta.ultimoIngreso;
  protected readonly comprobado = this.puerta.comprobado;

  constructor() {
    this.puerta.iniciar();

    effect(() => {
      // Leer `novedades` es lo que suscribe este efecto; el resto se lee sin
      // rastrear para no volver a dispararlo cuando cambie otra cosa.
      this.puerta.novedades();
      const ingreso = this.puerta.ultimoIngreso();

      // Solo cuando alguien pasó de verdad: refrescar el historial por un
      // intento fallido no cambiaría nada y haría parpadear la lista.
      if (ingreso?.paso) {
        this.ingresoRegistrado.emit();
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
