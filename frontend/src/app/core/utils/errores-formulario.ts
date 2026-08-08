import { HttpErrorResponse } from '@angular/common/http';
import { WritableSignal } from '@angular/core';

import { mensajesDeError } from './errores.util';

/** Errores de campo tal como los pintan las plantillas. */
export type ErroresPorCampo = Record<string, string[]>;

export interface ErroresRepartidos {
  /** Para pintar debajo de cada campo. */
  porCampo: ErroresPorCampo;
  /**
   * Un solo mensaje para enseñar JUNTO AL BOTÓN que se acaba de pulsar.
   *
   * Es la parte que faltaba. Pintar el error solo bajo su campo funciona en
   * un panel pequeño, pero en un formulario largo el campo puede estar fuera
   * de la pantalla: se pulsa Guardar, no pasa nada visible y parece que la
   * aplicación se traga el dato en silencio. Pasó de verdad con una cédula
   * repetida en el alta de clientes.
   */
  resumen: string | null;
  /** El primer campo rechazado, para llevar la vista hasta él. */
  primerCampo: string | null;
}

/** Claves que no son campos del formulario y no deben buscarse en el DOM. */
const NO_SON_CAMPOS = new Set(['detail', 'non_field_errors']);

/**
 * Reparte el cuerpo de error de DRF en lo que necesita un formulario.
 *
 * DRF devuelve `{"campo": "texto"}` o `{"campo": ["texto", ...]}` según el
 * caso, y cada pantalla lo estaba desenredando a su manera. Aquí se hace una
 * vez.
 */
export function repartirErrores(error: unknown): ErroresRepartidos {
  const vacio: ErroresRepartidos = { porCampo: {}, resumen: null, primerCampo: null };

  if (!(error instanceof HttpErrorResponse) || !error.error) {
    return vacio;
  }

  const cuerpo = error.error as Record<string, unknown>;
  if (typeof cuerpo !== 'object' || Array.isArray(cuerpo)) {
    return vacio;
  }

  // `detail` es un mensaje general, no de un campo: va directo al resumen.
  if (typeof cuerpo['detail'] === 'string') {
    return { porCampo: {}, resumen: cuerpo['detail'], primerCampo: null };
  }

  const porCampo: ErroresPorCampo = {};
  let resumen: string | null = null;
  let primerCampo: string | null = null;

  for (const [campo, valor] of Object.entries(cuerpo)) {
    const mensajes = mensajesDeError(valor);
    if (mensajes.length === 0) {
      continue;
    }
    porCampo[campo] = mensajes;
    if (resumen === null) {
      resumen = mensajes[0];
      primerCampo = NO_SON_CAMPOS.has(campo) ? null : campo;
    }
  }

  return { porCampo, resumen, primerCampo };
}

/**
 * Lo que hace un formulario cuando el servidor le rechaza algo, en una línea.
 *
 * ```ts
 * aplicarErrores(error, this.erroresCampo, this.error, 'No se pudo guardar la sede.');
 * ```
 *
 * Reparte los mensajes por campo, pone el primero junto al botón y lleva la
 * vista al campo rechazado. Se pasan las señales en vez de heredar de una
 * clase base: los componentes de Angular no se heredan cómodamente, y así
 * cada pantalla conserva sus propios nombres.
 *
 * @param porDefecto qué decir si el error no trae nada legible (un 500, la
 *   red caída). Sin esto el formulario se quedaría mudo justo cuando peor
 *   sabe el usuario qué pasó.
 */
export function aplicarErrores(
  error: unknown,
  erroresCampo: WritableSignal<any>,
  resumen: WritableSignal<string | null>,
  porDefecto = 'No se pudo guardar.',
): void {
  const reparto = repartirErrores(error);
  erroresCampo.set(reparto.porCampo);
  resumen.set(reparto.resumen ?? porDefecto);
  llevarLaVistaAlCampo(reparto.primerCampo);
}

/**
 * Sube al campo que el servidor rechazó y lo enfoca.
 *
 * Los `id` de los formularios coinciden con los nombres de los campos del
 * API (`cedula`, `telefono`…), así que basta buscarlos. Si alguno no cuadra
 * no pasa nada: el resumen junto al botón ya dice qué falla.
 */
export function llevarLaVistaAlCampo(campo: string | null): void {
  if (!campo) {
    return;
  }
  const elemento = document.getElementById(campo);
  if (!elemento) {
    return;
  }
  elemento.scrollIntoView({ behavior: 'smooth', block: 'center' });
  elemento.focus({ preventScroll: true });
}
