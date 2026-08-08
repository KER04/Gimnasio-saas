using AgenteLector.Zk;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;

namespace AgenteLector.Servidor;

/// <summary>Quién es cada huella cargada en el índice del SDK.</summary>
public sealed record SocioConocido(int HuellaId, int ClienteId, string Nombre);

/// <summary>
/// Baja las plantillas del gimnasio y las mete en el índice del SDK.
///
/// <para>
/// <b>Por qué se guardan en memoria y no en disco.</b> Son datos biométricos:
/// dejarlas en un archivo del PC del mostrador multiplica por cada equipo el
/// sitio donde alguien puede llevárselas. Viviendo solo en memoria, apagar el
/// programa las borra, y al arrancar se vuelven a pedir. El precio es que un
/// equipo recién encendido no reconoce a nadie hasta la primera sincronización
/// —unos segundos— y que sin internet en ese momento no puede empezar a
/// trabajar. Es un precio que vale la pena.
/// </para>
///
/// <para>
/// Una vez cargadas, la caída de internet ya no importa: el reconocimiento es
/// local. Es lo que permite abrir a las seis de la mañana con la fila en la
/// puerta aunque el proveedor esté caído.
/// </para>
/// </summary>
public sealed class SincronizadorPlantillas : BackgroundService
{
    private readonly ClienteApi _api;
    private readonly TurnoDelLector _turno;
    private readonly OpcionesAgente _opciones;
    private readonly ILogger<SincronizadorPlantillas> _log;

    private readonly SemaphoreSlim _unaALaVez = new(1, 1);
    private Dictionary<int, SocioConocido> _porHuella = new();

    public SincronizadorPlantillas(
        ClienteApi api,
        TurnoDelLector turno,
        IOptions<OpcionesAgente> opciones,
        ILogger<SincronizadorPlantillas> log)
    {
        _api = api;
        _turno = turno;
        _opciones = opciones.Value;
        _log = log;
    }

    public DateTimeOffset? UltimaSincronizacion { get; private set; }

    public string? NombreSede { get; private set; }

    public int HuellasCargadas => _porHuella.Count;

    public SocioConocido? QuienEs(int huellaId) =>
        _porHuella.TryGetValue(huellaId, out var socio) ? socio : null;

    protected override async Task ExecuteAsync(CancellationToken ct)
    {
        // La primera va nada más arrancar: hasta que termine, el lector no
        // reconoce a nadie.
        while (!ct.IsCancellationRequested)
        {
            var funciono = await SincronizarAsync(ct);

            // Si falló, se reintenta enseguida en vez de esperar el ciclo
            // completo: un equipo recién encendido sin plantillas no sirve
            // para nada, y quince minutos de puerta muerta se notan.
            var espera = funciono
                ? TimeSpan.FromMinutes(_opciones.MinutosEntreSincronizaciones)
                : TimeSpan.FromSeconds(30);

            try
            {
                await Task.Delay(espera, ct);
            }
            catch (OperationCanceledException)
            {
                return;
            }
        }
    }

    /// <summary>
    /// Sincroniza ya. La llama también el enrolamiento al terminar, para que
    /// el socio que acaba de dar su huella pueda entrar por la puerta sin
    /// esperar al siguiente ciclo.
    /// </summary>
    public async Task<bool> SincronizarAsync(CancellationToken ct)
    {
        if (!await _unaALaVez.WaitAsync(0, ct))
        {
            // Ya hay una en marcha (el ciclo y un enrolamiento coincidieron).
            return true;
        }

        try
        {
            var respuesta = await _api.SincronizarAsync(ct);

            var porHuella = new Dictionary<int, SocioConocido>(respuesta.Plantillas.Count);
            var paraElIndice = new List<(int, byte[])>(respuesta.Plantillas.Count);

            foreach (var fila in respuesta.Plantillas)
            {
                byte[] plantilla;
                try
                {
                    plantilla = Convert.FromBase64String(fila.PlantillaBase64);
                }
                catch (FormatException)
                {
                    _log.LogWarning(
                        "La plantilla de la huella {HuellaId} llegó ilegible; se omite.", fila.HuellaId);
                    continue;
                }

                porHuella[fila.HuellaId] = new SocioConocido(
                    fila.HuellaId, fila.ClienteId, fila.ClienteNombre);
                paraElIndice.Add((fila.HuellaId, plantilla));
            }

            _turno.Lector.CargarPlantillas(paraElIndice);
            _porHuella = porHuella;
            NombreSede = respuesta.Sede.Nombre;
            UltimaSincronizacion = respuesta.SincronizadoEn;

            _log.LogInformation(
                "Sincronizado con {Sede}: {Cuantas} huellas.", NombreSede, paraElIndice.Count);
            return true;
        }
        catch (TokenRechazadoException)
        {
            // Ya se explicó en ClienteApi. Reintentar no lo arregla, pero
            // tampoco se cierra el programa: su servidor local tiene que
            // seguir en pie para poder decir qué pasa.
            return false;
        }
        catch (Exception excepcion)
        {
            // Se conservan las plantillas de la vez anterior a propósito: un
            // corte de internet no puede dejar la puerta muerta si ya se
            // sabía a quién dejar pasar.
            _log.LogWarning(
                excepcion,
                "No se pudieron bajar las plantillas; se sigue con las de la última vez ({Cuantas}).",
                _porHuella.Count);
            return false;
        }
        finally
        {
            _unaALaVez.Release();
        }
    }

    public override void Dispose()
    {
        _unaALaVez.Dispose();
        base.Dispose();
    }
}
