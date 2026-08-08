import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { map } from 'rxjs/operators';

import { environment } from '../../../environments/environment';
import { RespuestaPaginada } from '../models/paginacion.model';

/** Un dedo enrolado. NUNCA trae la plantilla: esa solo sale del servidor
 * hacia el agente del mostrador, que es quien la compara. */
export interface Huella {
  id: number;
  dedo: DedoHuella;
  dedo_nombre: string;
  calidad: number;
  formato: string;
  fecha_captura: string;
}

export type DedoHuella =
  | 'indice_derecho'
  | 'indice_izquierdo'
  | 'pulgar_derecho'
  | 'pulgar_izquierdo'
  | 'medio_derecho'
  | 'medio_izquierdo';

/** En este orden se ofrecen. El índice va primero porque es el dedo que la
 * gente presenta sin pensar; los demás sirven cuando ese no lee bien (una
 * cicatriz, un oficio que desgasta las yemas). */
export const DEDOS: ReadonlyArray<{ valor: DedoHuella; etiqueta: string }> = [
  { valor: 'indice_derecho', etiqueta: 'Índice derecho' },
  { valor: 'indice_izquierdo', etiqueta: 'Índice izquierdo' },
  { valor: 'pulgar_derecho', etiqueta: 'Pulgar derecho' },
  { valor: 'pulgar_izquierdo', etiqueta: 'Pulgar izquierdo' },
  { valor: 'medio_derecho', etiqueta: 'Medio derecho' },
  { valor: 'medio_izquierdo', etiqueta: 'Medio izquierdo' },
];

export interface EnrolarHuella {
  dedo: DedoHuella;
  /** Plantilla del SDK en base64, tal como la entrega el agente local. */
  plantilla: string;
  calidad: number;
}

export interface ResultadoAutorizacion {
  otorgada: boolean;
  /** Cuántas huellas se borraron al retirarla. Se le dice al socio. */
  huellas_eliminadas: number;
}

export interface Lector {
  id: number;
  nombre: string;
  identificador: string;
  modelo: string;
  sede: number;
  sede_nombre: string;
  activo: boolean;
  ultima_sincronizacion: string | null;
  creado_en: string;
}

/** Al registrar o regenerar, y SOLO entonces, viene el token en claro. */
export interface LectorConToken extends Lector {
  token: string;
}

export interface LectorFormulario {
  nombre: string;
  identificador: string;
  sede: number;
  modelo?: string;
}

/**
 * Biometría (RF-15): huellas de un cliente, su autorización y los lectores.
 *
 * Ojo con el reparto de responsabilidades: la CAPTURA no pasa por aquí. El
 * navegador no puede hablar con un lector USB, así que la huella la toma el
 * agente instalado en el PC del mostrador (`LectorLocalService`) y esta clase
 * solo manda al servidor la plantilla que aquel devuelve.
 */
@Injectable({ providedIn: 'root' })
export class BiometriaService {
  private readonly http = inject(HttpClient);
  private readonly base = environment.apiUrl;

  // --- Huellas de un cliente ---

  listarHuellas(clienteId: number): Observable<Huella[]> {
    return this.http
      .get<RespuestaPaginada<Huella>>(`${this.base}/clientes/${clienteId}/huellas/`)
      .pipe(map((r) => r.results));
  }

  enrolar(clienteId: number, datos: EnrolarHuella): Observable<Huella> {
    return this.http.post<Huella>(`${this.base}/clientes/${clienteId}/huellas/`, datos);
  }

  /** Borrado real: un dato biométrico retirado desaparece. */
  eliminarHuella(clienteId: number, huellaId: number): Observable<void> {
    return this.http.delete<void>(`${this.base}/clientes/${clienteId}/huellas/${huellaId}/`);
  }

  /** Otorga o retira la autorización biométrica. Retirarla borra las huellas
   * en el servidor: no es una preferencia de interfaz. */
  fijarAutorizacion(clienteId: number, otorgada: boolean): Observable<ResultadoAutorizacion> {
    return this.http.post<ResultadoAutorizacion>(
      `${this.base}/clientes/${clienteId}/autorizacion-biometrica/`,
      { otorgada },
    );
  }

  // --- Lectores ---

  listarLectores(): Observable<Lector[]> {
    return this.http
      .get<RespuestaPaginada<Lector>>(`${this.base}/dispositivos-biometricos/`)
      .pipe(map((r) => r.results));
  }

  crearLector(datos: LectorFormulario): Observable<LectorConToken> {
    return this.http.post<LectorConToken>(`${this.base}/dispositivos-biometricos/`, datos);
  }

  actualizarLector(
    id: number,
    datos: Partial<LectorFormulario> & { activo?: boolean },
  ): Observable<Lector> {
    return this.http.patch<Lector>(`${this.base}/dispositivos-biometricos/${id}/`, datos);
  }

  /** El token anterior deja de valer en el acto: hay que reconfigurar el
   * agente de ese PC o el lector se queda fuera. */
  regenerarToken(id: number): Observable<LectorConToken> {
    return this.http.post<LectorConToken>(
      `${this.base}/dispositivos-biometricos/${id}/regenerar-token/`,
      {},
    );
  }

  desactivarLector(id: number): Observable<void> {
    return this.http.delete<void>(`${this.base}/dispositivos-biometricos/${id}/`);
  }

  /** Volver a poner en servicio un lector dado de baja. El token que tenía
   * sigue siendo el mismo: dar de baja no lo cambia, solo lo desactiva. */
  reactivarLector(id: number): Observable<Lector> {
    return this.actualizarLector(id, { activo: true });
  }
}
