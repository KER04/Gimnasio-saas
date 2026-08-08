import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, inject, input, signal } from '@angular/core';

import { AuthService } from '../../../core/services/auth.service';
import {
  BiometriaService,
  DEDOS,
  DedoHuella,
  Huella,
} from '../../../core/services/biometria.service';
import {
  ErrorLectorLocal,
  EstadoLectorLocal,
  LectorLocalService,
} from '../../../core/services/lector-local.service';
import { primerMensajeDeError } from '../../../core/utils/errores.util';

/**
 * Huellas de un cliente, dentro de su ficha (RF-15).
 *
 * ## Las tres cosas que tienen que pasar en orden
 *
 * 1. El socio autoriza. Sin eso no se captura nada: la huella es un dato
 *    sensible y la Ley 1581 exige autorización expresa, aparte de la del
 *    tratamiento general. Y se puede retirar, lo que BORRA lo enrolado.
 * 2. El agente del mostrador captura la huella. El navegador no puede: el
 *    lector es USB y se maneja con el SDK de ZKTeco.
 * 3. La plantilla se manda al servidor, que la cifra y la guarda.
 *
 * Este componente vive donde vive el socio —su ficha— y no en una pantalla
 * aparte: enrolar es algo que se hace mientras la persona está delante del
 * mostrador, con su ficha abierta, no una tarea de mantenimiento.
 */
@Component({
  selector: 'app-cliente-huellas',
  imports: [],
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

  protected readonly dedos = DEDOS;

  protected readonly puedeGestionar = computed(() =>
    this.authService.tienePermiso('clientes.biometria'),
  );

  protected readonly autorizada = signal<boolean | null>(null);
  protected readonly huellas = signal<Huella[]>([]);
  protected readonly cargando = signal(true);
  protected readonly error = signal<string | null>(null);
  protected readonly aviso = signal<string | null>(null);

  /** `null` mientras se pregunta, y también cuando en este equipo no hay
   * agente: no tener lector es lo normal en casi todos los equipos. */
  protected readonly estadoLector = signal<EstadoLectorLocal | null>(null);
  protected readonly comprobandoLector = signal(true);

  protected readonly capturando = signal(false);
  protected readonly guardando = signal(false);
  protected readonly eliminandoId = signal<number | null>(null);
  protected readonly cambiandoAutorizacion = signal(false);

  protected readonly confirmandoRetirada = signal(false);
  protected readonly dedoElegido = signal<DedoHuella>('indice_derecho');

  /** El SDK necesita tres lecturas del mismo dedo para armar la plantilla de
   * registro. Con una sola, el lector luego no lo reconoce bien. */
  protected readonly muestrasTomadas = signal(0);
  protected readonly muestrasNecesarias = signal(3);
  private seguimiento: ReturnType<typeof setInterval> | null = null;

  /** Un dedo ya enrolado se puede volver a capturar (sustituye al anterior),
   * pero conviene que se vea cuál está tomado para no repetir sin querer. */
  protected readonly dedosTomados = computed(
    () => new Set(this.huellas().map((h) => h.dedo)),
  );

  protected readonly puedeCapturar = computed(
    () =>
      this.puedeGestionar() &&
      this.autorizada() === true &&
      this.estadoLector()?.lector_conectado === true &&
      !this.capturando() &&
      !this.guardando(),
  );

  constructor() {
    this.comprobarLector();
  }

  ngOnInit(): void {
    this.autorizada.set(this.autorizacionInicial());
    this.cargarHuellas();
  }

  private comprobarLector(): void {
    this.comprobandoLector.set(true);
    this.lectorLocal.estado().subscribe((estado) => {
      this.estadoLector.set(estado);
      this.comprobandoLector.set(false);
    });
  }

  protected reintentarLector(): void {
    this.comprobarLector();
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

  // --- Captura y enrolamiento ---

  protected elegirDedo(dedo: DedoHuella): void {
    this.dedoElegido.set(dedo);
  }

  /**
   * Pide la huella al agente y, si llega, la manda al servidor.
   *
   * Son dos pasos y se distinguen en pantalla a propósito: si falla el
   * primero el problema está en el mostrador (el aparato, el dedo), y si
   * falla el segundo está en el servidor (la autorización, la calidad).
   * Mezclarlos dejaría al operario sin saber dónde mirar.
   */
  protected capturarYGuardar(): void {
    if (!this.puedeCapturar()) {
      return;
    }
    this.error.set(null);
    this.aviso.set(null);
    this.capturando.set(true);
    this.muestrasTomadas.set(0);
    this.seguirElProgreso();

    this.lectorLocal.capturar().subscribe({
      next: (captura) => {
        this.dejarDeSeguirElProgreso();
        this.capturando.set(false);
        this.guardar(captura.plantilla, captura.calidad);
      },
      error: (fallo: unknown) => {
        this.dejarDeSeguirElProgreso();
        this.capturando.set(false);
        this.error.set(
          fallo instanceof ErrorLectorLocal
            ? fallo.message
            : 'No se pudo leer la huella. Vuelve a intentarlo.',
        );
      },
    });
  }

  /**
   * Pregunta al agente cuántas muestras lleva, mientras `capturar()` espera.
   *
   * Sin esto la pantalla diría "pon el dedo" una vez y se quedaría muda
   * durante las otras dos, así que la gente deja el dedo apoyado esperando a
   * que pase algo — y apoyado no se toman tres muestras, se toma una.
   */
  private seguirElProgreso(): void {
    this.dejarDeSeguirElProgreso();
    this.seguimiento = setInterval(() => {
      this.lectorLocal.progreso().subscribe((progreso) => {
        if (progreso) {
          this.muestrasTomadas.set(progreso.paso);
          this.muestrasNecesarias.set(progreso.de);
        }
      });
    }, 400);
  }

  private dejarDeSeguirElProgreso(): void {
    if (this.seguimiento !== null) {
      clearInterval(this.seguimiento);
      this.seguimiento = null;
    }
  }

  ngOnDestroy(): void {
    // Salir de la ficha con una captura en curso dejaría el sondeo vivo para
    // siempre.
    this.dejarDeSeguirElProgreso();
  }

  private guardar(plantilla: string, calidad: number): void {
    this.guardando.set(true);
    this.biometria
      .enrolar(this.clienteId(), { dedo: this.dedoElegido(), plantilla, calidad })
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
