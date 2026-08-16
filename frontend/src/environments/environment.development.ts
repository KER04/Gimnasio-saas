/** Configuración de DESARROLLO (reemplaza a environment.ts al servir/compilar
 * en modo development, ver `fileReplacements` en angular.json). */
export const environment = {
  production: false,
  apiUrl: 'http://localhost:8000/api',

  /**
   * Los navegadores resuelven cualquier `*.localhost` a la máquina local, así
   * que `gimx.localhost:4200` funciona sin tocar DNS ni el archivo hosts. El
   * enlace del panel se puede abrir en desarrollo igual que en producción.
   */
  dominioBase: 'localhost:4200',
};
