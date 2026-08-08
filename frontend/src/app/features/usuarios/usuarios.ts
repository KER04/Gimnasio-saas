import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, inject, signal } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { Observable, forkJoin } from 'rxjs';

import { AuthService } from '../../core/services/auth.service';
import { SedesService } from '../../core/services/sedes.service';
import { UsuariosService } from '../../core/services/usuarios.service';
import { SedeOrganizacion } from '../../core/models/sede.model';
import { FiltroEstado, FiltroEstadoControl } from '../../shared/filtro-estado/filtro-estado';
import {
  RolGimnasio,
  UsuarioConPassword,
  UsuarioGimnasio,
} from '../../core/models/usuario.model';
import { DialogoService } from '../../shared/dialogo/dialogo.service';
import { aplicarErrores } from '../../core/utils/errores-formulario';

type ErroresDeCampo = Record<string, string | string[]>;

/**
 * Personal del gimnasio.
 *
 * Un usuario no se borra nunca: sus ventas, cobros y movimientos de
 * inventario lo protegen en la base de datos, y un recibo tiene que poder
 * decir quién lo hizo aunque esa persona ya no trabaje allí. Aquí se da de
 * baja, que le quita el acceso y conserva el histórico.
 */
@Component({
  selector: 'app-usuarios',
  imports: [ReactiveFormsModule, FiltroEstadoControl],
  templateUrl: './usuarios.html',
})
export class UsuariosGestion {
  private readonly usuariosService = inject(UsuariosService);
  private readonly dialogo = inject(DialogoService);
  private readonly sedesService = inject(SedesService);
  private readonly authService = inject(AuthService);
  private readonly fb = inject(FormBuilder);

  protected readonly usuarios = signal<UsuarioGimnasio[]>([]);
  protected readonly roles = signal<RolGimnasio[]>([]);
  protected readonly sedes = signal<SedeOrganizacion[]>([]);
  protected readonly cargando = signal(true);
  protected readonly error = signal<string | null>(null);
  /** Se traen SIEMPRE todos y se filtra en memoria: la plantilla de un
   * gimnasio es pequeña y cambiar de filtro no necesita otra petición. */
  protected readonly filtro = signal<FiltroEstado>('activos');

  protected readonly usuariosVisibles = computed(() => {
    const filtro = this.filtro();
    return this.usuarios().filter(
      (u) => filtro === 'todos' || (filtro === 'activos') === u.activo,
    );
  });

  /** Quién soy: la pantalla no ofrece acciones que el backend va a rechazar
   * por ser sobre uno mismo (desactivarse, cambiarse el rol). */
  protected readonly miId = computed(() => this.authService.sesion()?.id ?? null);

  protected readonly panelAbierto = signal(false);
  protected readonly usuarioEditando = signal<UsuarioGimnasio | null>(null);
  protected readonly guardando = signal(false);
  protected readonly erroresCampo = signal<ErroresDeCampo>({});

  /** Credencial recién generada, del alta o de un restablecimiento. Se
   * enseña una vez y no vuelve. */
  protected readonly credencial = signal<UsuarioConPassword | null>(null);
  protected readonly copiado = signal(false);
  protected readonly ocupadoId = signal<number | null>(null);

  protected readonly formulario = this.fb.nonNullable.group({
    nombre: ['', [Validators.required]],
    correo: ['', [Validators.required, Validators.email]],
    telefono: [''],
    rol: this.fb.nonNullable.control<number | ''>('', [Validators.required]),
    sedes: this.fb.nonNullable.control<number[]>([]),
  });

  constructor() {
    this.cargar();
  }

  protected cargar(): void {
    this.cargando.set(true);
    forkJoin({
      usuarios: this.usuariosService.listar(true),
      roles: this.usuariosService.listarRoles(),
      sedes: this.sedesService.listar(),
    }).subscribe({
      next: ({ usuarios, roles, sedes }) => {
        this.usuarios.set(usuarios);
        this.roles.set(roles);
        this.sedes.set(sedes);
        this.cargando.set(false);
      },
      error: () => {
        this.cargando.set(false);
        this.error.set('No se pudieron cargar los usuarios.');
      },
    });
  }

  // --- Alta y edición --------------------------------------------------

