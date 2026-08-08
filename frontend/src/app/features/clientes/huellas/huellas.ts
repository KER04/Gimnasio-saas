import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, inject, input, signal } from '@angular/core';

import { AuthService } from '../../../core/services/auth.service';
import { BiometriaService, DedoHuella, Huella } from '../../../core/services/biometria.service';
import { LectorLocalService } from '../../../core/services/lector-local.service';
import { CapturaHuella, HuellaCapturada } from '../../../shared/captura-huella/captura-huella';
import { primerMensajeDeError } from '../../../core/utils/errores.util';

/**
 * Huellas de un cliente, dentro de su ficha (RF-15).
 *
 * ## Las tres cosas que tienen que pasar en orden
 *
 * 1. El socio autoriza. Sin eso no se captura nada: la huella es un dato
 *    sensible y la Ley 1581 exige autorización expresa, aparte de la del
 *    tratamiento general. Y se puede retirar, lo que BORRA lo enrolado.
 * 2. El agente del mostrador captura la huella (`CapturaHuella`). El
 *    navegador no puede: el lector es USB y se maneja con el SDK de ZKTeco.
 * 3. La plantilla se manda al servidor, que la cifra y la guarda.
 *
 * Este componente vive donde vive el socio —su ficha— y no en una pantalla
 * aparte: enrolar es algo que se hace mientras la persona está delante del
 * mostrador, con su ficha abierta, no una tarea de mantenimiento.
 */
@Component({
  selector: 'app-cliente-huellas',
  imports: [CapturaHuella],
  templateUrl: './huellas.html',
})
export class ClienteHuellas {
  private readonly biometria = inject(BiometriaService);
  private readonly lectorLocal = inject(LectorLocalService);
  private readonly authService = inject(AuthService);

  readonly clienteId = input.required<number>();
  /** Lo que dice la ficha al cargar. Se copia a una señal propia porque a
   * partir de aquí lo cambia esta pantalla, no la ficha. */
  readonly autorizacionInicial = input<boolean | null>(null);

  protected readonly puedeGestionar = computed(() =>
    this.authService.tienePermiso('clientes.biometria'),
  );

  protected readonly autorizada = signal<boolean | null>(null);
  protected readonly huellas = signal<Huella[]>([]);
  protected readonly cargando = signal(true);
  protected readonly error = signal<string | null>(null);
  protected readonly aviso = signal<string | null>(null);

  protected readonly guardando = signal(false);
  protected readonly eliminandoId = signal<number | null>(null);
  protected readonly cambiandoAutorizacion = signal(false);
  protected readonly confirmandoRetirada = signal(false);

  /** Un dedo ya enrolado se puede volver a capturar (sustituye al anterior),
   * pero conviene que se vea cuál está tomado para no repetir sin querer. */
  protected readonly dedosTomados = computed(
    () => new Set<DedoHuella>(this.huellas().map((h) => h.dedo)),
  );

  ngOnInit(): void {
    this.autorizada.set(this.autorizacionInicial());
    this.cargarHuellas();
  }

  private cargarHuellas(): void {
    if (!this.puedeGestionar()) {
      this.cargando.set(false);
      return;
    }
    this.cargando.set(true);
    this.biometria.listarHuellas(this.clienteId()).subscribe({
      next: (huellas) => {
        this.huellas.set(huellas);
        this.cargando.set(false);
      },
      error: () => {
        this.cargando.set(false);
        this.error.set('No se pudieron cargar las huellas de este cliente.');
      },
    });
  }

  // --- Autorización ---

  protected otorgarAutorizacion(): void {
    this.cambiarAutorizacion(true);
  }

  protected pedirRetirada(): void {
    this.confirmandoRetirada.set(true);
  }

  protected cancelarRetirada(): void {
    this.confirmandoRetirada.set(false);
  }

  protected confirmarRetirada(): void {
    this.cambiarAutorizacion(false);
  }

  private cambiarAutorizacion(otorgada: boolean): void {
    if (this.cambiandoAutorizacion()) {
      return;
    }
    this.cambiandoAutorizacion.set(true);
    this.error.set(null);
    this.aviso.set(null);

    this.biometria.fijarAutorizacion(this.clienteId(), otorgada).subscribe({
      next: (resultado) => {
        this.cambiandoAutorizacion.set(false);
        this.confirmandoRetirada.set(false);
        this.autorizada.set(resultado.otorgada);
        if (!resultado.otorgada) {
          this.huellas.set([]);
          this.aviso.set(
            resultado.huellas_eliminadas > 0
              ? `Autorización retirada. Se eliminaron ${resultado.huellas_eliminadas} huella(s).`
              : 'Autorización retirada.',
          );
          // El lector tiene que olvidarla ya, no dentro de quince minutos.
          this.lectorLocal.sincronizar().subscribe();
        } else {
          this.aviso.set('Autorización registrada. Ya se puede enrolar la huella.');
        }
      },
      error: (respuesta: HttpErrorResponse) => {
        this.cambiandoAutorizacion.set(false);
        this.confirmandoRetirada.set(false);
        this.error.set(
          primerMensajeDeError(respuesta.error) ?? 'No se pudo registrar la autorización.',
        );
      },
    });
  }

  // --- Guardar lo capturado ---

  protected guardar(captura: HuellaCapturada): void {
    this.error.set(null);
    this.aviso.set(null);
    this.guardando.set(true);

    this.biometria
      .enrolar(this.clienteId(), {
        dedo: captura.dedo,
        plantilla: captura.plantilla,
        calidad: captura.calidad,
      })
      .subscribe({
        next: (huella) => {
          this.guardando.set(false);
          // Sustituye si ese dedo ya estaba: el servidor hace lo mismo.
          this.huellas.set([
            ...this.huellas().filter((h) => h.dedo !== huella.dedo),
            huella,
          ]);
          this.aviso.set(`${huella.dedo_nombre} enrolado (calidad ${huella.calidad}).`);

          // Ahora que el servidor la guardó, el lector puede bajarla. Si no
          // se le avisa aquí, el socio no podría entrar por la puerta hasta
          // el siguiente ciclo —quince minutos—, todavía en el mostrador y
          // con el lector diciéndole que no lo reconoce.
          this.lectorLocal.sincronizar().subscribe();
        },
        error: (respuesta: HttpErrorResponse) => {
          this.guardando.set(false);
          this.error.set(
            primerMensajeDeError(respuesta.error) ?? 'No se pudo guardar la huella.',
          );
        },
      });
  }

  protected eliminar(huella: Huella): void {
    if (this.eliminandoId() !== null) {
      return;
    }
    this.eliminandoId.set(huella.id);
    this.error.set(null);
    this.aviso.set(null);

    this.biometria.eliminarHuella(this.clienteId(), huella.id).subscribe({
      next: () => {
        this.eliminandoId.set(null);
        this.huellas.set(this.huellas().filter((h) => h.id !== huella.id));
        this.aviso.set(`${huella.dedo_nombre} eliminado.`);
        this.lectorLocal.sincronizar().subscribe();
      },
      error: () => {
        this.eliminandoId.set(null);
        this.error.set('No se pudo eliminar la huella.');
      },
    });
  }

  protected calidadTexto(calidad: number): string {
    if (calidad >= 80) {
      return 'Muy buena';
    }
    if (calidad >= 60) {
      return 'Buena';
    }
    return 'Justa';
  }

  protected fechaCorta(iso: string): string {
    return new Date(iso).toLocaleDateString('es-CO', {
      day: '2-digit',
      month: 'short',
      year: 'numeric',
    });
  }
}
