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

    /// <summary>
    /// Qué devolverá <see cref="Intentar"/> mientras no haya guion. Se usa
    /// para el caso simple: "hay un dedo puesto" o "no hay ninguno".
    /// </summary>
    public byte[]? ProximaCaptura { get; set; }

    /// <summary>Si <see cref="Intentar"/> consume la captura o la repite.</summary>
    public bool ConsumirCaptura { get; set; } = true;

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

    /// <summary>Reconoce por igualdad exacta: basta para probar el flujo.</summary>
    public Identificacion? Identificar(byte[] plantilla)
    {
        lock (_cerrojo)
        {
            foreach (var (id, guardada) in _indice)
            {
                if (guardada.AsSpan().SequenceEqual(plantilla))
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
