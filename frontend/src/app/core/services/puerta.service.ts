import { Injectable, inject, signal } from '@angular/core';

import { EstadoLectorLocal, LectorLocalService, UltimoIngreso } from './lector-local.service';

/** Cada cuánto se pregunta cuando SÍ hay un lector en este equipo. */
const RITMO_CON_LECTOR_MS = 1_000;

/**
 * Cada cuánto se vuelve a intentar cuando no hay agente.
 *
 * Un minuto y no un segundo: la mayoría de los equipos no tienen lector —el
 * portátil del dueño, un móvil— y preguntar cada segundo allí sería una
 * petición fallida por segundo durante toda la jornada, para nada. Se sigue
 * reintentando de vez en cuando porque el agente puede arrancar después que
 * el navegador, que es lo normal al encender el mostrador.
 */
const RITMO_SIN_LECTOR_MS = 60_000;

/**
 * El estado de la puerta de ESTE equipo, para toda la aplicación.
 *
 * ## Por qué un servicio y no que cada pantalla pregunte
 *
 * Lo consultan dos sitios: el panel grande de Control de acceso y el aviso
 * que sale en cualquier vista. Si cada uno preguntara por su cuenta habría
 * dos relojes pidiendo lo mismo y, peor, cada uno decidiendo por separado si
 * un ingreso es nuevo: la misma entrada podría refrescar el historial dos
 * veces. Con un solo sondeo hay una sola verdad.
 *
 * El sondeo arranca cuando alguien lo pide por primera vez y no se para: la
 * puerta sigue existiendo aunque el operario esté mirando el inventario, que
 * es justamente el caso para el que existe el aviso.
 */
@Injectable({ providedIn: 'root' })
export class PuertaService {
  private readonly lectorLocal = inject(LectorLocalService);

  /** `null` mientras no se sabe, y también cuando no hay agente aquí. */
  readonly estado = signal<EstadoLectorLocal | null>(null);

  /** Lo último que pasó en la puerta. Persiste: es el estado, no un aviso. */
  readonly ultimoIngreso = signal<UltimoIngreso | null>(null);

  /**
   * Sube cada vez que llega un ingreso NUEVO. Quien quiera reaccionar
   * observa este número en vez del ingreso: dos personas distintas pueden
   * entrar con el mismo resultado, y comparar el contenido no lo detectaría.
   */
  readonly novedades = signal(0);

  /** Ya se preguntó al menos una vez. Antes de eso no hay nada que dibujar. */
  readonly comprobado = signal(false);

  private ultimoVisto: string | null = null;
  private estadoAnterior: string | null = null;
  private temporizador: ReturnType<typeof setTimeout> | null = null;
  private enMarcha = false;

  /**
   * La primera respuesta no cuenta como novedad.
   *
   * El agente devuelve siempre el ÚLTIMO ingreso, sin fecha de caducidad. Al
   * cargar la página, esa entrada puede ser de hace horas; tomarla por nueva
   * haría saltar el aviso en cada recarga anunciando a alguien que entró esta
   * mañana, y refrescaría el historial sin motivo.
   */
  private primeraRespuesta = true;

  /** Idempotente: la llaman todos los que necesitan el estado. */
  iniciar(): void {
    if (this.enMarcha) {
      return;
    }
    this.enMarcha = true;
    this.consultar();
  }

  private consultar(): void {
    this.lectorLocal.estado().subscribe((estado) => {
      this.comprobado.set(true);

      // ¡OJO! Solo se escribe la señal cuando el contenido CAMBIA.
      //
      // Cada respuesta trae un objeto recién construido desde el JSON, así
      // que asignarlo a secas despierta a todo el que lo observa una vez por
      // segundo aunque no haya pasado nada. Eso hacía que el panel del
      // mostrador diera por nuevo el mismo ingreso en cada vuelta y pidiera
      // el historial de asistencias entero, una vez por segundo: la lista de
      // "Últimos ingresos" no paraba de recargarse.
      const comoTexto = JSON.stringify(estado);
      if (comoTexto !== this.estadoAnterior) {
        this.estadoAnterior = comoTexto;
        this.estado.set(estado);
      }

      const ingreso = estado?.ultimo_ingreso ?? null;
      if (ingreso && ingreso.momento !== this.ultimoVisto) {
        const esNovedad = !this.primeraRespuesta;
        this.ultimoVisto = ingreso.momento;
        this.ultimoIngreso.set(ingreso);
        if (esNovedad) {
          this.novedades.update((n) => n + 1);
        }
      }
      this.primeraRespuesta = false;

      // El ritmo se decide DESPUÉS de cada respuesta y no una sola vez al
      // arrancar: así un equipo que enciende el agente más tarde pasa solo
      // al ritmo rápido, sin recargar la página.
      this.programar(estado ? RITMO_CON_LECTOR_MS : RITMO_SIN_LECTOR_MS);
    });
  }

  private programar(milisegundos: number): void {
    if (this.temporizador !== null) {
      clearTimeout(this.temporizador);
    }
    // setTimeout encadenado y no setInterval: encadenando, la siguiente
    // consulta sale cuando la anterior YA respondió. Con un intervalo fijo,
    // si una respuesta tarda más que el intervalo se irían apilando.
    this.temporizador = setTimeout(() => this.consultar(), milisegundos);
  }
}