  protected abrirAlta(): void {
    this.usuarioEditando.set(null);
    this.erroresCampo.set({});
    this.credencial.set(null);
    this.formulario.reset({ rol: '', sedes: [] });
    this.formulario.controls.correo.enable();
    this.panelAbierto.set(true);
  }

  protected abrirEdicion(usuario: UsuarioGimnasio): void {
    this.usuarioEditando.set(usuario);
    this.erroresCampo.set({});
    this.credencial.set(null);
    this.formulario.reset({
      nombre: usuario.nombre,
      correo: usuario.correo,
      telefono: usuario.telefono ?? '',
      rol: usuario.rol,
      sedes: usuario.sedes.map((s) => s.id),
    });
    // El correo es la credencial de acceso: no se edita.
    this.formulario.controls.correo.disable();
    this.panelAbierto.set(true);
  }

  protected cerrarPanel(): void {
    this.panelAbierto.set(false);
    this.usuarioEditando.set(null);
    this.erroresCampo.set({});
  }

  protected alternarSede(sedeId: number): void {
    const control = this.formulario.controls.sedes;
    const actuales = control.value;
    control.setValue(
      actuales.includes(sedeId)
        ? actuales.filter((id) => id !== sedeId)
        : [...actuales, sedeId],
    );
  }

  protected tieneSede(sedeId: number): boolean {
    return this.formulario.controls.sedes.value.includes(sedeId);
  }

  protected todasLasSedes(): boolean {
    const sedes = this.sedes();
    return sedes.length > 0 && this.formulario.controls.sedes.value.length === sedes.length;
  }

  protected alternarTodasLasSedes(): void {
    this.formulario.controls.sedes.setValue(
      this.todasLasSedes() ? [] : this.sedes().map((s) => s.id),
    );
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

    const v = this.formulario.getRawValue();
    const editando = this.usuarioEditando();

    if (editando) {
      this.usuariosService
        .actualizar(editando.id, {
          nombre: v.nombre.trim(),
          telefono: v.telefono.trim() || null,
          rol: v.rol as number,
          sedes: v.sedes,
        })
        .subscribe({
          next: () => {
            this.guardando.set(false);
            this.cerrarPanel();
            this.cargar();
          },
          error: (error: unknown) => this.fallo(error),
        });
      return;
    }

    this.usuariosService
      .crear({
        nombre: v.nombre.trim(),
        correo: v.correo.trim().toLowerCase(),
        telefono: v.telefono.trim() || undefined,
        rol: v.rol as number,
        sedes: v.sedes,
      })
      .subscribe({
        next: (creado) => {
          this.guardando.set(false);
          this.cerrarPanel();
          // La contraseña solo existe aquí: la pantalla se queda
          // enseñándola en vez de volver al listado sin más.
          this.credencial.set(creado);
          this.cargar();
        },
        error: (error: unknown) => this.fallo(error),
      });
  }

  private fallo(error: unknown): void {
    this.guardando.set(false);
    aplicarErrores(error, this.erroresCampo, this.error);
  }

  protected erroresDe(campo: string): string[] {
    const valor = this.erroresCampo()[campo];
    if (valor === undefined) {
      return [];
    }
    return Array.isArray(valor) ? valor : [valor];
  }

  // --- Acciones sobre la fila ------------------------------------------

  protected async desactivar(usuario: UsuarioGimnasio): Promise<void> {
    const seguro = await this.dialogo.confirmar({
      titulo: `¿Quitarle el acceso a ${usuario.nombre}?`,
      mensaje: 'Sus ventas y cobros anteriores se conservan intactos.',
      confirmar: 'Quitar acceso',
      peligro: true,
    });
    if (!seguro) {
      return;
    }
    this.ejecutar(usuario, this.usuariosService.desactivar(usuario.id));
  }

  protected activar(usuario: UsuarioGimnasio): void {
    this.ejecutar(usuario, this.usuariosService.activar(usuario.id));
  }

  protected async restablecer(usuario: UsuarioGimnasio): Promise<void> {
    const seguro = await this.dialogo.confirmar({
      titulo: `¿Generar una contraseña nueva para ${usuario.nombre}?`,
      mensaje: 'La actual dejará de servir y se cerrarán sus sesiones abiertas.',
      confirmar: 'Generar contraseña',
      peligro: true,
    });
    if (!seguro) {
      return;
    }
    this.ocupadoId.set(usuario.id);
    this.error.set(null);
    this.usuariosService.restablecerPassword(usuario.id).subscribe({
      next: (resultado) => {
        this.ocupadoId.set(null);
        this.credencial.set(resultado);
      },
      error: (error: unknown) => {
        this.ocupadoId.set(null);
        this.error.set(this.mensaje(error, 'No se pudo restablecer la contraseña.'));
      },
    });
  }

