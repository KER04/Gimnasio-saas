using System.ComponentModel.DataAnnotations;

namespace AgenteLector;

/// <summary>
/// Lo que hay que configurar en cada mostrador. Vive en <c>config.json</c>,
/// junto al ejecutable, para que se pueda editar con el Bloc de notas: quien
/// instala esto en un gimnasio no va a recompilar nada.
/// </summary>
public sealed class OpcionesAgente
{
    public const string Seccion = "Agente";

    /// <summary>
    /// Dirección del sistema, la misma que se escribe en el navegador.
    /// Ejemplo: <c>https://migimnasio.up.railway.app</c>.
    /// </summary>
    [Required(ErrorMessage = "Falta UrlServidor en config.json.")]
    public string UrlServidor { get; set; } = "";

    /// <summary>
    /// La clave que dio la pantalla de lectores al registrar este equipo.
    /// Tiene la forma <c>12.xxxxx</c>: el número de delante es el gimnasio.
    /// </summary>
    [Required(ErrorMessage = "Falta TokenLector en config.json.")]
    public string TokenLector { get; set; } = "";

    /// <summary>
    /// Cada cuánto se vuelven a bajar las plantillas.
    ///
    /// <para>
    /// Quince minutos es el retraso máximo con el que un socio recién
    /// enrolado puede entrar por la puerta. Bajarlo mucho no mejora gran cosa
    /// y multiplica las peticiones de todos los mostradores del gimnasio;
    /// subirlo deja al recién inscrito golpeando el sensor sin entender nada.
    /// El enrolamiento, además, fuerza una sincronización inmediata.
    /// </para>
    /// </summary>
    [Range(1, 240)]
    public int MinutosEntreSincronizaciones { get; set; } = 15;

    /// <summary>
    /// Puerto del servidor local con el que habla la pantalla del navegador.
    /// Solo escucha en 127.0.0.1: no se puede llegar desde otro equipo.
    /// </summary>
    [Range(1024, 65535)]
    public int PuertoLocal { get; set; } = 9501;

    /// <summary>
    /// Orígenes que pueden llamar al servidor local. Es el dominio del
    /// gimnasio en el navegador.
    ///
    /// <para>
    /// Sin esto, CUALQUIER página web abierta en ese equipo podría pedirle
    /// capturas al lector. Que solo escuche en 127.0.0.1 no basta: el
    /// navegador del propio equipo sí llega.
    /// </para>
    /// </summary>
    public List<string> OrigenesPermitidos { get; set; } = new();

    /// <summary>
    /// Si el agente vigila la puerta por su cuenta. Se apaga en el equipo de
    /// la oficina, donde el lector está solo para enrolar y no para dejar
    /// pasar a nadie.
    /// </summary>
    public bool VigilarPuerta { get; set; } = true;

    /// <summary>
    /// Qué hacer cuando se cae internet y no se puede preguntar al servidor
    /// si el socio está al día.
    ///
    /// <para>
    /// Por defecto se le deja pasar y la entrada se guarda para contarla
    /// después. Con la fila en la puerta a las seis de la mañana, dejar fuera
    /// a socios que están al día porque se cayó la red hace más daño que
    /// dejar pasar a alguno vencido durante el rato que dure el corte.
    /// Ponerlo en <c>false</c> invierte la decisión: nadie entra por huella
    /// mientras no haya conexión, y hay que atenderlos en el mostrador.
    /// </para>
    /// </summary>
    public bool PermitirEntradaSinConexion { get; set; } = true;

    [Range(1, 120)]
    public int SegundosEsperaServidor { get; set; } = 20;

    /// <summary>
    /// Cuánto se calla el agente tras reconocer a alguien, para no volver a
    /// leer el mismo dedo que sigue apoyado en el sensor. No sustituye al
    /// antipassback del servidor —ese es la regla de negocio, esta es solo
    /// evitar el rebote del sensor—, pero ahorra peticiones inútiles.
    /// </summary>
    [Range(1, 60)]
    public int SegundosTrasReconocer { get; set; } = 5;

    public void Validar()
    {
        var contexto = new ValidationContext(this);
        Validator.ValidateObject(this, contexto, validateAllProperties: true);

        if (!Uri.TryCreate(UrlServidor, UriKind.Absolute, out var url) ||
            (url.Scheme != Uri.UriSchemeHttps && url.Scheme != Uri.UriSchemeHttp))
        {
            throw new ValidationException(
                $"UrlServidor no es una dirección válida: \"{UrlServidor}\". " +
                "Debe empezar por https:// y ser la misma que escribes en el navegador.");
        }

        if (!TokenLector.Contains('.'))
        {
            // Se detecta aquí y no en el primer 401: es el error de copiar y
            // pegar más común, y así se dice al arrancar y no dos horas
            // después, cuando el primer socio ponga el dedo.
            throw new ValidationException(
                "TokenLector no tiene la forma esperada. Copia la clave COMPLETA que dio la " +
                "pantalla de lectores, incluido el número y el punto del principio.");
        }

        if (OrigenesPermitidos.Count == 0)
        {
            throw new ValidationException(
                "Falta OrigenesPermitidos en config.json. Pon la dirección con la que abres el " +
                "sistema en el navegador; sin eso, la pantalla de enrolamiento no podrá usar el " +
                "lector y cualquier otra página sí podría.");
        }
    }
}
