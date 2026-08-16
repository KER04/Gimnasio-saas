import { environment } from '../../../environments/environment';

/**
 * La dirección con la que un gimnasio entra al sistema.
 *
 * El panel del proveedor enseñaba el subdominio suelto (`powerfit`), que no
 * se puede pulsar ni pegar en un WhatsApp. Lo que hace falta ahí no es el
 * identificador sino la URL: darla de alta y mandársela al cliente es el
 * mismo gesto.
 *
 * Funciones puras y sin dependencias de Angular: se prueban sin navegador,
 * que importa porque Karma necesita Chrome y no siempre está disponible.
 */

/** `powerfit` -> `powerfit.trainessfit.com`. Lo que se ENSEÑA. */
export function hostDelGimnasio(subdominio: string): string {
  const limpio = (subdominio ?? '').trim().toLowerCase();
  return limpio ? `${limpio}.${environment.dominioBase}` : '';
}

/**
 * `powerfit` -> `https://powerfit.trainessfit.com`. Lo que se ABRE.
 *
 * El protocolo sale de la página que ya se está viendo en vez de estar
 * escrito: en producción el panel se sirve por HTTPS y en desarrollo por
 * HTTP, así que copiarlo de ahí acierta en los dos sin una constante más que
 * mantener. Fijar `https://` a mano dejaría el enlace roto en local.
 */
export function enlaceDelGimnasio(subdominio: string, protocolo = location.protocol): string {
  const host = hostDelGimnasio(subdominio);
  return host ? `${protocolo}//${host}` : '';
}
