import { Component, computed, inject, signal } from '@angular/core';

import { AuthService } from '../../core/services/auth.service';

/** A partir de cuántos días se empieza a avisar. */
const DIAS_PARA_AVISAR = 7;

/** Cuándo deja de poder ignorarse. */
const DIAS_CRITICOS = 2;

/** Recuerda que hoy ya se cerró, para no repetirlo en cada navegación. */
const CLAVE_DESCARTADO = 'trainess_aviso_acceso_descartado';

/**
 * Aviso al gimnasio de que su acceso al sistema está por acabarse.
 *
 * ## Por qué hace falta
 *
 * El acceso caduca solo. Sin avisar, un gimnasio se encuentra un lunes a las
 * seis de la mañana con que nadie puede entrar y el lector de la puerta no
 * responde, sin ninguna explicación previa. Enterarse cuando ya no se puede
 * trabajar es la peor forma de enterarse.
 *
 * ## Se endurece según se acerca
 *
 * A una semana avisa y se puede cerrar por hoy. A dos días deja de poder
 * cerrarse: llegados ahí, taparlo no ayuda a nadie.
 */
@Component({
  selector: 'app-aviso-acceso',
  imports: [],
  templateUrl: './aviso-acceso.html',
})
export class AvisoAcceso {
  private readonly authService = inject(AuthService);

  protected readonly dias = this.authService.diasDeAcceso;

  private readonly descartadoHoy = signal(this.leerDescarte());

  /** Sin límite, o todavía lejos: no se dice nada. */
  private readonly enVentana = computed(() => {
    const dias = this.dias();
    return dias !== null && dias <= DIAS_PARA_AVISAR;
  });

  protected readonly esCritico = computed(() => {
    const dias = this.dias();
    return dias !== null && dias <= DIAS_CRITICOS;
  });

  protected readonly sePinta = computed(
    () => this.enVentana() && (this.esCritico() || !this.descartadoHoy()),
  );

  /** El plazo en palabras. "Quedan 0 días" no lo dice nadie. */
  protected readonly plazo = computed(() => {
    const dias = this.dias() ?? 0;
    if (dias <= 0) {
      return 'hoy';
    }
    return dias === 1 ? 'mañana' : `en ${dias} días`;
  });

  protected cerrar(): void {
    this.descartadoHoy.set(true);
    try {
      localStorage.setItem(CLAVE_DESCARTADO, this.hoy());
    } catch {
      // Modo incógnito: se queda cerrado solo en esta pestaña.
    }
  }

  /**
   * Descartar vale para HOY, no para siempre.
   *
   * Guardar un simple "ya lo cerró" haría que el aviso desapareciera para
   * siempre en el primer clic, justo cuando cada día que pasa lo hace más
   * urgente. Mañana quedará un día menos y tiene que volver a aparecer.
   */
  private leerDescarte(): boolean {
    try {
      return localStorage.getItem(CLAVE_DESCARTADO) === this.hoy();
    } catch {
      return false;
    }
  }

  private hoy(): string {
    return new Date().toISOString().slice(0, 10);
  }
}
