/**
 * Configuración de PRODUCCIÓN.
 *
 * El API vive en su propio host y el frontend en el suyo
 * (`api.trainessfit.com` sirviendo a `www.trainessfit.com`). Eso no complica
 * nada: el gimnasio nunca se dedujo del host del API, sino que viaja dentro
 * del JWT —y como campo `subdominio` en el login, que es la única petición
 * que todavía no tiene token.
 *
 * ## El `/api` del final NO sobra
 *
 * Todas las rutas del backend cuelgan de `/api/` (ver `config/urls.py`), y
 * los servicios construyen sus URLs pegando el recurso a este valor
 * (`${apiUrl}/clientes`). Sin el sufijo, cada petición sale hacia
 * `https://api.trainessfit.com/clientes/` y el backend responde 404 a
 * absolutamente todo, incluido el login. Queda redundante de leer
 * —"api…/api"— pero es lo que hace que el host propio funcione.
 */
export const environment = {
  production: true,
  apiUrl: 'https://api.trainessfit.com/api',

  /**
   * Dominio bajo el que entra cada gimnasio: `sugimnasio.trainessfit.com`.
   *
   * Escrito y no deducido del hostname del navegador. Deducirlo sería más
   * automático y ya nos costó una caída entera: `www` se leyó como el
   * subdominio de un gimnasio y nadie pudo entrar. Una constante por entorno
   * no se equivoca sola.
   */
  dominioBase: 'trainessfit.com',
};
