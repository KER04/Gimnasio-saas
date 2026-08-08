using System.ComponentModel.DataAnnotations;
using Xunit;

namespace AgenteLector.Pruebas;

/// <summary>
/// La validación de config.json.
///
/// <para>
/// Importa más de lo que parece: quien instala esto en un gimnasio edita un
/// archivo con el Bloc de notas, y cada error que no se detecte al arrancar
/// aparece horas después, cuando el primer socio pone el dedo y no pasa nada.
/// </para>
/// </summary>
public sealed class ConfiguracionPruebas
{
    private static OpcionesAgente Valida() => new()
    {
        UrlServidor = "https://gimnasio.example.com",
        TokenLector = "12.clave-de-prueba",
        OrigenesPermitidos = { "https://gimnasio.example.com" },
    };

    [Fact]
    public void Una_configuracion_completa_pasa()
    {
        Valida().Validar();
    }

    [Fact]
    public void Sin_token_no_arranca()
    {
        var opciones = Valida();
        opciones.TokenLector = "";

        Assert.Throws<ValidationException>(opciones.Validar);
    }

    [Fact]
    public void Un_token_sin_el_gimnasio_delante_se_detecta_al_arrancar()
    {
        // Es el error de copiar y pegar más común: quedarse con la parte de
        // atrás de la clave. Sin esta comprobación, el fallo aparecería en el
        // primer 401, ya con el gimnasio abierto.
        var opciones = Valida();
        opciones.TokenLector = "clave-sin-el-numero-del-gimnasio";

        var fallo = Assert.Throws<ValidationException>(opciones.Validar);
        Assert.Contains("COMPLETA", fallo.Message);
    }

    [Fact]
    public void Una_direccion_que_no_es_una_url_se_detecta()
    {
        var opciones = Valida();
        opciones.UrlServidor = "migimnasio";

        Assert.Throws<ValidationException>(opciones.Validar);
    }

    [Fact]
    public void Sin_origenes_permitidos_no_arranca()
    {
        // Sin esta lista, CUALQUIER página abierta en ese equipo podría
        // pedirle capturas al lector. Que solo escuche en 127.0.0.1 no basta:
        // el navegador del propio equipo sí llega.
        var opciones = Valida();
        opciones.OrigenesPermitidos.Clear();

        var fallo = Assert.Throws<ValidationException>(opciones.Validar);
        Assert.Contains("OrigenesPermitidos", fallo.Message);
    }

    [Fact]
    public void Los_valores_por_defecto_son_los_documentados()
    {
        var opciones = new OpcionesAgente();

        Assert.Equal(9501, opciones.PuertoLocal);
        Assert.Equal(15, opciones.MinutosEntreSincronizaciones);
        Assert.True(opciones.VigilarPuerta);
        Assert.True(opciones.PermitirEntradaSinConexion);
    }
}
