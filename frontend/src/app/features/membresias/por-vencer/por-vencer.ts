import { Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';

import { MembresiaPorVencer } from '../../../core/models/membresia.model';
import { MembresiasService } from '../../../core/services/membresias.service';

type Filtro = 'todas' | 'por_vencer' | 'vencidas';

/**
 * Lista completa del tablero de vencimientos: a lo que lleva "Ver todas" del
 * panel de inicio. El servidor ya las entrega ordenadas por cercanía a hoy
 * (las que llevan meses vencidas, al final), así que aquí solo se filtra.
 */
@Component({
  selector: 'app-membresias-por-vencer',
  imports: [RouterLink],
  template: `
    <div class="flex flex-col gap-5">
      <div class="rounded-xl bg-primary px-5 py-5 sm:px-6">
        <h1 class="text-headline-lg-mobile sm:text-headline-lg text-on-primary">Membresías por vencer</h1>
        <p class="mt-1 text-body-md text-primary-fixed">
          Vencimientos próximos y vencidas, de las más recientes a las más antiguas.
        </p>
      </div>

      @if (error()) {
        <p class="rounded-[10px] bg-danger-bg text-danger-text text-sm px-3 py-2">{{ error() }}</p>
      }

      <div class="card-base px-4 py-2.5 flex flex-wrap items-center justify-between gap-3">
        <p class="text-sm text-on-surface-variant">
          {{ visibles().length }} {{ visibles().length === 1 ? 'membresía' : 'membresías' }}
        </p>
        <div class="flex gap-2" role="group" aria-label="Filtrar vencimientos">
          @for (op of opciones; track op.valor) {
            <button type="button"
                    class="rounded-full px-3 py-1 text-xs font-medium transition-colors"
                    [class]="filtro() === op.valor
                      ? 'bg-primary text-on-primary'
                      : 'bg-surface-container-high text-on-surface-variant hover:bg-surface-container-highest'"
                    (click)="filtro.set(op.valor)">{{ op.etiqueta }}</button>
          }
        </div>
      </div>

      <div class="card-base overflow-hidden">
        @if (cargando()) {
          <p class="p-8 text-center text-sm text-on-surface-variant">Cargando…</p>
        } @else if (visibles().length === 0) {
          <p class="p-8 text-center text-sm text-on-surface-variant">No hay membresías en esta lista.</p>
        } @else {
          <ul class="p-2 flex flex-col gap-1">
            @for (m of visibles(); track m.id) {
              <li>
                <a [routerLink]="['/clientes', m.cliente_id]"
                   class="flex items-center gap-3 rounded-lg px-3 py-2.5 transition-colors hover:bg-secondary-container/30">
                  <span class="flex items-center justify-center size-9 shrink-0 rounded-full
                               bg-surface-container-high text-xs font-semibold text-on-surface-variant"
                        aria-hidden="true">{{ iniciales(m.cliente_nombre) }}</span>
                  <span class="min-w-0 flex-1">
                    <span class="block truncate text-sm font-medium text-on-surface">{{ m.cliente_nombre }}</span>
                    <span class="block truncate text-xs text-on-surface-variant">
                      {{ m.plan_nombre }} · {{ m.cliente_telefono ?? 'sin teléfono' }}
                    </span>
                  </span>
                  <span [class]="m.dias_restantes <= 0 ? 'badge-danger' : 'badge-warning'">
                    {{ texto(m.dias_restantes) }}
                  </span>
                </a>
              </li>
            }
          </ul>
        }
      </div>
    </div>
  `,
})
export class MembresiasPorVencer {
  private readonly membresiasService = inject(MembresiasService);

  protected readonly opciones: { valor: Filtro; etiqueta: string }[] = [
    { valor: 'todas', etiqueta: 'Todas' },
    { valor: 'por_vencer', etiqueta: 'Por vencer' },
    { valor: 'vencidas', etiqueta: 'Vencidas' },
  ];

  protected readonly filtro = signal<Filtro>('todas');
  protected readonly filas = signal<MembresiaPorVencer[]>([]);
  protected readonly cargando = signal(true);
  protected readonly error = signal<string | null>(null);

  protected readonly visibles = computed(() => {
    switch (this.filtro()) {
      case 'por_vencer':
        return this.filas().filter((m) => m.dias_restantes >= 0);
      case 'vencidas':
        return this.filas().filter((m) => m.dias_restantes < 0);
      default:
        return this.filas();
    }
  });

  constructor() {
    this.membresiasService.porVencer().subscribe({
      next: (filas) => {
        this.filas.set(filas);
        this.cargando.set(false);
      },
      error: () => {
        this.error.set('No se pudo cargar la lista de vencimientos.');
        this.cargando.set(false);
      },
    });
  }

  protected texto(dias: number): string {
    if (dias < 0) {
      const vencidos = Math.abs(dias);
      return vencidos === 1 ? 'venció ayer' : `venció hace ${vencidos} días`;
    }
    if (dias === 0) {
      return 'vence hoy';
    }
    return dias === 1 ? 'vence mañana' : `vence en ${dias} días`;
  }

  protected iniciales(nombre: string | null | undefined): string {
    const partes = (nombre ?? '').trim().split(/\s+/).filter(Boolean);
    if (partes.length === 0) {
      return '—';
    }
    const segunda = partes.length > 1 ? partes[partes.length - 1][0] : '';
    return (partes[0][0] + segunda).toUpperCase();
  }
}