  private ejecutar(usuario: UsuarioGimnasio, peticion$: Observable<UsuarioGimnasio>): void {
    this.ocupadoId.set(usuario.id);
    this.error.set(null);
    peticion$.subscribe({
      next: () => {
        this.ocupadoId.set(null);
        this.cargar();
      },
      error: (error: unknown) => {
        this.ocupadoId.set(null);
        this.error.set(this.mensaje(error, 'No se pudo completar la acción.'));
      },
    });
  }

  private mensaje(error: unknown, porDefecto: string): string {
    if (error instanceof HttpErrorResponse && error.error && typeof error.error === 'object') {
      const cuerpo = error.error as Record<string, unknown>;
      for (const valor of Object.values(cuerpo)) {
        if (typeof valor === 'string') {
          return valor;
        }
        if (Array.isArray(valor) && typeof valor[0] === 'string') {
          return valor[0];
        }
      }
    }
    return porDefecto;
  }

  // --- Credencial ------------------------------------------------------

  protected copiar(credencial: UsuarioConPassword): void {
    const texto = [
      `Usuario: ${credencial.correo}`,
      `Contraseña: ${credencial.password}`,
    ].join('\n');

    navigator.clipboard?.writeText(texto).then(
      () => {
        this.copiado.set(true);
        setTimeout(() => this.copiado.set(false), 2000);
      },
      () => this.error.set('No se pudo copiar. Anota la contraseña manualmente.'),
    );
  }

  protected descartarCredencial(): void {
    this.credencial.set(null);
  }

  protected esUnoMismo(usuario: UsuarioGimnasio): boolean {
    return usuario.id === this.miId();
  }

  protected sedesTexto(usuario: UsuarioGimnasio): string {
    if (usuario.sedes.length === 0) {
      return 'Sin sede asignada';
    }
    return usuario.sedes.map((s) => s.nombre).join(', ');
  }

  /**
   * Cuándo entró por última vez, en lenguaje llano.
   *
   * Se dice "hoy" y "ayer" en vez de la fecha porque la pregunta real que
   * responde esta columna es "¿esta persona sigue trabajando aquí?", y para
   * eso lo que importa es hace cuánto, no el día exacto. La fecha completa
   * aparece a partir de la semana, cuando ya sí se quiere saber.
   */
  protected ultimoAcceso(valor: string | null): string {
    if (!valor) {
      return 'Nunca ha entrado';
    }
    const fecha = new Date(valor);
    if (Number.isNaN(fecha.getTime())) {
      return valor;
    }

    const hora = fecha.toLocaleTimeString('es-CO', { hour: '2-digit', minute: '2-digit' });
    // Se comparan los DÍAS del calendario, no las horas transcurridas: a las
    // 00:30 de hoy, algo de las 23:00 de anoche fue "ayer", no "hace 1 hora".
    const dias = this.diasDeDiferencia(fecha, new Date());

    if (dias === 0) {
      return `Hoy a las ${hora}`;
    }
    if (dias === 1) {
      return `Ayer a las ${hora}`;
    }
    if (dias < 7) {
      return `Hace ${dias} días`;
    }
    return fecha.toLocaleDateString('es-CO', { day: 'numeric', month: 'short', year: 'numeric' });
  }

  private diasDeDiferencia(desde: Date, hasta: Date): number {
    const a = new Date(desde.getFullYear(), desde.getMonth(), desde.getDate());
    const b = new Date(hasta.getFullYear(), hasta.getMonth(), hasta.getDate());
    return Math.round((b.getTime() - a.getTime()) / 86_400_000);
  }

  /** Iniciales para el avatar. Dos como mucho: con tres deja de leerse. */
  protected iniciales(nombre: string): string {
    return nombre
      .trim()
      .split(/\s+/)
      .slice(0, 2)
      .map((parte) => parte[0]?.toUpperCase() ?? '')
      .join('');
  }
}
