using System.Text.Json;
using Microsoft.Extensions.Logging;

namespace AgenteLector.Servidor;

/// <summary>Una entrada que todavía no se pudo contar al servidor.</summary>
public sealed record EntradaPendiente(int ClienteId, int Calidad, DateTimeOffset Momento);

/// <summary>
/// Entradas registradas mientras no había internet, para mandarlas después.
///
/// <para>
/// <b>Qué guarda y qué no.</b> Un número de cliente y una hora. Ninguna
/// plantilla, ninguna imagen: nada biométrico toca el disco. Por eso este
/// archivo sí puede vivir en el PC del mostrador y las plantillas no.
/// </para>
///
/// <para>
/// <b>Por qué en disco.</b> Un corte de luz en un gimnasio no es raro, y las
/// entradas de esa mañana son las que sostienen el informe de asistencia y,
/// con él, las decisiones sobre horarios y personal. Perderlas por no
/// escribir dos números es una tontería evitable.
/// </para>
///
/// <para>
/// La hora se guarda y se manda: una entrada de las 6:10 reportada a las 9:00
/// tiene que quedar registrada a las 6:10. Sin eso, un corte de red movería
/// la asistencia de toda una mañana al momento en que volvió la conexión y el
/// informe de horas pico diría cualquier cosa.
/// </para>
/// </summary>
public sealed class ColaDeEntradas
{
    /// <summary>
    /// Tope de entradas guardadas. Si se supera, se tiran las MÁS VIEJAS: un
    /// archivo que crece sin freno acabaría llenando el disco del mostrador,
    /// y ante la duda importa más la actividad reciente.
    /// </summary>
    private const int Tope = 5000;

    private readonly string _ruta;
    private readonly ILogger<ColaDeEntradas> _log;
    private readonly SemaphoreSlim _cerrojo = new(1, 1);
    private readonly List<EntradaPendiente> _pendientes = new();

    public ColaDeEntradas(ILogger<ColaDeEntradas> log)
    {
        _log = log;
        _ruta = Path.Combine(AppContext.BaseDirectory, "entradas-pendientes.json");
        Cargar();
    }

    public int Pendientes => _pendientes.Count;

    private void Cargar()
    {
        if (!File.Exists(_ruta))
        {
            return;
        }
        try
        {
            var json = File.ReadAllText(_ruta);
            var leidas = JsonSerializer.Deserialize<List<EntradaPendiente>>(json);
            if (leidas is not null)
            {
                _pendientes.AddRange(leidas);
                _log.LogInformation(
                    "Hay {Cuantas} entradas de una sesión anterior sin reportar.", _pendientes.Count);
            }
        }
        catch (Exception excepcion)
        {
            // Archivo corrupto (corte de luz a media escritura). Se empieza
            // de cero: perder unas entradas es malo, no arrancar es peor.
            _log.LogWarning(excepcion, "El archivo de entradas pendientes está ilegible; se descarta.");
        }
    }

    public async Task EncolarAsync(EntradaPendiente entrada, CancellationToken ct)
    {
        await _cerrojo.WaitAsync(ct);
        try
        {
            _pendientes.Add(entrada);
            if (_pendientes.Count > Tope)
            {
                var sobran = _pendientes.Count - Tope;
                _pendientes.RemoveRange(0, sobran);
                _log.LogWarning("Se descartaron {Cuantas} entradas antiguas sin reportar.", sobran);
            }
            await GuardarAsync(ct);
        }
        finally
        {
            _cerrojo.Release();
        }
    }

    /// <summary>
    /// Intenta mandar lo pendiente. Se para en el primer fallo de red y deja
    /// el resto para la próxima: si no hay internet, insistir con las 300
    /// siguientes solo gasta tiempo.
    /// </summary>
    public async Task VaciarAsync(ClienteApi api, CancellationToken ct)
    {
        if (_pendientes.Count == 0)
        {
            return;
        }

        await _cerrojo.WaitAsync(ct);
        try
        {
            var mandadas = 0;
            while (_pendientes.Count > 0 && !ct.IsCancellationRequested)
            {
                var entrada = _pendientes[0];
                var resultado = await api.ReportarEntradaAsync(
                    entrada.ClienteId, entrada.Calidad, entrada.Momento, desdeLaCola: true, ct);

                if (resultado is ResultadoIngreso.SinConexion)
                {
                    break;
                }

                // Un rechazo también se saca de la cola: si al replicarla el
                // servidor dice que esa membresía no estaba vigente, insistir
                // mañana dará la misma respuesta. La entrada ocurrió y el
                // socio ya pasó; lo que queda es no repetir la pregunta para
                // siempre.
                _pendientes.RemoveAt(0);
                mandadas++;
            }

            if (mandadas > 0)
            {
                _log.LogInformation("Se reportaron {Cuantas} entradas que estaban pendientes.", mandadas);
                await GuardarAsync(ct);
            }
        }
        finally
        {
            _cerrojo.Release();
        }
    }

    private async Task GuardarAsync(CancellationToken ct)
    {
        try
        {
            // Se escribe aparte y se renombra: un corte de luz a media
            // escritura dejaría el archivo bueno intacto en vez de partido.
            var temporal = _ruta + ".tmp";
            await File.WriteAllTextAsync(temporal, JsonSerializer.Serialize(_pendientes), ct);
            File.Move(temporal, _ruta, overwrite: true);
        }
        catch (Exception excepcion)
        {
            _log.LogWarning(excepcion, "No se pudo guardar la cola de entradas pendientes.");
        }
    }
}
