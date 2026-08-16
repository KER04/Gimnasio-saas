using System.ComponentModel.DataAnnotations;
using AgenteLector;
using AgenteLector.Http;
using AgenteLector.Servidor;
using AgenteLector.Vigilancia;
using AgenteLector.Zk;

// Agente del lector de huellas (RF-15).
//
// Corre en el PC del mostrador y hace tres cosas:
//
//   1. Baja las huellas del gimnasio y las tiene en memoria.
//   2. Vigila el sensor: reconoce a quien llega y le pregunta al servidor si
//      puede pasar.
//   3. Levanta un servidor en 127.0.0.1 para que la pantalla de enrolamiento
//      del navegador pueda tomar una huella nueva.
//
// El navegador no puede hacer nada de esto por su cuenta: el lector es USB y
// se maneja con el SDK de ZKTeco, que es una librería de Windows.

var constructor = WebApplication.CreateBuilder(args);

// Qué archivo de configuración usar. Por defecto `config.json`, junto al
// ejecutable, para poder editarlo con el Bloc de notas en un mostrador.
//
// `--config otro.json` existe para poder apuntar el MISMO agente a
// producción o a un servidor local sin reescribir el archivo cada vez, que
// es como se acaba probando contra producción por accidente -- o peor,
// mandando a producción las huellas de prueba.
var archivoConfig = LeerArchivoConfig(args);

if (!File.Exists(Path.Combine(AppContext.BaseDirectory, archivoConfig)) &&
    !File.Exists(archivoConfig))
{
    Console.Error.WriteLine();
    Console.Error.WriteLine($"No se encuentra \"{archivoConfig}\" junto a este programa.");
    Console.Error.WriteLine("Copia config.example.json a config.json y rellénalo.");
    Console.Error.WriteLine();
    return 1;
}

// `reloadOnChange` a propósito: cambiar la dirección del servidor no debería
// obligar a reiniciar nada.
constructor.Configuration.AddJsonFile(archivoConfig, optional: false, reloadOnChange: true);

constructor.Services.Configure<OpcionesAgente>(
    constructor.Configuration.GetSection(OpcionesAgente.Seccion));

var opciones = constructor.Configuration
    .GetSection(OpcionesAgente.Seccion)
    .Get<OpcionesAgente>() ?? new OpcionesAgente();

try
{
    opciones.Validar();
}
catch (ValidationException excepcion)
{
    // Se falla al arrancar y con el motivo escrito, en vez de arrancar a
    // medias y fallar cuando el primer socio ponga el dedo.
    Console.Error.WriteLine();
    Console.Error.WriteLine("No se puede arrancar: la configuración está incompleta.");
    Console.Error.WriteLine($"  {excepcion.Message}");
    Console.Error.WriteLine();
    // Se nombra el archivo que se está usando de verdad, no "config.json":
    // con --config, mandar a revisar el otro archivo es mandar a mirar donde
    // no está el problema.
    Console.Error.WriteLine($"Revisa {archivoConfig}, junto a este programa.");
    return 1;
}

// Solo 127.0.0.1: desde otro equipo de la red no se llega. No sustituye a la
// comprobación de origen de abajo -- el navegador de ESTE equipo sí llega.
constructor.WebHost.UseUrls($"http://127.0.0.1:{opciones.PuertoLocal}");

// `SetIsOriginAllowed` y no `WithOrigins`: la lista literal no puede cubrir
// `https://*.trainessfit.com`, y con un gimnasio por subdominio los orígenes
// dejan de ser enumerables. La decisión vive en `OrigenesPermitidos`, que se
// puede probar sin levantar el servidor.
var origenes = new OrigenesPermitidos(opciones.OrigenesPermitidos);

constructor.Services.AddCors(cors => cors.AddDefaultPolicy(politica =>
    politica
        .SetIsOriginAllowed(origenes.Permite)
        .WithMethods("GET", "POST")
        .WithHeaders("Content-Type")));

// --- El lector ---

