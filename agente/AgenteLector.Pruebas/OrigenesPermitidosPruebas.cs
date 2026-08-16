using AgenteLector;
using Xunit;

namespace AgenteLector.Pruebas;

/// <summary>
/// Quién puede hablar con el lector.
///
/// La mitad de estas pruebas comprueban que algo NO se permite, y son las
/// importantes: un comodín demasiado abierto no produce ningún error, ningún
/// aviso y ningún síntoma. Simplemente deja entrar a quien no debe.
/// </summary>
public class OrigenesPermitidosPruebas
{
    private static OrigenesPermitidos Con(params string[] entradas) => new(entradas);

    [Fact]
    public void Una_direccion_exacta_se_permite()
    {
        var origenes = Con("https://www.trainessfit.com");
        Assert.True(origenes.Permite("https://www.trainessfit.com"));
    }

    [Fact]
    public void Otra_direccion_no()
    {
        var origenes = Con("https://www.trainessfit.com");
        Assert.False(origenes.Permite("https://otro.sitio.com"));
    }

    [Theory]
    [InlineData("https://prueba.trainessfit.com")]
    [InlineData("https://power-fit.trainessfit.com")]
    [InlineData("https://PRUEBA.TRAINESSFIT.COM")]
    public void El_comodin_cubre_cualquier_gimnasio(string origen)
    {
        var origenes = Con("https://*.trainessfit.com");
        Assert.True(origenes.Permite(origen));
    }

    [Fact]
    public void Un_dominio_que_solo_TERMINA_igual_no_pasa()
    {
        // El ataque clásico: `trainessfit.com.atacante.com` acaba en
        // "trainessfit.com" si se compara como texto suelto. Cualquiera
        // registra ese dominio y se pone a pedirle huellas al lector.
        var origenes = Con("https://*.trainessfit.com");
        Assert.False(origenes.Permite("https://trainessfit.com.atacante.com"));
        Assert.False(origenes.Permite("https://malo-trainessfit.com"));
    }

    [Fact]
    public void Sin_cifrar_no_pasa()
    {
        // El comodín se escribe con https. Aceptar http dejaría el tráfico
        // del lector a merced de cualquiera en la misma red del gimnasio.
        var origenes = Con("https://*.trainessfit.com");
        Assert.False(origenes.Permite("http://prueba.trainessfit.com"));
    }

    [Fact]
    public void El_dominio_desnudo_no_es_un_gimnasio()
    {
        var origenes = Con("https://*.trainessfit.com");
        Assert.False(origenes.Permite("https://trainessfit.com"));
    }

    [Fact]
    public void Un_puerto_distinto_no_pasa()
    {
        var origenes = Con("https://*.trainessfit.com");
        Assert.False(origenes.Permite("https://prueba.trainessfit.com:8443"));
    }

    [Fact]
    public void Conviven_el_comodin_y_las_direcciones_sueltas()
    {
        // `www` no cuelga del comodín en la práctica -sí lo hace-, pero el
        // caso real es tener además localhost mientras se prueba.
        var origenes = Con("https://*.trainessfit.com", "http://localhost:4200");
        Assert.True(origenes.Permite("https://prueba.trainessfit.com"));
        Assert.True(origenes.Permite("http://localhost:4200"));
        Assert.False(origenes.Permite("http://localhost:5000"));
    }

    [Fact]
    public void La_barra_final_de_una_errata_no_deja_sin_lector_al_mostrador()
    {
        // El navegador manda el origen sin barra. Si alguien la escribe en el
        // archivo, la comparación fallaría por un carácter y el lector
        // dejaría de responder sin ninguna pista.
        var origenes = Con("https://www.trainessfit.com/");
        Assert.True(origenes.Permite("https://www.trainessfit.com"));
    }

    [Fact]
    public void Sin_origen_no_se_permite_nada()
    {
        var origenes = Con("https://*.trainessfit.com");
        Assert.False(origenes.Permite(null));
        Assert.False(origenes.Permite(""));
        Assert.False(origenes.Permite("   "));
    }

    [Fact]
    public void Una_lista_vacia_no_permite_a_nadie()
    {
        // Falla cerrado. La configuración ya exige que la lista no venga
        // vacía, pero esto no puede depender de que esa validación siga ahí.
        var origenes = Con();
        Assert.False(origenes.Permite("https://prueba.trainessfit.com"));
    }
}
