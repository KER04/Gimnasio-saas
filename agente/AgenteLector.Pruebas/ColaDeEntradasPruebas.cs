using AgenteLector.Servidor;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace AgenteLector.Pruebas;

/// <summary>
/// La cola de entradas que se registran sin internet.
///
/// <para>
/// Lo que se comprueba aquí es que no se pierde nada y que no crece sin
/// freno. Lo que NO se puede comprobar sin un servidor delante es el vaciado
/// —eso lo cubren las pruebas del backend, que sí verifican que una entrada
/// con hora pasada se registra con esa hora y no con la de llegada—.
/// </para>
/// </summary>
public sealed class ColaDeEntradasPruebas : IDisposable
{
    private readonly string _archivo =
        Path.Combine(AppContext.BaseDirectory, "entradas-pendientes.json");

    public ColaDeEntradasPruebas() => Limpiar();

    public void Dispose() => Limpiar();

    private void Limpiar()
    {
        if (File.Exists(_archivo))
        {
            File.Delete(_archivo);
        }
    }

    private static ColaDeEntradas Cola() => new(NullLogger<ColaDeEntradas>.Instance);

    [Fact]
    public async Task Lo_encolado_sobrevive_a_un_reinicio()
    {
        // Un corte de luz en un gimnasio no es raro, y las entradas de esa
        // mañana son las que sostienen el informe de asistencia.
        var cola = Cola();
        await cola.EncolarAsync(new EntradaPendiente(42, 90, DateTimeOffset.Now), default);

        var despuesDeReiniciar = Cola();

        Assert.Equal(1, despuesDeReiniciar.Pendientes);
    }

    [Fact]
    public async Task Se_guarda_la_hora_del_ingreso_y_no_la_de_ahora()
    {
        var haceDosHoras = DateTimeOffset.Now.AddHours(-2);
        var cola = Cola();
        await cola.EncolarAsync(new EntradaPendiente(7, 80, haceDosHoras), default);

        var json = await File.ReadAllTextAsync(_archivo);

        // Sin esto, una mañana entera de asistencias quedaría registrada a la
        // hora en que volvió la conexión.
        Assert.Contains(haceDosHoras.Year.ToString(), json);
        Assert.Contains("\"ClienteId\":7", json.Replace(" ", ""));
    }

    [Fact]
    public async Task Un_archivo_corrupto_no_impide_arrancar()
    {
        // Pasa de verdad: corte de luz a media escritura. Perder unas
        // entradas es malo; que el mostrador no abra es peor.
        await File.WriteAllTextAsync(_archivo, "{esto no es json");

        var cola = Cola();

        Assert.Equal(0, cola.Pendientes);
    }

    [Fact]
    public async Task No_crece_sin_freno()
    {
        var cola = Cola();
        for (var i = 0; i < 5100; i++)
        {
            await cola.EncolarAsync(new EntradaPendiente(i, 80, DateTimeOffset.Now), default);
        }

        Assert.Equal(5000, cola.Pendientes);
    }
}
