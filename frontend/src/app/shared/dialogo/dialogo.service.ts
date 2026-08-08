import { Injectable, signal } from '@angular/core';

export interface OpcionesConfirmacion {
  titulo: string;
  /** Detalle debajo del título. Aquí van las consecuencias. */
  mensaje?: string;
  /** Texto del botón que ejecuta la acción. Un verbo, no "Aceptar". */
  confirmar?: string;
  cancelar?: string;
  /**
   * La acción destruye algo. Pinta el botón en rojo.
   *
   * No es decoración: un "Aceptar" azul para borrar y otro para guardar se
   * pulsan con la misma ligereza, y solo uno de los dos se puede deshacer.
   */
  peligro?: boolean;
}

export interface OpcionesAviso {
  titulo: string;
  mensaje?: string;
  boton?: string;
}

interface PeticionDialogo {
  titulo: string;
  mensaje?: string;
  confirmar: string;
  /** `null` en un aviso: no hay nada que cancelar, solo enterarse. */
  cancelar: string | null;
  peligro: boolean;
  resolver: (aceptado: boolean) => void;
}

/**
 * Los diálogos de la aplicación, en lugar de los del navegador.
 *
 * ## Por qué no `confirm()` ni `alert()`
 *
 * Salían con el aspecto del navegador —"localhost:4200 dice"—, en inglés a
 * medias, sin relación con el resto de la interfaz y sin poder distinguir un
 * borrado de un guardado: el mismo "Aceptar" azul para las dos cosas, y solo
 * una de ellas se puede deshacer. Además bloquean el hilo del navegador
 * entero mientras están abiertos.
 *
 * ## Cómo se usa
 *
 * ```ts
 * if (await this.dialogo.confirmar({
 *   titulo: `¿Eliminar a "${cliente.nombre}"?`,
 *   mensaje: 'Su histórico de compras se conserva.',
 *   confirmar: 'Eliminar',
 *   peligro: true,
 * })) { ... }
 * ```
 *
 * El componente `Dialogo` está montado una sola vez en la raíz de la
 * aplicación, así que esto funciona igual desde el login, desde el gimnasio
 * y desde el panel del proveedor, que tienen marcos distintos.
 */
@Injectable({ providedIn: 'root' })
export class DialogoService {
  /** Lo que hay abierto ahora mismo, o `null`. Lo lee el componente. */
  readonly peticion = signal<PeticionDialogo | null>(null);

  confirmar(opciones: OpcionesConfirmacion): Promise<boolean> {
    return new Promise<boolean>((resolver) => {
      this.peticion.set({
        titulo: opciones.titulo,
        mensaje: opciones.mensaje,
        confirmar: opciones.confirmar ?? 'Aceptar',
        cancelar: opciones.cancelar ?? 'Cancelar',
        peligro: opciones.peligro ?? false,
        resolver,
      });
    });
  }

  /** Como `confirmar`, pero sin nada que decidir: solo enterarse. */
  avisar(opciones: OpcionesAviso): Promise<void> {
    return new Promise<void>((resolver) => {
      this.peticion.set({
        titulo: opciones.titulo,
        mensaje: opciones.mensaje,
        confirmar: opciones.boton ?? 'Entendido',
        cancelar: null,
        peligro: false,
        resolver: () => resolver(),
      });
    });
  }

  /** La llama el componente. Cerrar sin decidir cuenta como cancelar. */
  responder(aceptado: boolean): void {
    const abierta = this.peticion();
    if (!abierta) {
      return;
    }
    this.peticion.set(null);
    abierta.resolver(aceptado);
  }
}
