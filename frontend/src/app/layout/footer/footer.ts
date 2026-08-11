import { Component } from '@angular/core';

/** Pie discreto con la marca del producto.
 *
 * Antes llevaba el nombre del GIMNASIO y Trainess detrás. El copyright del
 * pie es del software, no del cliente que lo usa: el gimnasio ya tiene su
 * nombre encabezando el lateral, que es donde le corresponde. */
@Component({
  selector: 'app-footer',
  standalone: true,
  imports: [],
  templateUrl: './footer.html',
})
export class Footer {
  protected readonly anio = new Date().getFullYear();
}
