import { Component, effect, inject, output, untracked } from '@angular/core';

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
      // `novedades` es lo ÚNICO que suscribe este efecto. El ingreso se lee
      // con `untracked` a propósito: si se leyera normal, cualquier cambio en
      // esa señal volvería a disparar el efecto y a pedir el historial
      // entero, que es exactamente lo que hacía que la lista de "Últimos
      // ingresos" se recargara sin parar.
      const cuantas = this.puerta.novedades();
      if (cuantas === 0) {
        return;
      }

      const ingreso = untracked(() => this.puerta.ultimoIngreso());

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