// `--simulado` nunca se enciende solo: un mostrador que creyera estar leyendo
// huellas cuando se las inventa sería peor que uno que dice no tener lector.
var simulado = args.Contains("--simulado");

constructor.Services.AddSingleton<ILectorHuella>(servicios =>
{
    if (simulado)
    {
        servicios.GetRequiredService<ILogger<Program>>()
            .LogWarning("Arrancando con lector SIMULADO: no se está leyendo ninguna huella real.");
        // Automático para que el enrolamiento se pueda recorrer entero desde
        // el navegador: sin esto el sensor falso nunca "ve" un dedo y
        // /capturar se queda esperando hasta agotar el tiempo.
        return new LectorSimulado { Automatico = true };
    }

    var lector = new LectorHuella(servicios.GetRequiredService<ILogger<LectorHuella>>());
    lector.Abrir();
    return lector;
});

constructor.Services.AddSingleton<TurnoDelLector>();
constructor.Services.AddSingleton<ColaDeEntradas>();
constructor.Services.AddHttpClient<ClienteApi>();

// Registrados dos veces a propósito: como singleton para poder preguntarles
// su estado desde /estado, y como servicio de fondo para que se ejecuten.
constructor.Services.AddSingleton<SincronizadorPlantillas>();
constructor.Services.AddHostedService(s => s.GetRequiredService<SincronizadorPlantillas>());
constructor.Services.AddSingleton<BuclePuerta>();
constructor.Services.AddHostedService(s => s.GetRequiredService<BuclePuerta>());

var app = constructor.Build();

// Acceso a la red privada (Private Network Access).
//
// Cuando una página PÚBLICA (https://gim.trainessfit.com) llama a algo de la
// red local (127.0.0.1), Chrome añade al preflight la cabecera
// `Access-Control-Request-Private-Network` y exige que el servidor local
// conteste dando permiso. Sin esa respuesta bloquea la petición aunque el
// origen esté autorizado por CORS.
//
// No se ve en desarrollo: allí la página es `localhost:4200`, que ya es red
// local, y Chrome no pide nada. Aparece solo al estrenar el dominio real, y
// el síntoma es desconcertante -- el agente funciona, registra asistencias y
// responde por curl, pero el navegador dice que no hay lector.
//
// Se registra ANTES de UseCors para que este callback corra DESPUÉS, cuando
// CORS ya decidió: el permiso se concede únicamente si CORS aprobó el
// origen, nunca por nuestra cuenta.
app.Use(async (contexto, siguiente) =>
{
    if (HttpMethods.IsOptions(contexto.Request.Method) &&
        contexto.Request.Headers["Access-Control-Request-Private-Network"] == "true")
    {
        contexto.Response.OnStarting(() =>
        {
            if (contexto.Response.Headers.ContainsKey("Access-Control-Allow-Origin"))
            {
                contexto.Response.Headers["Access-Control-Allow-Private-Network"] = "true";
            }
            return Task.CompletedTask;
        });
    }

    await siguiente();
});

app.UseCors();
EndpointsLocales.Mapear(app);

app.Logger.LogInformation(
    "Agente del lector escuchando en http://127.0.0.1:{Puerto}. Servidor: {Servidor} ({Config})",
    opciones.PuertoLocal, opciones.UrlServidor, archivoConfig);

app.Run();
return 0;

/// <summary>
/// Lee <c>--config archivo.json</c>. Devuelve <c>config.json</c> si no viene.
///
/// A mano y sin librería de argumentos: es la única opción que acepta el
/// programa, y traer una dependencia entera para leerla sería desmedido.
/// </summary>
static string LeerArchivoConfig(string[] argumentos)
{
    var posicion = Array.IndexOf(argumentos, "--config");
    if (posicion >= 0 && posicion + 1 < argumentos.Length)
    {
        return argumentos[posicion + 1];
    }
    return "config.json";
}

/// <summary>Necesario para poder inyectar <c>ILogger&lt;Program&gt;</c>.</summary>
public partial class Program;
