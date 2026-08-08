using System.Security.Cryptography;

namespace AgenteLector.Zk;

/// <summary>
/// Un lector de mentira, para poder desarrollar y probar sin el aparato.
///
/// <para>
/// No es código de adorno: sin él, ni el servidor local, ni la
/// sincronización, ni el bucle de la puerta, ni la cola sin conexión se
/// podrían ejecutar nunca fuera de un Windows con el ZK-9500 enchufado. Con
/// él, todo eso se prueba en cualquier máquina y lo único que queda sin
/// verificar es lo que de verdad depende del hardware: el SDK.
/// </para>
///
/// <para>
/// Se activa con <c>--simulado</c> al arrancar. NUNCA se enciende solo: un
/// mostrador que creyera estar leyendo huellas cuando en realidad está
/// inventándoselas sería mucho peor que uno que dice que no hay lector.
/// </para>
/// </summary>
public sealed class LectorSimulado : ILectorHuella
{
    private readonly object _cerrojo = new();
    private readonly Dictionary<int, byte[]> _indice = new();

    private readonly Queue<byte[]?> _guion = new();
    private byte[]? _dedoInventado;
    private int _lecturasSeguidas;

    /// <summary>
    /// Qué devolverá <see cref="Intentar"/> mientras no haya guion. Se usa
    /// para el caso simple: "hay un dedo puesto" o "no hay ninguno".
    /// </summary>
    public byte[]? ProximaCaptura { get; set; }

    /// <summary>Si <see cref="Intentar"/> consume la captura o la repite.</summary>
    public bool ConsumirCaptura { get; set; } = true;

    /// <summary>
    /// Inventa un dedo que se apoya y se levanta solo, para poder recorrer el
    /// enrolamiento entero desde el navegador sin tener el aparato.
    ///
    /// <para>
    /// Lo enciende <c>--simulado</c> al arrancar la aplicación. Las pruebas lo
    /// dejan apagado y usan <see cref="Guionizar"/>, porque una prueba que
    /// dependiera de un dedo apareciendo solo no comprobaría nada.
    /// </para>
    ///
    /// <para>
    /// El "dedo" es siempre el MISMO dentro de una ejecución: así las tres
    /// muestras encajan entre sí y el enrolamiento termina, igual que con una
    /// persona que pone bien el dedo.
    /// </para>
    /// </summary>
    public bool Automatico { get; set; }

    public bool Conectado { get; set; } = true;

    public string Modelo => "Lector simulado (sin aparato)";

    /// <summary>
    /// Escribe lo que va a "ver" el sensor, lectura a lectura, en orden.
    /// <c>null</c> significa que en ese momento no hay ningún dedo.
    ///
    /// <para>
    /// Hace falta esa distinción: el enrolamiento espera a que la persona
    /// LEVANTE el dedo entre muestra y muestra, y sin poder representar ese
    /// hueco no se puede probar. Con un dedo eternamente apoyado, el agente
    /// se queda esperando -- que es exactamente lo que debe hacer.
    /// </para>
    /// </summary>
    public void Guionizar(params byte[]?[] lecturas)
    {
        lock (_cerrojo)
        {
            _guion.Clear();
            foreach (var lectura in lecturas)
            {
                _guion.Enqueue(lectura);
            }
        }
    }

    public Captura? Intentar()
    {
        lock (_cerrojo)
        {
            if (!Conectado)
            {
                return null;
            }

            if (_guion.Count > 0)
            {
                var lectura = _guion.Dequeue();
                return lectura is null ? null : new Captura(lectura);
            }

            if (Automatico)
            {
                return DedoQueSeApoyaYSeLevanta();
            }

            if (ProximaCaptura is null)
            {
                return null;
            }
            var plantilla = ProximaCaptura;
            if (ConsumirCaptura)
            {
                ProximaCaptura = null;
            }
            return new Captura(plantilla);
        }
    }

    /// <summary>
    /// Una lectura de cada dos. El hueco es el dedo levantado, y hace falta:
    /// el enrolamiento espera a que se levante entre muestra y muestra, así
    /// que un dedo eternamente apoyado no completaría nunca las tres.
    /// </summary>
    private Captura? DedoQueSeApoyaYSeLevanta()
    {
        _dedoInventado ??= RandomNumberGenerator.GetBytes(64);
        _lecturasSeguidas++;
        return _lecturasSeguidas % 2 == 1 ? new Captura(_dedoInventado) : null;
    }

    public void CargarPlantillas(IReadOnlyCollection<(int HuellaId, byte[] Plantilla)> plantillas)
    {
        lock (_cerrojo)
        {
            _indice.Clear();
            foreach (var (id, plantilla) in plantillas)
            {
                _indice[id] = plantilla;
            }
        }
    }

    /// <summary>
    /// Reconoce una captura contra lo cargado.
    ///
    /// <para>
    /// Acepta dos formas de coincidir, y la segunda es la que importa: lo
    /// guardado no es la captura sino la plantilla de REGISTRO, que sale de
    /// fundir tres muestras (aquí, el resumen SHA-256 de una de ellas). Sin
    /// esa segunda comparación, el simulado nunca reconocería a quien él
    /// mismo acaba de enrolar, y el bucle de la puerta —lo que de verdad
    /// interesa probar sin aparato— no se podría recorrer nunca.
    /// </para>
    /// </summary>
    public Identificacion? Identificar(byte[] plantilla)
    {
        var comoRegistro = SHA256.HashData(plantilla);

        lock (_cerrojo)
        {
            foreach (var (id, guardada) in _indice)
            {
                if (guardada.AsSpan().SequenceEqual(plantilla) ||
                    guardada.AsSpan().SequenceEqual(comoRegistro))
                {
                    return new Identificacion(id, 90);
                }
            }
            return null;
        }
    }

    public int Comparar(byte[] a, byte[] b) => a.AsSpan().SequenceEqual(b) ? 120 : 10;

    public byte[] Fundir(byte[] a, byte[] b, byte[] c)
    {
        if (!a.AsSpan().SequenceEqual(b) || !a.AsSpan().SequenceEqual(c))
        {
            throw new LectorException(
                "Las tres lecturas no encajan entre sí. Asegúrate de que es el mismo dedo " +
                "y de ponerlo igual las tres veces.");
        }
        // Se devuelve algo distinto de las muestras, como hace el SDK: la
        // plantilla de registro no es ninguna de las tres.
        return SHA256.HashData(a);
    }

    public void Dispose() { }
}
