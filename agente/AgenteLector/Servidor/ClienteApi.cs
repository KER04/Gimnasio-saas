using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;

namespace AgenteLector.Servidor;

// --- Lo que viaja por el cable. Los nombres son los del backend. ---

public sealed record PlantillaDescargada(
    [property: JsonPropertyName("cliente_id")] int ClienteId,
    [property: JsonPropertyName("cliente_nombre")] string ClienteNombre,
    [property: JsonPropertyName("huella_id")] int HuellaId,
    [property: JsonPropertyName("dedo")] string Dedo,
    [property: JsonPropertyName("formato")] string Formato,
    [property: JsonPropertyName("plantilla")] string PlantillaBase64);

public sealed record SedeDelLector(
    [property: JsonPropertyName("id")] int Id,
    [property: JsonPropertyName("nombre")] string Nombre);

public sealed record RespuestaSincronizacion(
    [property: JsonPropertyName("sede")] SedeDelLector Sede,
    [property: JsonPropertyName("sincronizado_en")] DateTimeOffset SincronizadoEn,
    [property: JsonPropertyName("plantillas")] IReadOnlyList<PlantillaDescargada> Plantillas);

public sealed record RespuestaAsistencia(
    [property: JsonPropertyName("asistencia_id")] long AsistenciaId,
    [property: JsonPropertyName("cliente_nombre")] string ClienteNombre,
    [property: JsonPropertyName("fecha_hora")] DateTimeOffset FechaHora);

/// <summary>El servidor dejó pasar, o no, y por qué.</summary>
public abstract record ResultadoIngreso
{
    /// <summary>Entró. <paramref name="Nombre"/> es para saludarle.</summary>
    public sealed record Aceptado(string Nombre) : ResultadoIngreso;

    /// <summary>
    /// El servidor dijo que no: membresía vencida, antipassback... El mensaje
    /// viene escrito para que lo lea el SOCIO en la pantalla, así que se
    /// enseña tal cual y no se reescribe aquí.
    /// </summary>
    public sealed record Rechazado(string Mensaje) : ResultadoIngreso;

    /// <summary>No se pudo preguntar. Ver <c>ReportadorAsistencia</c>.</summary>
    public sealed record SinConexion() : ResultadoIngreso;
}

/// <summary>
/// Habla con el servidor del gimnasio usando el token de ESTE lector.
///
/// <para>
/// El token no es el de una persona: solo abre tres puertas (bajar las
/// plantillas de su gimnasio, reportar una entrada y reportar un intento
/// fallido). Aunque alguien se llevara el PC del mostrador, con ese token no
/// puede vender, ni cobrar, ni mirar la caja.
/// </para>
/// </summary>
public sealed class ClienteApi
{
    private readonly HttpClient _http;
    private readonly ILogger<ClienteApi> _log;

    public ClienteApi(HttpClient http, IOptions<OpcionesAgente> opciones, ILogger<ClienteApi> log)
    {
        _log = log;
        _http = http;

        var config = opciones.Value;
        _http.BaseAddress = new Uri(config.UrlServidor.TrimEnd('/') + "/");
        _http.Timeout = TimeSpan.FromSeconds(config.SegundosEsperaServidor);
        // Esquema propio, no Bearer: el backend distingue un lector de una
        // persona por aquí (ver apps/clientes/auth_dispositivo.py).
        _http.DefaultRequestHeaders.Authorization =
            new AuthenticationHeaderValue("Dispositivo", config.TokenLector);
    }

    /// <summary>
    /// Baja las plantillas que este lector debe reconocer. Lanza si falla:
    /// quien llama decide si eso es grave (ver <c>SincronizadorPlantillas</c>,
    /// que se queda con las de la última vez).
    /// </summary>
    public async Task<RespuestaSincronizacion> SincronizarAsync(CancellationToken ct)
    {
        var respuesta = await _http.GetAsync("api/biometria/sincronizar/", ct);
        AsegurarQueNoEsUnTokenMalo(respuesta);
        respuesta.EnsureSuccessStatusCode();

        return await respuesta.Content.ReadFromJsonAsync<RespuestaSincronizacion>(ct)
               ?? throw new InvalidOperationException("El servidor devolvió una respuesta vacía.");
    }

