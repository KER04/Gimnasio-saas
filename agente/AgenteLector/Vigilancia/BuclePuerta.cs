using AgenteLector.Servidor;
using AgenteLector.Zk;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;

namespace AgenteLector.Vigilancia;

/// <summary>Lo último que pasó en la puerta, para enseñarlo en pantalla.</summary>
/// <param name="Momento">Cuándo.</param>
/// <param name="Titulo">"Ana Gómez" o "No reconocido".</param>
/// <param name="Mensaje">Qué decirle a la persona, si hay algo que decir.</param>
/// <param name="Paso">Si pasó o no.</param>
public sealed record UltimoIngreso(
    DateTimeOffset Momento, string Titulo, string? Mensaje, bool Paso);

/// <summary>
/// Vigila el sensor todo el día: reconoce, reporta y dice qué pasó.
///
/// <para>
/// <b>Dónde se decide quién entra.</b> El reconocimiento (quién es) es local
/// e instantáneo. La decisión (si puede pasar) es del servidor, que aplica
/// membresía y antipassback igual que en el mostrador. Partirlo así es lo que
/// hace que el check-in no dependa de la latencia pero las reglas de negocio
/// sigan viviendo en un solo sitio.
/// </para>
///
/// <para>
/// <b>Qué pasa sin internet.</b> Se deja entrar y la entrada se guarda para
/// contarla luego. Es una decisión deliberada: con la fila en la puerta a las
/// seis de la mañana, dejar fuera a socios que están al día porque se cayó la
/// red hace más daño que dejar pasar a alguno vencido durante el rato que
/// dure el corte. Se puede cambiar con <c>PermitirEntradaSinConexion</c> en
/// config.json si el gimnasio prefiere lo contrario.
/// </para>
/// </summary>
public sealed class BuclePuerta : BackgroundService
{
    private readonly TurnoDelLector _turno;
    private readonly SincronizadorPlantillas _sincronizador;
    private readonly ClienteApi _api;
    private readonly ColaDeEntradas _cola;
    private readonly OpcionesAgente _opciones;
    private readonly ILogger<BuclePuerta> _log;

    public BuclePuerta(
        TurnoDelLector turno,
        SincronizadorPlantillas sincronizador,
        ClienteApi api,
        ColaDeEntradas cola,
        IOptions<OpcionesAgente> opciones,
        ILogger<BuclePuerta> log)
    {
        _turno = turno;
        _sincronizador = sincronizador;
        _api = api;
        _cola = cola;
        _opciones = opciones.Value;
        _log = log;
    }

    public UltimoIngreso? Ultimo { get; private set; }

    protected override async Task ExecuteAsync(CancellationToken ct)
    {
        if (!_opciones.VigilarPuerta)
        {
            _log.LogInformation(
                "Este equipo no vigila la puerta (VigilarPuerta=false): el lector solo se usa " +
                "para enrolar.");
            return;
        }

        _log.LogInformation("Vigilando la puerta.");

        while (!ct.IsCancellationRequested)
        {
            try
            {
                await UnaVueltaAsync(ct);
            }
            catch (OperationCanceledException)
            {
                return;
            }
            catch (Exception excepcion)
            {
                // Nada puede tumbar el bucle: si se cae, la puerta deja de
                // funcionar y nadie se entera hasta que llega la primera
                // persona. Se anota y se sigue.
                _log.LogError(excepcion, "Fallo inesperado en la puerta; se continúa.");
                await Task.Delay(TimeSpan.FromSeconds(1), ct);
            }
        }
    }

    private async Task UnaVueltaAsync(CancellationToken ct)
    {
        var captura = _turno.IntentarParaLaPuerta();
        if (captura is null)
        {
            // Lo normal: no hay nadie tocando el sensor, o hay un
            // enrolamiento en marcha y la puerta cede el turno.
            await Task.Delay(150, ct);

            // Buen momento para intentar vaciar lo que quedó pendiente: no
            // hay nadie esperando en la puerta.
            await _cola.VaciarAsync(_api, ct);
            return;
        }

        var identificacion = _turno.Lector.Identificar(captura.Value.Plantilla);
        if (identificacion is null)
        {
            await NoReconocidoAsync(ct);
            return;
        }

        var socio = _sincronizador.QuienEs(identificacion.Value.HuellaId);
        if (socio is null)
        {
            // El índice del SDK tiene una huella que la última sincronización
            // ya no trae. No debería pasar —se cargan a la vez—, pero si
            // pasa, es un desconocido a efectos prácticos.
            _log.LogWarning(
                "El lector reconoció la huella {HuellaId}, que no está en la última " +
                "sincronización.", identificacion.Value.HuellaId);
            await NoReconocidoAsync(ct);
            return;
        }

        await ReportarAsync(socio, identificacion.Value.Puntuacion, ct);
        await Task.Delay(TimeSpan.FromSeconds(_opciones.SegundosTrasReconocer), ct);
    }

    private async Task NoReconocidoAsync(CancellationToken ct)
    {
        Ultimo = new UltimoIngreso(
            DateTimeOffset.Now,
            "No reconocido",
            "No te identificamos. Acércate al mostrador y entra con tu cédula.",
            Paso: false);

        await _api.ReportarIntentoFallidoAsync(null, ct);

        // Pausa más corta que tras reconocer: quien no fue reconocido va a
        // volver a intentarlo enseguida, y hacerle esperar cinco segundos
        // entre intentos sería exasperante.
        await Task.Delay(TimeSpan.FromSeconds(2), ct);
    }

    private async Task ReportarAsync(SocioConocido socio, int puntuacion, CancellationToken ct)
    {
        var momento = DateTimeOffset.Now;
        var calidad = Math.Clamp(puntuacion, 0, 100);

        var resultado = await _api.ReportarEntradaAsync(socio.ClienteId, calidad, momento, desdeLaCola: false, ct);

        Ultimo = resultado switch
        {
            ResultadoIngreso.Aceptado aceptado => new UltimoIngreso(
                momento,
                string.IsNullOrEmpty(aceptado.Nombre) ? socio.Nombre : aceptado.Nombre,
                "Adelante.",
                Paso: true),

            ResultadoIngreso.Rechazado rechazado => new UltimoIngreso(
                momento, socio.Nombre, rechazado.Mensaje, Paso: false),

            _ => await SinConexionAsync(socio, calidad, momento, ct),
        };

        _log.LogInformation(
            "{Socio}: {Resultado}.", socio.Nombre, Ultimo.Paso ? "adelante" : Ultimo.Mensaje);
    }

    private async Task<UltimoIngreso> SinConexionAsync(
        SocioConocido socio, int calidad, DateTimeOffset momento, CancellationToken ct)
    {
        if (!_opciones.PermitirEntradaSinConexion)
        {
            return new UltimoIngreso(
                momento, socio.Nombre,
                "No hay conexión en este momento. Acércate al mostrador.", Paso: false);
        }

        await _cola.EncolarAsync(new EntradaPendiente(socio.ClienteId, calidad, momento), ct);

        return new UltimoIngreso(
            momento, socio.Nombre,
            "Adelante. (Sin conexión: tu entrada se registrará en cuanto vuelva).",
            Paso: true);
    }
}
