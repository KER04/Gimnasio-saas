using Microsoft.Extensions.Logging;

namespace AgenteLector.Zk;

/// <summary>Cómo va un enrolamiento en curso, para enseñarlo en pantalla.</summary>
/// <param name="Paso">Muestras ya tomadas (0 a 3).</param>
/// <param name="De">Cuántas hacen falta.</param>
/// <param name="EnCurso">Hay alguien enrolando ahora mismo.</param>
public readonly record struct ProgresoCaptura(int Paso, int De, bool EnCurso);

/// <summary>
/// Reparte el lector entre las dos cosas que quieren usarlo.
///
/// <para>
/// El aparato es UNO y no se puede leer dos veces a la vez. En el mostrador
/// conviven dos usos: el bucle que vigila la puerta, dando vueltas todo el
/// día, y el enrolamiento, que aparece de vez en cuando cuando llega un socio
/// nuevo. Sin árbitro, el bucle de la puerta se comería las tres muestras del
/// enrolamiento —las leería él, las daría por no reconocidas y las tiraría—
/// y enrolar sería imposible en el equipo de la puerta, que es justo donde
/// está el lector.
/// </para>
///
/// <para>
/// La regla: el enrolamiento tiene prioridad y la puerta cede. Durante los
/// segundos que dura, el lector no deja pasar a nadie; es un intercambio
/// aceptable porque enrolar se hace con el operario delante y dura poco,
/// mientras que perder una captura de enrolamiento obliga a empezar de cero
/// con el socio esperando.
/// </para>
/// </summary>
public sealed class TurnoDelLector : IDisposable
{
    /// <summary>
    /// Tres muestras del mismo dedo. Es lo que pide el SDK para construir una
    /// plantilla de REGISTRO: con una sola se recoge solo la parte del dedo
    /// que tocó el sensor esa vez, y el socio acaba peleándose con el lector
    /// cada mañana.
    /// </summary>
    public const int MuestrasPorEnrolamiento = 3;

    private readonly ILectorHuella _lector;
    private readonly ILogger<TurnoDelLector> _log;
    private readonly SemaphoreSlim _cerrojo = new(1, 1);

    private volatile bool _enrolamientoPedido;
    private volatile int _paso;

    public TurnoDelLector(ILectorHuella lector, ILogger<TurnoDelLector> log)
    {
        _lector = lector;
        _log = log;
    }

    public ILectorHuella Lector => _lector;

    public ProgresoCaptura Progreso => new(_paso, MuestrasPorEnrolamiento, _enrolamientoPedido);

    /// <summary>
    /// Un intento de lectura para el bucle de la puerta. Devuelve
    /// <c>null</c> —sin esperar— si hay un enrolamiento en marcha: la puerta
    /// cede y volverá a intentarlo en la siguiente vuelta.
    /// </summary>
    public Captura? IntentarParaLaPuerta()
    {
        if (_enrolamientoPedido || !_cerrojo.Wait(0))
        {
            return null;
        }
        try
        {
            return _lector.Intentar();
        }
        finally
        {
            _cerrojo.Release();
        }
    }

    /// <summary>
    /// Toma las tres muestras y las funde. Se queda esperando a que la
    /// persona ponga el dedo, así que hay que pasarle un
    /// <paramref name="ct"/> con tiempo límite.
    /// </summary>
    /// <param name="entreMuestras">
    /// Se llama tras cada muestra para que la pantalla pueda decir "levanta
    /// el dedo y vuelve a ponerlo". Sin ese aviso, la gente deja el dedo
    /// quieto y las tres capturas salen idénticas o no salen.
    /// </param>
    public async Task<Enrolamiento> EnrolarAsync(Action<int>? entreMuestras, CancellationToken ct)
    {
        if (!_lector.Conectado)
        {
            throw new LectorException("No hay ningún lector conectado a este equipo.");
        }

        _enrolamientoPedido = true;
        await _cerrojo.WaitAsync(ct);
        try
        {
            _paso = 0;
            var muestras = new List<byte[]>(MuestrasPorEnrolamiento);

            while (muestras.Count < MuestrasPorEnrolamiento)
            {
                ct.ThrowIfCancellationRequested();

                var captura = _lector.Intentar();
                if (captura is null)
                {
                    // Nadie está tocando el sensor todavía. Se espera un
                    // poco: sondear a toda velocidad no lee antes y calienta
                    // el aparato sin motivo.
                    await Task.Delay(120, ct);
                    continue;
                }

                muestras.Add(captura.Value.Plantilla);
                _paso = muestras.Count;
                entreMuestras?.Invoke(_paso);

                if (muestras.Count < MuestrasPorEnrolamiento)
                {
                    // Pausa obligatoria para que levante el dedo. Sin ella la
                    // siguiente vuelta lee el MISMO contacto y se toman tres
                    // muestras que son la misma: el SDK las funde en una
                    // plantilla tan estrecha como la de una sola captura.
                    await EsperarAQueLevanteElDedo(ct);
                }
            }

            var registro = _lector.Fundir(muestras[0], muestras[1], muestras[2]);
            var calidad = CalcularCalidad(muestras);

            _log.LogInformation("Enrolamiento terminado con calidad {Calidad}.", calidad);
            return new Enrolamiento(registro, calidad);
        }
        finally
        {
            _paso = 0;
            _enrolamientoPedido = false;
            _cerrojo.Release();
        }
    }

    private async Task EsperarAQueLevanteElDedo(CancellationToken ct)
    {
        // Se espera a dejar de leer, con un tope: si alguien deja el dedo
        // apoyado para siempre, mejor seguir que colgarse.
        var limite = DateTime.UtcNow.AddSeconds(5);
        while (DateTime.UtcNow < limite)
        {
            ct.ThrowIfCancellationRequested();
            if (_lector.Intentar() is null)
            {
                return;
            }
            await Task.Delay(120, ct);
        }
    }

    /// <summary>
    /// Calidad 0-100 a partir de lo que se parecen las tres muestras.
    ///
    /// <para>
    /// El SDK no entrega una "calidad" por captura, así que se deduce de lo
    /// único que sí mide: la puntuación de comparación entre las muestras. Si
    /// las tres lecturas del mismo dedo se parecen mucho, la toma fue limpia;
    /// si no, el socio movió el dedo, lo tenía húmedo o el sensor está sucio
    /// — que son exactamente las causas de que luego no lo reconozca.
    /// </para>
    ///
    /// <para>
    /// La escala del SDK no es 0-100 (las puntuaciones suelen moverse entre
    /// 0 y unos 150 según el umbral configurado), así que se recorta contra
    /// <see cref="PuntuacionExcelente"/>. El número no pretende ser exacto:
    /// se usa para que el servidor rechace las tomas malas —por debajo de 40—
    /// y para poder decirle al operario si conviene repetirla.
    /// </para>
    /// </summary>
    private int CalcularCalidad(IReadOnlyList<byte[]> muestras)
    {
        const int PuntuacionExcelente = 120;

        var puntuaciones = new[]
        {
            _lector.Comparar(muestras[0], muestras[1]),
            _lector.Comparar(muestras[0], muestras[2]),
            _lector.Comparar(muestras[1], muestras[2]),
        };

        // La PEOR de las tres, no la media: basta con que una muestra sea
        // mala para que la plantilla fundida lo sea, y una media generosa la
        // taparía justo cuando más importa detectarla.
        var peor = puntuaciones.Min();
        var calidad = (int)Math.Round(100.0 * peor / PuntuacionExcelente);
        return Math.Clamp(calidad, 0, 100);
    }

    public void Dispose() => _cerrojo.Dispose();
}
