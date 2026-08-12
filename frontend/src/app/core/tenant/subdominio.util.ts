/**
 * Extrae el subdominio del gimnasio a partir del hostname del navegador.
 *
 * En producción cada gimnasio entra por su propia URL
 * (`gimnasio1.miapp.com`), así que el subdominio identifica al tenant sin que
 * el usuario tenga que escribir nada. En desarrollo, entrando por `localhost`
 * a secas, no hay nada que deducir y hay que pedírselo.
 *
 * Función pura y sin dependencias de Angular: se puede probar sin navegador,
 * que importa porque Karma necesita Chrome y no siempre está disponible.
 */

/** `127.0.0.1` tiene cuatro segmentos separados por puntos igual que un
 * dominio, así que sin esto se interpretaría `127` como subdominio. */
const IPV4 = /^\d{1,3}(\.\d{1,3}){3}$/;

/**
 * Dominios de plataformas PaaS que no tienen nada que ver con el gimnasio.
 *
 * Mientras no haya dominio propio con comodín, Railway asigna URLs como
 * `frontend-production-11c4.up.railway.app`. Sin esta excepción,
 * `frontend-production-11c4` se leería como el código de un gimnasio: el
 * login daría por deducido el tenant, escondería el campo "código de
 * gimnasio" y no habría forma de entrar a ninguno.
 *
 * Se comparan con un punto delante (`.up.railway.app`) para que el sufijo
 * tenga que ser un dominio padre de verdad y no una coincidencia de texto al
 * final del nombre.
 */
const SUFIJOS_PLATAFORMA = ['up.railway.app', 'vercel.app', 'netlify.app', 'onrender.com'];

/**
 * Prefijos que nunca son un gimnasio.
 *
 * El backend los tiene RESERVADOS (`SUBDOMINIOS_RESERVADOS`, en
 * `apps/plataforma/subdominios.py`): no se le pueden asignar a nadie al dar
 * de alta. Leerlos aquí como código de gimnasio solo puede acabar en una
 * búsqueda que falla siempre.
 *
 * Y falla de la peor manera. Entrando por `www.midominio.com` se deducía el
 * gimnasio "www", con lo que el login ESCONDÍA el campo "código de gimnasio"
 * —creyendo que ya lo sabía— y mandaba `subdominio: "www"`. El backend
 * respondía "No existe ningún gimnasio con el subdominio www" y no había
 * forma de corregirlo desde la pantalla: lo deducido de la URL manda sobre lo
 * escrito a mano, y el campo para escribirlo estaba oculto. Nadie podía
 * entrar.
 *
 * Solo están los que un navegador puede llegar a visitar. El resto de la
 * lista del backend (`smtp`, `ns1`…) no son direcciones de una página.
 */
const PREFIJOS_DE_PLATAFORMA = new Set(['www', 'app', 'api', 'admin', 'panel']);

export function subdominioDesdeHostname(hostname: string): string | null {
  if (!hostname) {
    return null;
  }

  // Defensivo: la firma espera un hostname, pero es fácil pasarle un `host`
  // (que incluye el puerto) sin darse cuenta.
  const limpio = hostname.split(':')[0].trim().toLowerCase();

  if (!limpio || limpio === 'localhost' || IPV4.test(limpio)) {
    return null;
  }

  if (SUFIJOS_PLATAFORMA.some((sufijo) => limpio.endsWith(`.${sufijo}`))) {
    return null;
  }

  const partes = limpio.split('.').filter((parte) => parte.length > 0);

  if (partes.length < 2) {
    return null;
  }

  const candidato = partes[0];

  // Antes de cualquier otra cosa: si es un prefijo de la plataforma, no hay
  // gimnasio que deducir y hay que pedir el código como en `localhost`.
  if (PREFIJOS_DE_PLATAFORMA.has(candidato)) {
    return null;
  }

  // `gimx.localhost` -> `gimx`. Los navegadores resuelven cualquier
  // `*.localhost` a la máquina local, así que en desarrollo se puede
  // reproducir exactamente el comportamiento de producción sin tocar DNS.
  if (partes[partes.length - 1] === 'localhost') {
    return candidato;
  }

  // A partir de aquí hacen falta TRES segmentos. Con dos estamos ante un
  // dominio desnudo (`miapp.com`), no ante un subdominio: devolver `miapp`
  // sería inventarse un gimnasio que no existe.
  if (partes.length < 3) {
    return null;
  }

  return candidato;
}
