import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, inject, signal } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';

import { BiometriaService, Lector } from '../../core/services/biometria.service';
import { SedesService } from '../../core/services/sedes.service';
import { SedeOrganizacion } from '../../core/models/sede.model';
import { FiltroEstado, FiltroEstadoControl } from '../../shared/filtro-estado/filtro-estado';
import { mensajesDeError, primerMensajeDeError } from '../../core/utils/errores.util';

/**
 * Lectores de huella instalados (RF-15).
 *
 * ## Qué se está registrando aquí, en realidad
 *
 * No el aparato: el PC del mostrador donde está enchufado. Lo que se
 * entrega al registrarlo es un token, y ese token es lo que el programa de
 * ese equipo usa para descargar las huellas de sus socios y reportar quién
 * entró.
 *
 * ## El token se enseña una sola vez
 *
 * Igual que una contraseña: de la base solo sale su hash. Si se pierde no se
 * puede consultar, hay que generar uno nuevo — y hacerlo deja fuera al
 * equipo que tenía el anterior hasta que se le ponga el nuevo. Por eso el
 * token aparece en un panel que hay que cerrar a mano: para que nadie lo
 * pierda de vista por navegar sin querer.
 */
@Component({
  selector: 'app-lectores',
  imports: [ReactiveFormsModule, FiltroEstadoControl],
  templateUrl: './lectores.html',
})
export class Lectores {
  private readonly biometria = inject(BiometriaService);
  private readonly sedesService = inject(SedesService);
  private readonly fb = inject(FormBuilder);

  protected readonly lectores = signal<Lector[]>([]);
  protected readonly sedes = signal<SedeOrganizacion[]>([]);
  protected readonly filtro = signal<FiltroEstado>('activos');

  protected readonly lectoresVisibles = computed(() => {
    const filtro = this.filtro();
    return this.lectores().filter(
      (l) => filtro === 'todos' || (filtro === 'activos') === l.activo,
    );
  });

  protected readonly cargando = signal(true);
  protected readonly error = signal<string | null>(null);
  protected readonly aviso = signal<string | null>(null);

  protected readonly panelAbierto = signal(false);
  protected readonly editando = signal<Lector | null>(null);
  protected readonly guardando = signal(false);
  protected readonly erroresCampo = signal<Record<string, string[]>>({});
  protected readonly ocupadoId = signal<number | null>(null);

  /** El token recién entregado, junto al lector al que pertenece. Se guarda
   * en memoria y nunca se vuelve a pedir al servidor: no se puede. */
  protected readonly tokenEntregado = signal<{ lector: string; token: string } | null>(null);
  protected readonly tokenCopiado = signal(false);
  protected readonly confirmandoRegeneracion = signal<Lector | null>(null);

  protected readonly formulario = this.fb.nonNullable.group({
    nombre: ['', [Validators.required]],
    identificador: ['', [Validators.required]],
    sede: [0, [Validators.required, Validators.min(1)]],
  });

  constructor() {
    this.cargar();
  }

  protected cargar(): void {
    this.cargando.set(true);
    this.biometria.listarLectores().subscribe({
      next: (lectores) => {
        this.lectores.set(lectores);
        this.cargando.set(false);
      },
      error: () => {
        this.cargando.set(false);
        this.error.set('No se pudieron cargar los lectores.');
      },
    });
    this.sedesService.listar().subscribe({
      next: (sedes) => this.sedes.set(sedes),
      error: () => this.error.set('No se pudieron cargar las sedes.'),
    });
  }

  protected abrirAlta(): void {
    this.editando.set(null);
    this.erroresCampo.set({});
    this.formulario.reset({ sede: this.sedes()[0]?.id ?? 0 });
    this.panelAbierto.set(true);
  }

  protected abrirEdicion(lector: Lector): void {
    this.editando.set(lector);
    this.erroresCampo.set({});
    this.formulario.reset({
      nombre: lector.nombre,
      identificador: lector.identificador,
      sede: lector.sede,
    });
    this.panelAbierto.set(true);
  }

  protected cerrarPanel(): void {
    this.panelAbierto.set(false);
    this.editando.set(null);
    this.erroresCampo.set({});
  }

  protected erroresDe(campo: string): string[] {
    return this.erroresCampo()[campo] ?? [];
  }

