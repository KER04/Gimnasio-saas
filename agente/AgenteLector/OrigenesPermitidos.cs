namespace AgenteLector;

/// <summary>
/// Decide qué páginas pueden hablar con el lector.
///
/// <para>
/// Admite direcciones exactas (<c>https://www.trainessfit.com</c>) y
/// comodines de subdominio (<c>https://*.trainessfit.com</c>). El comodín
/// existe porque cada gimnasio entra por el suyo: con una lista literal, dar
/// de alta un gimnasio obligaría a editar el archivo de CADA mostrador, y el
/// día que se olvide el lector deja de responder sin decir por qué.
/// </para>
///
/// <para>
/// Es una clase aparte y no un lambda dentro de <c>Program.cs</c> a
/// propósito: esto es una decisión de SEGURIDAD, y aquí se puede probar sin
/// levantar un servidor. Que el comodín no acepte de más no se puede
/// comprobar mirando el código —un ancla que falta no rompe nada visible—,
/// así que se comprueba con pruebas.
/// </para>
/// </summary>
public sealed class OrigenesPermitidos
{
    private readonly HashSet<string> _exactos =
        new(StringComparer.OrdinalIgnoreCase);

    private readonly List<Uri> _comodines = new();

    public OrigenesPermitidos(IEnumerable<string> entradas)
    {
        foreach (var entrada in entradas ?? Enumerable.Empty<string>())
        {
            var limpia = Normalizar(entrada);
            if (limpia.Length == 0)
            {
                continue;
            }

            if (limpia.Contains("*."))
            {
                // "https://*.trainessfit.com" -> se guarda "https://trainessfit.com"
                // y lo que se exige después es un subdominio POR DEBAJO de ese.
                if (Uri.TryCreate(limpia.Replace("*.", ""), UriKind.Absolute, out var baseUri))
                {
                    _comodines.Add(baseUri);
                }
                continue;
            }

            _exactos.Add(limpia);
        }
    }

    /// <summary>¿Puede esta página pedirle cosas al lector?</summary>
    public bool Permite(string? origen)
    {
        var limpio = Normalizar(origen);
        if (limpio.Length == 0)
        {
            return false;
        }

        if (_exactos.Contains(limpio))
        {
            return true;
        }

        if (!Uri.TryCreate(limpio, UriKind.Absolute, out var candidato))
        {
            return false;
        }

        foreach (var baseUri in _comodines)
        {
            if (EsSubdominioDe(candidato, baseUri))
            {
                return true;
            }
        }

        return false;
    }

    /// <summary>
    /// ¿<paramref name="candidato"/> cuelga de <paramref name="baseUri"/>?
    ///
    /// <para>
    /// Se comparan esquema y puerto además del nombre, y el nombre tiene que
    /// terminar en "<c>.dominio</c>" con algo delante. Los tres detalles
    /// importan:
    /// </para>
    /// <list type="bullet">
    ///   <item>El PUNTO impide que <c>trainessfit.com.atacante.com</c> pase
    ///   por bueno: termina igual, pero no cuelga de ahí.</item>
    ///   <item>El ESQUEMA impide que valga por <c>http://</c> sin cifrar.</item>
    ///   <item>Exigir algo delante deja fuera el dominio desnudo, que no es
    ///   un gimnasio.</item>
    /// </list>
    /// </summary>
    private static bool EsSubdominioDe(Uri candidato, Uri baseUri)
    {
        if (!string.Equals(candidato.Scheme, baseUri.Scheme, StringComparison.OrdinalIgnoreCase))
        {
            return false;
        }

        if (candidato.Port != baseUri.Port)
        {
            return false;
        }

        var sufijo = '.' + baseUri.Host;
        return candidato.Host.Length > sufijo.Length
            && candidato.Host.EndsWith(sufijo, StringComparison.OrdinalIgnoreCase);
    }

    /// <summary>
    /// Un origen no lleva ruta ni barra final. El navegador manda
    /// <c>https://gim.trainessfit.com</c>; si en el archivo alguien escribe
    /// la barra, la comparación fallaría por un carácter y el mostrador se
    /// quedaría sin lector por una errata.
    /// </summary>
    private static string Normalizar(string? valor)
        => (valor ?? string.Empty).Trim().TrimEnd('/');
}
