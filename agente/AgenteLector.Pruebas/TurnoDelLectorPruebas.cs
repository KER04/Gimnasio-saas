using AgenteLector.Zk;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace AgenteLector.Pruebas;

/// <summary>
/// El reparto del lector entre la puerta y el enrolamiento, y cómo se mide
/// la calidad de una toma.
///
/// <para>
/// Todo esto corre con el lector SIMULADO. Lo que no se puede probar sin el
/// aparato es el SDK: que <c>libzkfp.dll</c> tenga esas firmas y que su
/// comparación acierte. Lo demás —quién manda sobre el sensor, cuántas
/// muestras se piden, qué calidad sale— es lógica nuestra y sí se comprueba.
/// </para>
/// </summary>
public sealed class TurnoDelLectorPruebas
{
    private static TurnoDelLector Turno(LectorSimulado lector) =>
        new(lector, NullLogger<TurnoDelLector>.Instance);

    /// <summary>
    /// Lo que ve el sensor cuando alguien pone el dedo, lo levanta, lo vuelve
    /// a poner y así tres veces. Los huecos (<c>null</c>) son el dedo
    /// levantado, y hacen falta: sin ellos el enrolamiento espera para
    /// siempre, que es justo lo que debe hacer.
    /// </summary>
    private static void PonerElDedoTresVeces(LectorSimulado lector, byte[] dedo) =>
        lector.Guionizar(dedo, null, dedo, null, dedo);

    [Fact]
    public async Task Enrolar_pide_tres_muestras_del_mismo_dedo()
    {
        var lector = new LectorSimulado();
        PonerElDedoTresVeces(lector, new byte[] { 1, 2, 3 });
        var turno = Turno(lector);

        var pasos = new List<int>();
        var enrolamiento = await turno.EnrolarAsync(pasos.Add, Corte());

        Assert.Equal(new[] { 1, 2, 3 }, pasos);
        Assert.NotEmpty(enrolamiento.Plantilla);
    }

    [Fact]
    public async Task Un_dedo_que_no_se_levanta_no_cuenta_como_tres_muestras()
    {
        // Si se aceptara, las tres "muestras" serían el mismo contacto y la
        // plantilla fundida saldría tan estrecha como la de una sola captura:
        // el socio acabaría peleándose con el lector cada mañana.
        var lector = new LectorSimulado
        {
            ProximaCaptura = new byte[] { 1 },
            ConsumirCaptura = false,
        };
        var turno = Turno(lector);
        using var corte = new CancellationTokenSource(TimeSpan.FromSeconds(2));

        await Assert.ThrowsAnyAsync<OperationCanceledException>(
            () => turno.EnrolarAsync(null, corte.Token));
    }

    [Fact]
    public async Task Tres_lecturas_iguales_dan_calidad_alta()
    {
        var lector = new LectorSimulado();
        PonerElDedoTresVeces(lector, new byte[] { 9, 9, 9 });

        var enrolamiento = await Turno(lector).EnrolarAsync(null, Corte());

        Assert.True(enrolamiento.Calidad >= 40,
            $"Una toma limpia no puede quedar por debajo del mínimo que acepta el servidor " +
            $"(salió {enrolamiento.Calidad}).");
    }

    [Fact]
    public async Task Sin_lector_no_se_intenta_enrolar()
    {
        var lector = new LectorSimulado { Conectado = false };

        var fallo = await Assert.ThrowsAsync<LectorException>(
            () => Turno(lector).EnrolarAsync(null, Corte()));

        Assert.Contains("lector", fallo.Message, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public async Task La_puerta_cede_el_turno_mientras_se_enrola()
    {
        // Es la razón de ser de esta clase: sin el reparto, el bucle de la
        // puerta se comería las muestras del enrolamiento -- las leería él,
        // las daría por no reconocidas y las tiraría-- y enrolar sería
        // imposible en el equipo donde está el lector.
        var lector = new LectorSimulado();
        PonerElDedoTresVeces(lector, new byte[] { 7 });
        var turno = Turno(lector);

        var puertaLeyoAlgo = false;
        var enrolando = turno.EnrolarAsync(
            _ =>
            {
                if (turno.IntentarParaLaPuerta() is not null)
                {
                    puertaLeyoAlgo = true;
                }
            },
            Corte());

        await enrolando;

        Assert.False(puertaLeyoAlgo,
            "La puerta leyó el sensor durante un enrolamiento: se habría quedado con una de " +
            "las tres muestras.");
    }

    [Fact]
    public void Fuera_de_un_enrolamiento_la_puerta_lee_con_normalidad()
    {
        var lector = new LectorSimulado { ProximaCaptura = new byte[] { 4, 5 } };

        Assert.NotNull(Turno(lector).IntentarParaLaPuerta());
    }

    [Fact]
    public void Sin_dedo_en_el_sensor_no_hay_captura_y_no_es_un_error()
    {
        var lector = new LectorSimulado { ProximaCaptura = null };

        Assert.Null(Turno(lector).IntentarParaLaPuerta());
    }

    [Fact]
    public async Task El_progreso_vuelve_a_cero_al_terminar()
    {
        var lector = new LectorSimulado();
        PonerElDedoTresVeces(lector, new byte[] { 3 });
        var turno = Turno(lector);

        await turno.EnrolarAsync(null, Corte());

        var progreso = turno.Progreso;
        Assert.False(progreso.EnCurso);
        Assert.Equal(0, progreso.Paso);
    }

    [Fact]
    public async Task El_modo_automatico_completa_un_enrolamiento_entero()
    {
        // Es lo que hace utilizable `--simulado`: sin un dedo que se apoya y
        // se levanta solo, /capturar se queda esperando hasta agotar el
        // tiempo y no hay forma de recorrer el enrolamiento desde el
        // navegador sin el aparato.
        var lector = new LectorSimulado { Automatico = true };

        var enrolamiento = await Turno(lector).EnrolarAsync(null, Corte());

        Assert.NotEmpty(enrolamiento.Plantilla);
        Assert.True(enrolamiento.Calidad >= 40);
    }

    /// <summary>Tope para que una prueba no se quede colgada esperando un dedo.</summary>
    private static CancellationToken Corte() =>
        new CancellationTokenSource(TimeSpan.FromSeconds(10)).Token;
}