    /// <summary>
    /// Reporta que se reconoció a alguien. NO lanza cuando el servidor dice
    /// que no: un rechazo es una respuesta legítima —el socio no está al
    /// día— y no un fallo del programa.
    /// </summary>
    /// <param name="momento">
    /// Cuándo entró de verdad. Se manda siempre, no solo al vaciar la cola:
    /// una entrada de las 6:10 que se reporta a las 9:00 porque se cayó la
    /// red tiene que quedar registrada a las 6:10, o el informe de horas pico
    /// dirá cualquier cosa.
    /// </param>
    /// <param name="desdeLaCola">
    /// La entrada estuvo esperando porque no había internet. Va aparte de la
    /// hora y no se deduce de ella: la hora se manda siempre, también en el
    /// caso normal, y si el servidor lo dedujera marcaría como "sin conexión"
    /// absolutamente toda entrada por huella.
    /// </param>
    public async Task<ResultadoIngreso> ReportarEntradaAsync(
        int clienteId, int calidad, DateTimeOffset momento, bool desdeLaCola, CancellationToken ct)
    {
        try
        {
            var respuesta = await _http.PostAsync(
                "api/biometria/asistencia/",
                Json(new
                {
                    cliente = clienteId,
                    calidad,
                    fecha_hora = momento,
                    registrado_offline = desdeLaCola,
                }),
                ct);

            AsegurarQueNoEsUnTokenMalo(respuesta);

            if (respuesta.IsSuccessStatusCode)
            {
                var cuerpo = await respuesta.Content.ReadFromJsonAsync<RespuestaAsistencia>(ct);
                return new ResultadoIngreso.Aceptado(cuerpo?.ClienteNombre ?? "");
            }

            var detalle = await LeerDetalle(respuesta, ct);
            return new ResultadoIngreso.Rechazado(detalle);
        }
        catch (Exception excepcion) when (excepcion is HttpRequestException or TaskCanceledException)
        {
            _log.LogWarning("Sin conexión con el servidor al reportar la entrada.");
            return new ResultadoIngreso.SinConexion();
        }
    }

    /// <summary>
    /// Reporta un intento que no reconoció a nadie. No lleva la captura: no
    /// se manda ni se guarda biometría de alguien sin identificar.
    /// </summary>
    public async Task ReportarIntentoFallidoAsync(int? calidad, CancellationToken ct)
    {
        try
        {
            await _http.PostAsync(
                "api/biometria/intento-fallido/", Json(new { calidad_captura = calidad }), ct);
        }
        catch (Exception excepcion) when (excepcion is HttpRequestException or TaskCanceledException)
        {
            // Se pierde y no pasa nada: un intento fallido solo sirve como
            // estadística para detectar un sensor sucio. No vale la pena
            // guardarlo en la cola de reintentos y competir con las entradas
            // de verdad, que son las que sí importan.
            _log.LogDebug("No se pudo reportar un intento fallido; se descarta.");
        }
    }

    /// <summary>
    /// Cuerpo JSON con <c>Content-Length</c>.
    ///
    /// <para>
    /// Y no <c>PostAsJsonAsync</c>, que parece lo obvio: ese manda el cuerpo
    /// TROCEADO (<c>Transfer-Encoding: chunked</c>), porque no sabe de
    /// antemano cuánto va a ocupar. El servidor de desarrollo de Django no
    /// entiende cuerpos troceados: se queda con la petición vacía, responde
    /// 400 e intenta leer la cabecera del trozo siguiente como si fuera otra
    /// petición. El resultado era una asistencia que fallaba siempre en
    /// local, con un mensaje que no decía nada, y que en producción —detrás
    /// de gunicorn— habría funcionado, que es la peor forma de tener un
    /// fallo: la que solo aparece donde se desarrolla.
    /// </para>
    /// </summary>
    private static StringContent Json(object cuerpo) =>
        new(JsonSerializer.Serialize(cuerpo), Encoding.UTF8, "application/json");

    private void AsegurarQueNoEsUnTokenMalo(HttpResponseMessage respuesta)
    {
        if (respuesta.StatusCode is not (HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden))
        {
            return;
        }

        // Es el fallo que más va a pasar en una instalación nueva, y el que
        // peor se diagnostica si el mensaje no lo dice: reintentar no arregla
        // nada, hay que ir a la pantalla de lectores y generar otra clave.
        _log.LogError(
            "El servidor no acepta la clave de este lector ({Codigo}). Comprueba que esté bien " +
            "copiada en config.json, o genera una nueva desde Configuración › Lectores de huella.",
            (int)respuesta.StatusCode);

        throw new TokenRechazadoException();
    }

    private static async Task<string> LeerDetalle(HttpResponseMessage respuesta, CancellationToken ct)
    {
        try
        {
            var cuerpo = await respuesta.Content.ReadFromJsonAsync<Dictionary<string, object>>(ct);
            if (cuerpo is not null && cuerpo.TryGetValue("detail", out var detalle))
            {
                return detalle?.ToString() ?? "No se pudo registrar el ingreso.";
            }
        }
        catch
        {
            // Cuerpo que no es JSON (un 502 del proxy, por ejemplo).
        }
        return "No se pudo registrar el ingreso. Acércate al mostrador.";
    }
}

/// <summary>La clave del lector no vale. Reintentar no lo va a arreglar.</summary>
public sealed class TokenRechazadoException : Exception
{
    public TokenRechazadoException()
        : base("El servidor rechazó la clave de este lector.") { }
}
