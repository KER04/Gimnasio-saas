import { environment } from '../../../environments/environment';
import { enlaceDelGimnasio, hostDelGimnasio } from './enlace-gimnasio.util';

describe('enlace del gimnasio', () => {
  const base = environment.dominioBase;

  it('arma el host a partir del subdominio', () => {
    expect(hostDelGimnasio('powerfit')).toBe(`powerfit.${base}`);
  });

  it('normaliza lo que le llega', () => {
    // El subdominio se guarda en minúsculas, pero el enlace no puede
    // depender de que quien lo llame se acuerde.
    expect(hostDelGimnasio('  PowerFit  ')).toBe(`powerfit.${base}`);
  });

  it('con protocolo, listo para abrir', () => {
    expect(enlaceDelGimnasio('powerfit', 'https:')).toBe(`https://powerfit.${base}`);
  });

  it('en desarrollo hereda el http de la página', () => {
    // Fijar `https://` a mano dejaría el enlace roto en local, donde el panel
    // se sirve por HTTP.
    expect(enlaceDelGimnasio('powerfit', 'http:')).toBe(`http://powerfit.${base}`);
  });

  it('sin subdominio no inventa un enlace', () => {
    // Devolver `.trainessfit.com` sería peor que no devolver nada: parece un
    // enlace, se puede pulsar y no lleva a ninguna parte.
    expect(hostDelGimnasio('')).toBe('');
    expect(hostDelGimnasio('   ')).toBe('');
    expect(enlaceDelGimnasio('', 'https:')).toBe('');
  });
});
