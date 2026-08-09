import { Component, computed, inject, signal } from '@angular/core';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';

import { AuditoriaService, EntradaAuditoria } from '../../core/services/auditoria.service';

/** Cómo se llaman las tablas por su nombre, no por el de la base. */
const NOMBRES_DE_ENTIDAD: Record<string, string> = {
  ventas: 'Venta',
  usuarios: 'Usuario',
  asistencias: 'Ingreso',
  membresias: 'Membresía',
  clientes: 'Cliente',
  productos: 'Producto',
  sedes: 'Sede',
  planes: 'Plan',
  autorizaciones_datos: 'Autorización de datos',
  movimientos_inventario: 'Movimiento de inventario',
};

/** Y los campos igual: `precio_pagado` no es el nombre de nada. */
const NOMBRES_DE_CAMPO: Record<string, string> = {
  precio_pagado: 'precio pagado',
  motivo_autorizacion: 'motivo',
  autorizado_por: 'autorizado por',
  cliente_id: 'cliente',
  password_restablecida_por_soporte: 'contraseña restablecida por soporte',
  autorizacion_biometria: 'autorización biométrica',
  huellas_eliminadas: 'huellas eliminadas',
  usuario_plataforma: 'agente de soporte',
  saldo_resultante: 'quedan',
  motivo_descuento: 'motivo del descuento',
  motivo_anulacion: 'motivo de la anulación',
  membresias_canceladas: 'membresías canceladas',
};

/** Un cambio concreto, ya legible. */
export interface CambioLegible {
  campo: string;
  antes: string | null;
  despues: string | null;
}

/**
 * La traza de auditoría (RF-02).
 *
 * ## Por qué no se enseña el JSON
 *
 * `valor_anterior` y `valor_nuevo` son JSONB porque la traza cubre entidades
 * muy distintas con un solo esquema. Volcarlos en pantalla habría sido lo
 * fácil y habría dejado el problema donde estaba: leer `{"precio": "65000.00"}`
 * cuesta lo mismo que entrar a la base de datos, que es de lo que veníamos.
 *
 * Aquí se comparan los dos lados y sale "precio: 65.000 → 70.000", campo por
 * campo. Es la diferencia entre tener auditoría y poder usarla.
 */
@Component({
  selector: 'app-auditoria',
  imports: [ReactiveFormsModule],
  templateUrl: './auditoria.html',
})
export class Auditoria {
  private readonly servicio = inject(AuditoriaService);
  private readonly fb = inject(FormBuilder);

  protected readonly entradas = signal<EntradaAuditoria[]>([]);
  protected readonly total = signal(0);
  protected readonly pagina = signal(1);
  protected readonly cargando = signal(true);
  protected readonly error = signal<string | null>(null);

  protected readonly acciones = [
    { valor: '', etiqueta: 'Todas las acciones' },
    { valor: 'crear', etiqueta: 'Crear' },
    { valor: 'actualizar', etiqueta: 'Actualizar' },
    { valor: 'anular', etiqueta: 'Anular' },
    { valor: 'eliminar', etiqueta: 'Eliminar' },
    { valor: 'autorizar', etiqueta: 'Autorizar' },
    { valor: 'login', etiqueta: 'Inicio de sesión' },
    { valor: 'impersonar', etiqueta: 'Suplantación' },
  ];

  protected readonly filtros = this.fb.nonNullable.group({
    desde: [''],
    hasta: [''],
    accion: [''],
  });

  protected readonly hayMas = computed(() => this.entradas().length < this.total());

  constructor() {
    this.cargar();
  }

  protected cargar(pagina = 1): void {
    this.cargando.set(true);
    this.error.set(null);
    this.pagina.set(pagina);

    const v = this.filtros.getRawValue();
    this.servicio.listar({ ...v, pagina }).subscribe({
      next: (respuesta) => {
        // Al pasar de página se acumula en vez de sustituir: la traza se lee
        // hacia atrás en el tiempo, y perder lo ya leído al pedir más obliga
        // a empezar de nuevo cada vez.
        this.entradas.set(
          pagina === 1 ? respuesta.results : [...this.entradas(), ...respuesta.results],
        );
        this.total.set(respuesta.count);
        this.cargando.set(false);
      },
      error: () => {
        this.cargando.set(false);
        this.error.set('No se pudo cargar la auditoría.');
      },
    });
  }

  protected aplicarFiltros(): void {
    this.cargar(1);
  }

  protected verMas(): void {
    this.cargar(this.pagina() + 1);
  }

  protected limpiar(): void {
    this.filtros.reset({ desde: '', hasta: '', accion: '' });
    this.cargar(1);
  }

  // --- Lectura ---

  protected queCosa(entrada: EntradaAuditoria): string {
    // Un inicio de sesión no es "Usuario #5": quién entró ya se lee en la
    // línea de abajo, y repetirlo con un id no añade nada.
    if (entrada.accion === 'login') {
      return 'en el sistema';
    }
    const nombre = NOMBRES_DE_ENTIDAD[entrada.entidad] ?? entrada.entidad;
    return entrada.entidad_id === null ? nombre : `${nombre} #${entrada.entidad_id}`;
  }

  /**
   * Los cambios de una entrada, ya en "campo: antes → después".
   *
   * Se recorren las claves de los DOS lados: un alta solo tiene `valor_nuevo`
   * y una baja solo `valor_anterior`, y en ambos casos hay algo que contar.
   */
  protected cambios(entrada: EntradaAuditoria): CambioLegible[] {
    const antes = entrada.valor_anterior ?? {};
    const despues = entrada.valor_nuevo ?? {};
    const claves = new Set([...Object.keys(antes), ...Object.keys(despues)]);

    const salida: CambioLegible[] = [];
    for (const clave of claves) {
      const valorAntes = this.comoTexto(antes[clave]);
      const valorDespues = this.comoTexto(despues[clave]);
      // Si no cambió, no es un cambio: enseñarlo sería ruido entre lo que sí
      // cambió, que es lo único que se viene a mirar.
      if (valorAntes === valorDespues) {
        continue;
      }
      salida.push({
        campo: NOMBRES_DE_CAMPO[clave] ?? clave.replace(/_/g, ' '),
        antes: valorAntes,
        despues: valorDespues,
      });
    }
    return salida;
  }

  private comoTexto(valor: unknown): string | null {
    if (valor === null || valor === undefined) {
      return null;
    }
    if (typeof valor === 'boolean') {
      return valor ? 'sí' : 'no';
    }
    if (typeof valor === 'object') {
      // Un objeto anidado no se puede comparar campo a campo sin inventar
      // reglas; se enseña compacto y al menos se ve qué había.
      return JSON.stringify(valor);
    }
    return String(valor);
  }

  protected claseAccion(accion: string): string {
    if (accion === 'anular' || accion === 'eliminar') {
      return 'badge-danger';
    }
    if (accion === 'autorizar' || accion === 'impersonar') {
      return 'badge-warning';
    }
    if (accion === 'crear') {
      return 'badge-success';
    }
    return 'badge-neutral';
  }

  protected iniciales(nombre: string | null): string {
    const partes = (nombre ?? '').trim().split(/\s+/).filter(Boolean);
    if (partes.length === 0) {
      return '—';
    }
    return (partes[0][0] + (partes.length > 1 ? partes[partes.length - 1][0] : '')).toUpperCase();
  }

  protected cuando(iso: string): string {
    return new Date(iso).toLocaleString('es-CO', {
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
    });
  }
}
