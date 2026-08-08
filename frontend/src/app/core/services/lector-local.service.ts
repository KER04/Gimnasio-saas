import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, catchError, of, throwError, timeout } from 'rxjs';

/**
 * El lector de huellas de ESTE equipo, a través del agente local.
 *
 * ## Por qué hace falta un agente y no basta el navegador
 *
 * Un navegador no puede hablar con un lector USB: el ZK-9500 se maneja con el
 * SDK propietario de ZKTeco, que es una librería de Windows. No hay API web
 * que sirva. Así que en el PC del mostrador corre un agente pequeño que sí
 * habla con el lector y expone lo mínimo en `127.0.0.1`, y esta pantalla se
 * lo pide a él.
 *
 * Que sea `http://` y no `https://` no es un descuido: los navegadores tratan
 * `127.0.0.1` como origen seguro precisamente para este caso, así que una
 * página servida por HTTPS puede llamarlo sin que la bloqueen por contenido
 * mixto. El tráfico no sale de la máquina.
 *
 * ## El contrato con el agente
 *
 * - `GET /estado` -> `{ version, lector_conectado, modelo }`
 * - `POST /capturar` -> `{ plantilla, calidad }` (plantilla en base64)
 * - `GET /captura/progreso` -> `{ en_curso, paso, de }`
 *
 * `/capturar` se queda esperando hasta que la persona ha puesto el dedo las
 * TRES veces que el SDK necesita para construir una plantilla de registro
 * (con una sola, el lector luego no la reconoce bien). De ahí el tiempo de
 * espera largo, y de ahí que el progreso vaya por un endpoint aparte: sin él
 * la pantalla no podría decir "levanta el dedo y ponlo otra vez", y la gente
 * lo deja quieto esperando a que pase algo.
 */

/** Puerto del agente. Fijo a propósito: el operador del mostrador no tiene
 * por qué configurar nada en el navegador, y el agente ya se instala con
 * este valor. */
export const BASE_AGENTE = 'http://127.0.0.1:9501';

/** Lo que tarda una persona en entender que le toca poner el dedo, colocarlo
 * y que el sensor lo lea. Treinta segundos es de sobra y evita dejar la
 * pantalla colgada para siempre si el agente se queda pensando. */
const ESPERA_CAPTURA_MS = 30_000;

/** El estado se pregunta al abrir la pantalla: tiene que fallar rápido para
 * poder decir "aquí no hay lector" sin hacer esperar a nadie. */
const ESPERA_ESTADO_MS = 2_000;

/** Lo último que pasó en la puerta de este equipo. */
export interface UltimoIngreso {
  /** ISO. Sirve para saber si es nuevo respecto a lo que ya se enseñó. */
  momento: string;
  /** El nombre del socio, o "No reconocido". */
  titulo: string;
  /** Qué decirle a la persona. `null` cuando no hay nada que añadir. */
  mensaje: string | null;
  paso: boolean;
}

export interface EstadoLectorLocal {
  version: string;
  lector_conectado: boolean;
  modelo: string;
  /** `null` en un equipo que no vigila la puerta. */
  sede: string | null;
  huellas_cargadas: number;
  ultima_sincronizacion: string | null;
  /** Entradas registradas sin conexión, todavía sin reportar. */
  entradas_pendientes: number;
  ultimo_ingreso: UltimoIngreso | null;
}

export interface CapturaHuella {
  /** Plantilla del SDK en base64, lista para mandar al servidor. */
  plantilla: string;
  calidad: number;
}

export interface ProgresoCaptura {
  en_curso: boolean;
  /** Muestras ya tomadas. */
  paso: number;
  /** Cuántas hacen falta (tres). */
  de: number;
}

/** Distingue "no hay agente en este equipo" de "el agente falló", porque lo
 * que hay que hacer es distinto: instalarlo, o mirar qué le pasa. */
export type MotivoFalloLector = 'sin-agente' | 'sin-lector' | 'captura-fallida';

