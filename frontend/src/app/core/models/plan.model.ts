/**
 * Contrato de la capa de planes (`GET /api/planes/`, `apps.ventas.serializers.PlanSerializer`).
 * `precio` viaja como texto (`"50000.00"`), igual que el resto de importes
 * del backend: se formatea solo al mostrarlo, nunca se opera con él como
 * `number` (ver el mismo criterio documentado en `cliente.model.ts`).
 */

/**
 * Frecuencia del plan (`planes.tipo` en el backend).
 *
 * NO es una lista cerrada: cada gimnasio puede guardar la suya ("trimestral",
 * "anual"...) escribiéndola en el formulario, y desde ese momento queda como
 * opción elegible. Las tres de abajo son las de siempre y se declaran aparte
 * porque el código sí distingue una: `por_sesion` es la única sin vigencia
 * (no lleva `duracion_dias` ni genera membresía). `string & {}` mantiene el
 * autocompletado de las tres conocidas sin cerrar el tipo.
 */
export type TipoPlan = 'mensual' | 'quincenal' | 'por_sesion' | (string & {});

/** Un plan del catálogo, tal como lo devuelve `GET /api/planes/` (paginado). */
export interface Plan {
  id: number;
  nombre: string;
  tipo: TipoPlan;
  duracion_dias: number | null;
  precio: string;
  requiere_entrenador: boolean;
  sede: number | null;
  activo: boolean;
}

/** Payload de escritura de un plan (`POST`/`PATCH /api/planes/`). */
export interface PlanFormulario {
  nombre: string;
  tipo: TipoPlan;
  /** `null` obligatorio cuando `tipo` es `'por_sesion'`, y mayor que cero
   * para cualquier otra frecuencia, incluidas las nuevas (ck_planes_duracion). */
  duracion_dias: number | null;
  /** Texto, igual que en `Plan.precio`: nunca se opera como `number`. */
  precio: string;
  requiere_entrenador: boolean;
  /** `null` = plan disponible en todas las sedes del gimnasio. */
  sede: number | null;
  activo: boolean;
}
