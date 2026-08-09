import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { environment } from '../../../environments/environment';
import { RespuestaPaginada } from '../models/paginacion.model';

export type AccionAuditoria =
  | 'crear'
  | 'actualizar'
  | 'anular'
  | 'eliminar'
  | 'autorizar'
  | 'login'
  | 'impersonar';

export interface EntradaAuditoria {
  id: number;
  fecha_hora: string;
  accion: AccionAuditoria;
  accion_nombre: string;
  /** Tabla afectada: `ventas`, `usuarios`, `asistencias`… */
  entidad: string;
  entidad_id: number | null;
  usuario_id: number | null;
  /** `null` si ese usuario ya fue eliminado: la traza le sobrevive. */
  usuario_nombre: string | null;
  sede_id: number | null;
  sede_nombre: string | null;
  /** La acción la hizo el proveedor, no el gimnasio. */
  es_soporte: boolean;
  valor_anterior: Record<string, unknown> | null;
  valor_nuevo: Record<string, unknown> | null;
  ip: string | null;
}

export interface FiltrosAuditoria {
  desde?: string;
  hasta?: string;
  accion?: string;
  entidad?: string;
  pagina?: number;
}

/** Consulta de la traza (`config.auditoria`). Solo lectura: no hay crear,
 * editar ni borrar, y no es un olvido — una traza modificable desde la
 * aplicación no sirve para lo que existe. */
@Injectable({ providedIn: 'root' })
export class AuditoriaService {
  private readonly http = inject(HttpClient);

  listar(filtros: FiltrosAuditoria = {}): Observable<RespuestaPaginada<EntradaAuditoria>> {
    let params = new HttpParams();
    for (const [clave, valor] of Object.entries(filtros)) {
      if (valor !== undefined && valor !== null && valor !== '') {
        params = params.set(clave === 'pagina' ? 'page' : clave, String(valor));
      }
    }
    return this.http.get<RespuestaPaginada<EntradaAuditoria>>(
      `${environment.apiUrl}/auditoria/`,
      { params },
    );
  }
}