export class ErrorLectorLocal extends Error {
  constructor(readonly motivo: MotivoFalloLector, mensaje: string) {
    super(mensaje);
  }
}

@Injectable({ providedIn: 'root' })
export class LectorLocalService {
  private readonly http = inject(HttpClient);

  /**
   * Estado del agente en este equipo. Devuelve `null` en vez de fallar
   * cuando no hay ninguno: no tener lector es lo NORMAL en la mayoría de los
   * equipos (el portátil del dueño, el móvil), y no es un error que haya que
   * enseñarle a nadie.
   */
  estado(): Observable<EstadoLectorLocal | null> {
    return this.http.get<EstadoLectorLocal>(`${BASE_AGENTE}/estado`).pipe(
      timeout(ESPERA_ESTADO_MS),
      catchError(() => of(null)),
    );
  }

  /**
   * Pide una captura. Se resuelve cuando el socio pone el dedo.
   *
   * Los fallos se traducen a algo que el operador pueda leer: nadie en un
   * mostrador sabe qué es un `ERR_CONNECTION_REFUSED`.
   */
  capturar(): Observable<CapturaHuella> {
    return this.http.post<CapturaHuella>(`${BASE_AGENTE}/capturar`, {}).pipe(
      timeout(ESPERA_CAPTURA_MS),
      catchError((error: unknown) => throwError(() => this.traducir(error))),
    );
  }

  /**
   * Cuántas muestras lleva tomadas la captura en curso. Devuelve `null` si no
   * se puede preguntar: es información para animar la espera, no algo por lo
   * que valga la pena romper nada.
   */
  progreso(): Observable<ProgresoCaptura | null> {
    return this.http.get<ProgresoCaptura>(`${BASE_AGENTE}/captura/progreso`).pipe(
      timeout(ESPERA_ESTADO_MS),
      catchError(() => of(null)),
    );
  }

  /**
   * Le dice al agente que vuelva a bajar las huellas.
   *
   * Se llama en cuanto el servidor confirma un enrolamiento. Sin esto, el
   * socio que acaba de dar su huella no podría entrar por la puerta hasta el
   * siguiente ciclo de sincronización —quince minutos—, con él todavía en el
   * mostrador y el lector diciéndole que no lo reconoce.
   *
   * No falla nunca hacia fuera: si el agente no responde, la huella ya está
   * guardada y el ciclo normal la recogerá igual.
   */
  sincronizar(): Observable<void> {
    return this.http.post<void>(`${BASE_AGENTE}/sincronizar`, {}).pipe(
      timeout(ESPERA_ESTADO_MS),
      catchError(() => of(undefined)),
    );
  }

  private traducir(error: unknown): ErrorLectorLocal {
    if (error instanceof HttpErrorResponse) {
      // status 0 = no hubo respuesta: el agente no está corriendo, o lo
      // bloqueó el cortafuegos. Para el operador es lo mismo.
      if (error.status === 0) {
        return new ErrorLectorLocal(
          'sin-agente',
          'No se detecta el lector en este equipo. Comprueba que el programa del ' +
            'lector esté abierto y que el aparato esté conectado.',
        );
      }
      if (error.status === 503) {
        return new ErrorLectorLocal(
          'sin-lector',
          'El programa del lector está abierto, pero no encuentra el aparato. ' +
            'Desconéctalo y vuelve a conectarlo al USB.',
        );
      }
      const detalle = (error.error as { detail?: string } | null)?.detail;
      return new ErrorLectorLocal(
        'captura-fallida',
        detalle ?? 'No se pudo leer la huella. Limpia el sensor y vuelve a intentarlo.',
      );
    }

    // Se agotó la espera: el socio no puso el dedo.
    return new ErrorLectorLocal(
      'captura-fallida',
      'No se leyó ninguna huella. Vuelve a intentarlo poniendo el dedo sobre el sensor.',
    );
  }
}
