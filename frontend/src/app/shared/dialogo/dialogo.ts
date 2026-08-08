import {
  AfterViewChecked,
  Component,
  ElementRef,
  HostListener,
  ViewChild,
  effect,
  inject,
} from '@angular/core';

import { DialogoService } from './dialogo.service';

/**
 * Dibuja el diálogo que pida `DialogoService`. Se monta UNA vez, en la raíz.
 *
 * En la raíz y no en cada marco porque el login, el gimnasio y el panel del
 * proveedor son layouts distintos y los tres necesitan poder preguntar.
 */
@Component({
  selector: 'app-dialogo',
  imports: [],
  templateUrl: './dialogo.html',
})
export class Dialogo implements AfterViewChecked {
  private readonly dialogo = inject(DialogoService);

  protected readonly peticion = this.dialogo.peticion;

  @ViewChild('botonPrincipal') private botonPrincipal?: ElementRef<HTMLButtonElement>;

  /** A dónde devolver el foco al cerrar: donde estaba antes de abrir. */
  private focoAnterior: HTMLElement | null = null;
  private yaEnfocado = false;

  constructor() {
    effect(() => {
      if (this.peticion()) {
        this.focoAnterior = document.activeElement as HTMLElement | null;
        this.yaEnfocado = false;
      } else {
        // Devolver el foco importa: sin esto, tras cerrar con el teclado, el
        // foco vuelve al principio de la página y hay que recorrerla entera
        // para seguir donde se estaba.
        this.focoAnterior?.focus?.();
        this.focoAnterior = null;
      }
    });
  }

  ngAfterViewChecked(): void {
    // Se enfoca el botón de acción al abrir, para poder responder con Enter.
    if (this.peticion() && !this.yaEnfocado && this.botonPrincipal) {
      this.botonPrincipal.nativeElement.focus();
      this.yaEnfocado = true;
    }
  }

  @HostListener('document:keydown.escape')
  protected alPulsarEscape(): void {
    // Escape siempre CANCELA, nunca confirma: es la salida segura, y en un
    // diálogo de borrado esa diferencia lo es todo.
    if (this.peticion()) {
      this.dialogo.responder(false);
    }
  }

  protected aceptar(): void {
    this.dialogo.responder(true);
  }

  protected cancelar(): void {
    this.dialogo.responder(false);
  }
}
