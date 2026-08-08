using AgenteLector.Servidor;
using AgenteLector.Vigilancia;
using AgenteLector.Zk;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Routing;
using Microsoft.Extensions.Logging;

namespace AgenteLector.Http;

/// <summary>
/// Lo que la pantalla del navegador le pide a ESTE equipo.
///
/// <para>
/// Son dos cosas y nada más: "¿hay lector aquí?" y "tómame una huella". Todo
/// lo demás —quién es el socio, si está al día, dónde se guarda— pasa entre
/// el navegador y el servidor del gimnasio por su camino de siempre. Este
/// programa nunca ve un token de persona ni sabe nada del negocio.
/// </para>
///
/// <para>
/// Escucha solo en 127.0.0.1 y solo acepta los orígenes de config.json. Las
/// dos cosas hacen falta: lo primero impide que se llegue desde otro equipo
/// de la red, y lo segundo impide que cualquier página abierta en ESTE
/// navegador le pida capturas al lector.
/// </para>
/// </summary>
public static class EndpointsLocales
{
    /// <summary>Cuánto se espera a que la persona ponga el dedo tres veces.</summary>
    private static readonly TimeSpan EsperaEnrolamiento = TimeSpan.FromSeconds(60);

    public static void Mapear(IEndpointRouteBuilder app)
    {
        app.MapGet("/estado", (
            TurnoDelLector turno,
            SincronizadorPlantillas sincronizador,
            ColaDeEntradas cola,
            BuclePuerta puerta) =>
        {
            var progreso = turno.Progreso;
            return Results.Ok(new
            {
                version = Version(),
                lector_conectado = turno.Lector.Conectado,
                modelo = turno.Lector.Modelo,
                // El resto no lo usa la pantalla de enrolamiento, pero hace
                // que abrir esta dirección en el navegador sirva para
                // diagnosticar la instalación sin herramientas.
                sede = sincronizador.NombreSede,
                huellas_cargadas = sincronizador.HuellasCargadas,
                ultima_sincronizacion = sincronizador.UltimaSincronizacion,
                entradas_pendientes = cola.Pendientes,
                ultimo_ingreso = puerta.Ultimo,
                captura = new { en_curso = progreso.EnCurso, paso = progreso.Paso, de = progreso.De },
            });
        });

        // El progreso va aparte porque /capturar se queda esperando: la
        // pantalla necesita poder preguntar "¿cuántas van?" mientras tanto
        // para decirle a la persona que levante el dedo y lo ponga otra vez.
        app.MapGet("/captura/progreso", (TurnoDelLector turno) =>
        {
            var progreso = turno.Progreso;
            return Results.Ok(new
            {
                en_curso = progreso.EnCurso,
                paso = progreso.Paso,
                de = progreso.De,
            });
        });

        // La llama la pantalla en cuanto el servidor confirma que guardó una
        // huella nueva. Sin esto, el socio que acaba de enrolarse tendría que
        // esperar al siguiente ciclo de sincronización para poder entrar.
        app.MapPost("/sincronizar", async (SincronizadorPlantillas sincronizador, CancellationToken ct) =>
        {
            var funciono = await sincronizador.SincronizarAsync(ct);
            return Results.Ok(new
            {
                sincronizado = funciono,
                huellas_cargadas = sincronizador.HuellasCargadas,
            });
        });

        app.MapPost("/capturar", async (
            TurnoDelLector turno,
            ILogger<Marca> log,
            CancellationToken ct) =>
        {
            if (!turno.Lector.Conectado)
            {
                // 503 y no 500: el programa está bien, lo que falta es el
                // aparato. La pantalla distingue los dos casos.
                return Results.Json(
                    new { detail = "No hay ningún lector conectado a este equipo." },
                    statusCode: StatusCodes.Status503ServiceUnavailable);
            }

            using var limite = CancellationTokenSource.CreateLinkedTokenSource(ct);
            limite.CancelAfter(EsperaEnrolamiento);

            try
            {
                var enrolamiento = await turno.EnrolarAsync(
                    paso => log.LogDebug("Muestra {Paso} tomada.", paso), limite.Token);

                // Aquí NO se sincroniza. La huella todavía no existe en el
                // servidor: la manda el navegador DESPUÉS de recibir esta
                // respuesta. Sincronizar ahora bajaría la lista de antes y
                // dejaría al socio recién enrolado sin poder entrar hasta el
                // siguiente ciclo, con él todavía en el mostrador y el lector
                // diciéndole que no lo reconoce. Quien avisa es la pantalla,
                // con POST /sincronizar, cuando el servidor ya la guardó.
                return Results.Ok(new
                {
                    plantilla = Convert.ToBase64String(enrolamiento.Plantilla),
                    calidad = enrolamiento.Calidad,
                });
            }
            catch (OperationCanceledException)
            {
                return Results.Json(
                    new { detail = "No se leyó la huella a tiempo. Vuelve a intentarlo." },
                    statusCode: StatusCodes.Status408RequestTimeout);
            }
            catch (LectorException excepcion)
            {
                // Mensaje pensado para que lo lea el operario del mostrador.
                return Results.BadRequest(new { detail = excepcion.Message });
            }
        });
    }

    private static string Version() =>
        typeof(Marca).Assembly.GetName().Version?.ToString(3) ?? "0.0.0";

    /// <summary>Solo sirve para localizar el ensamblado y su versión.</summary>
    private sealed class Marca;
}