  protected guardar(): void {
    if (this.guardando()) {
      return;
    }
    this.formulario.markAllAsTouched();
    if (this.formulario.invalid) {
      return;
    }

    this.guardando.set(true);
    this.erroresCampo.set({});
    this.error.set(null);
    this.aviso.set(null);

    const v = this.formulario.getRawValue();
    const datos = {
      nombre: v.nombre.trim(),
      identificador: v.identificador.trim(),
      sede: Number(v.sede),
    };

    const enEdicion = this.editando();
    const fallo = (respuesta: HttpErrorResponse) => {
      this.guardando.set(false);
      this.aplicarErrores(respuesta);
    };
    const listo = () => {
      this.guardando.set(false);
      this.cerrarPanel();
      this.cargar();
    };

    // Las dos ramas van por separado y no por un observable común: solo el
    // alta devuelve token, y unirlas obligaría a comprobar en tiempo de
    // ejecución algo que ya se sabe aquí.
    if (enEdicion) {
      this.biometria.actualizarLector(enEdicion.id, datos).subscribe({
        next: () => listo(),
        error: fallo,
      });
      return;
    }

    this.biometria.crearLector(datos).subscribe({
      next: (lector) => {
        listo();
        this.tokenCopiado.set(false);
        this.tokenEntregado.set({ lector: lector.nombre, token: lector.token });
      },
      error: fallo,
    });
  }

  private aplicarErrores(respuesta: HttpErrorResponse): void {
    const cuerpo = respuesta.error;
    if (cuerpo && typeof cuerpo === 'object' && !Array.isArray(cuerpo)) {
      const porCampo: Record<string, string[]> = {};
      for (const [campo, valor] of Object.entries(cuerpo as Record<string, unknown>)) {
        if (campo === 'detail') {
          continue;
        }
        porCampo[campo] = mensajesDeError(valor);
      }
      this.erroresCampo.set(porCampo);
    }
    this.error.set(primerMensajeDeError(cuerpo) ?? 'No se pudo guardar el lector.');
  }

  // --- Token ---

  protected pedirRegeneracion(lector: Lector): void {
    this.confirmandoRegeneracion.set(lector);
  }

  protected cancelarRegeneracion(): void {
    this.confirmandoRegeneracion.set(null);
  }

  protected confirmarRegeneracion(): void {
    const lector = this.confirmandoRegeneracion();
    if (!lector || this.ocupadoId() !== null) {
      return;
    }
    this.ocupadoId.set(lector.id);
    this.error.set(null);

    this.biometria.regenerarToken(lector.id).subscribe({
      next: (actualizado) => {
        this.ocupadoId.set(null);
        this.confirmandoRegeneracion.set(null);
        this.tokenCopiado.set(false);
        this.tokenEntregado.set({ lector: actualizado.nombre, token: actualizado.token });
      },
      error: () => {
        this.ocupadoId.set(null);
        this.confirmandoRegeneracion.set(null);
        this.error.set('No se pudo generar un token nuevo.');
      },
    });
  }

  protected copiarToken(): void {
    const entregado = this.tokenEntregado();
    if (!entregado) {
      return;
    }
    navigator.clipboard.writeText(entregado.token).then(
      () => this.tokenCopiado.set(true),
      // Sin portapapeles (contexto no seguro, permiso denegado) el token
      // sigue visible en pantalla para copiarlo a mano: no se pierde nada.
      () => this.tokenCopiado.set(false),
    );
  }

  protected cerrarToken(): void {
    this.tokenEntregado.set(null);
    this.tokenCopiado.set(false);
  }

  // --- Baja y alta ---

  protected desactivar(lector: Lector): void {
    if (this.ocupadoId() !== null) {
      return;
    }
    this.ocupadoId.set(lector.id);
    this.error.set(null);

    this.biometria.desactivarLector(lector.id).subscribe({
      next: () => {
        this.ocupadoId.set(null);
        this.aviso.set(`"${lector.nombre}" quedó fuera de servicio: su token ya no sirve.`);
        this.cargar();
      },
      error: () => {
        this.ocupadoId.set(null);
        this.error.set('No se pudo dar de baja el lector.');
      },
    });
  }

  protected reactivar(lector: Lector): void {
    if (this.ocupadoId() !== null) {
      return;
    }
    this.ocupadoId.set(lector.id);
    this.error.set(null);

    this.biometria.reactivarLector(lector.id).subscribe({
      next: () => {
        this.ocupadoId.set(null);
        this.aviso.set(
          `"${lector.nombre}" volvió al servicio con el token que ya tenía. Si lo perdiste, genera uno nuevo.`,
        );
        this.cargar();
      },
      error: () => {
        this.ocupadoId.set(null);
        this.error.set('No se pudo reactivar el lector.');
      },
    });
  }

  protected descartarAviso(): void {
    this.aviso.set(null);
  }

  protected sincronizacion(lector: Lector): string {
    if (!lector.ultima_sincronizacion) {
      return 'Nunca se ha conectado';
    }
    return new Date(lector.ultima_sincronizacion).toLocaleString('es-CO', {
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
    });
  }
}
