using Microsoft.Extensions.Logging;

namespace AgenteLector.Zk;

/// <summary>Una captura suelta del sensor.</summary>
/// <param name="Plantilla">Bytes de la plantilla que devolvió el SDK.</param>
public readonly record struct Captura(byte[] Plantilla);

/// <summary>Plantilla de registro, lista para enviar al servidor.</summary>
/// <param name="Plantilla">Las tres muestras fundidas.</param>
/// <param name="Calidad">0-100. Ver <see cref="LectorHuella.Enrolar"/>.</param>
public readonly record struct Enrolamiento(byte[] Plantilla, int Calidad);

/// <summary>Alguien reconocido en la puerta.</summary>
/// <param name="HuellaId">Id de la HUELLA, no del cliente.</param>
public readonly record struct Identificacion(int HuellaId, int Puntuacion);

/// <summary>
/// El lector, sin que el resto del agente sepa de qué marca es.
///
/// <para>
/// Existe como interfaz por una razón práctica y no por ceremonia: permite
/// arrancar el agente con un lector FALSO (<c>LectorSimulado</c>) y probar el
/// servidor local, la sincronización y el bucle de la puerta en un equipo sin
/// aparato. Es lo que hace que se pueda desarrollar esto sin tener el ZK-9500
/// delante todo el rato.
/// </para>
/// </summary>
public interface ILectorHuella : IDisposable
{
    /// <summary>Hay un aparato abierto y respondiendo.</summary>
    bool Conectado { get; }

    string Modelo { get; }

    /// <summary>
    /// Intenta leer un dedo. Devuelve <c>null</c> si no hay nadie tocando el
    /// sensor: es la respuesta NORMAL la mayor parte del tiempo, no un error.
    /// </summary>
    Captura? Intentar();

    /// <summary>Vacía el índice de comparación y lo llena de nuevo.</summary>
    void CargarPlantillas(IReadOnlyCollection<(int HuellaId, byte[] Plantilla)> plantillas);

    /// <summary>Compara contra todo lo cargado. <c>null</c> = no es nadie.</summary>
    Identificacion? Identificar(byte[] plantilla);

    /// <summary>Puntuación entre dos plantillas. Se usa para medir calidad.</summary>
    int Comparar(byte[] a, byte[] b);

    /// <summary>Funde tres muestras en la plantilla de registro.</summary>
    byte[] Fundir(byte[] a, byte[] b, byte[] c);
}

/// <summary>
/// El ZK-9500 de verdad, a través del ZKFinger SDK.
///
/// <para>
/// <b>Un solo hilo.</b> La librería del SDK no promete ser segura entre
/// hilos, y de todas formas el aparato es uno: dos partes del agente no
/// pueden estar leyendo a la vez. Todos los métodos que tocan la DLL toman el
/// mismo cerrojo. Quien coordina quién manda —el bucle de la puerta o un
/// enrolamiento en curso— es <c>TurnoDelLector</c>, no esta clase.
/// </para>
/// </summary>
public sealed class LectorHuella : ILectorHuella
{
    /// <summary>
    /// Tamaño del búfer de plantilla. El SDK documenta 2048 como máximo; se
    /// reserva eso y se recorta a lo que diga la llamada.
    /// </summary>
    private const int TamanoPlantilla = 2048;

    private readonly ILogger<LectorHuella> _log;
    private readonly object _cerrojo = new();

    private IntPtr _dispositivo = IntPtr.Zero;
    private IntPtr _baseDatos = IntPtr.Zero;
    private byte[] _bufferImagen = Array.Empty<byte>();
    private bool _libreriaIniciada;
    private bool _desechado;

    public LectorHuella(ILogger<LectorHuella> log)
    {
        _log = log;
    }

    public bool Conectado => _dispositivo != IntPtr.Zero;

    public string Modelo => "ZKTeco ZK-9500";

    /// <summary>
    /// Abre el aparato. Devuelve <c>false</c> si no hay ninguno, sin lanzar:
    /// que no haya lector es una situación corriente (alguien abrió el agente
    /// en un equipo sin aparato) y el agente tiene que seguir en pie para
    /// poder decirlo por su servidor local.
    /// </summary>
    public bool Abrir()
    {
        lock (_cerrojo)
        {
            if (_desechado)
            {
                return false;
            }
            if (Conectado)
            {
                return true;
            }

            try
            {
                if (!_libreriaIniciada)
                {
                    var inicio = ZkFingerInterop.ZKFPM_Init();
                    if (inicio != ZkFingerInterop.Ok)
                    {
                        _log.LogError("No se pudo iniciar el SDK del lector (código {Codigo}).", inicio);
                        return false;
                    }
                    _libreriaIniciada = true;
                }

                var cuantos = ZkFingerInterop.ZKFPM_GetDeviceCount();
                if (cuantos <= 0)
                {
                    _log.LogInformation("No hay ningún lector conectado a este equipo.");
                    return false;
                }

                _dispositivo = ZkFingerInterop.ZKFPM_OpenDevice(0);
                if (_dispositivo == IntPtr.Zero)
                {
                    _log.LogError("El lector está conectado pero no se pudo abrir.");
                    return false;
                }

                _bufferImagen = new byte[TamanoDeImagen()];
                _baseDatos = ZkFingerInterop.ZKFPM_DBInit();
                if (_baseDatos == IntPtr.Zero)
                {
                    _log.LogError("No se pudo crear el índice de comparación del SDK.");
                    CerrarDispositivo();
                    return false;
                }

                _log.LogInformation("Lector abierto ({Modelo}).", Modelo);
                return true;
            }
            catch (DllNotFoundException)
            {
                // El SDK no está instalado. Es el fallo más probable en una
                // instalación nueva y merece un mensaje que se entienda.
                _log.LogError(
                    "Falta libzkfp.dll: no está instalado el ZKFinger SDK de ZKTeco. " +
                    "Instálalo desde el CD del lector o desde la web del fabricante.");
                return false;
            }
            catch (BadImageFormatException)
            {
                _log.LogError(
                    "libzkfp.dll es de otra arquitectura que este programa (32 vs 64 bits). " +
                    "Reinstala el SDK de la misma arquitectura, o recompila el agente.");
                return false;
            }
        }
    }

    /// <summary>
    /// Ancho x alto de la imagen del sensor. No se guarda ninguna imagen,
    /// pero la llamada de captura exige un búfer donde ponerla.
    /// </summary>
    private int TamanoDeImagen()
    {
        const int CodigoAncho = 1;
        const int CodigoAlto = 2;

        var ancho = LeerParametro(CodigoAncho);
        var alto = LeerParametro(CodigoAlto);

        // Si el aparato no contesta, se reserva el tamaño del ZK-9500
        // (256x360). Pasarse no cuesta nada; quedarse corto corrompe memoria.
        return ancho > 0 && alto > 0 ? ancho * alto : 256 * 360;
    }

    private int LeerParametro(int codigo)
    {
        var buffer = new byte[4];
        var tamano = buffer.Length;
        var resultado = ZkFingerInterop.ZKFPM_GetParameters(_dispositivo, codigo, buffer, ref tamano);
        return resultado == ZkFingerInterop.Ok ? BitConverter.ToInt32(buffer, 0) : 0;
    }

    public Captura? Intentar()
    {
        lock (_cerrojo)
        {
            if (!Conectado)
            {
                return null;
            }

            var plantilla = new byte[TamanoPlantilla];
            var tamano = plantilla.Length;
            var resultado = ZkFingerInterop.ZKFPM_AcquireFingerprint(
                _dispositivo, _bufferImagen, (uint)_bufferImagen.Length, plantilla, ref tamano);

            if (resultado != ZkFingerInterop.Ok || tamano <= 0)
            {
                // Lo habitual: no hay ningún dedo puesto. No se registra nada
                // ni se avisa de nada; pasa cientos de veces por minuto.
                return null;
            }

            return new Captura(plantilla[..tamano]);
        }
    }

    public void CargarPlantillas(IReadOnlyCollection<(int HuellaId, byte[] Plantilla)> plantillas)
    {
        lock (_cerrojo)
        {
            if (_baseDatos == IntPtr.Zero)
            {
                return;
            }

            ZkFingerInterop.ZKFPM_DBClear(_baseDatos);

            var rechazadas = 0;
            foreach (var (id, plantilla) in plantillas)
            {
                var resultado = ZkFingerInterop.ZKFPM_DBAdd(_baseDatos, id, plantilla, plantilla.Length);
                if (resultado != ZkFingerInterop.Ok)
                {
                    rechazadas++;
                }
            }

            if (rechazadas > 0)
            {
                // No se corta: las demás sirven. Pero hay que saberlo, porque
                // significa que a esos socios el lector no los va a reconocer
                // y van a llegar al mostrador sin entender por qué.
                _log.LogWarning(
                    "El SDK rechazó {Rechazadas} de {Total} plantillas. Esos socios tendrán " +
                    "que entrar por cédula hasta que se les vuelva a tomar la huella.",
                    rechazadas, plantillas.Count);
            }

            _log.LogInformation(
                "Índice cargado con {Cuantas} huellas.", plantillas.Count - rechazadas);
        }
    }

    public Identificacion? Identificar(byte[] plantilla)
    {
        lock (_cerrojo)
        {
            if (_baseDatos == IntPtr.Zero)
            {
                return null;
            }

            var id = 0;
            var puntuacion = 0;
            var resultado = ZkFingerInterop.ZKFPM_DBIdentify(
                _baseDatos, plantilla, plantilla.Length, ref id, ref puntuacion);

            return resultado == ZkFingerInterop.Ok ? new Identificacion(id, puntuacion) : null;
        }
    }

    public int Comparar(byte[] a, byte[] b)
    {
        lock (_cerrojo)
        {
            if (_baseDatos == IntPtr.Zero)
            {
                return 0;
            }
            return ZkFingerInterop.ZKFPM_DBMatch(_baseDatos, a, a.Length, b, b.Length);
        }
    }

    public byte[] Fundir(byte[] a, byte[] b, byte[] c)
    {
        lock (_cerrojo)
        {
            if (_baseDatos == IntPtr.Zero)
            {
                throw new InvalidOperationException("El lector no está abierto.");
            }

            var registro = new byte[TamanoPlantilla];
            var tamano = registro.Length;
            var resultado = ZkFingerInterop.ZKFPM_DBMerge(_baseDatos, a, b, c, registro, ref tamano);

            if (resultado != ZkFingerInterop.Ok || tamano <= 0)
            {
                throw new LectorException(
                    "Las tres lecturas no encajan entre sí. Asegúrate de que es el mismo dedo " +
                    "y de ponerlo igual las tres veces.");
            }

            return registro[..tamano];
        }
    }

    private void CerrarDispositivo()
    {
        if (_dispositivo != IntPtr.Zero)
        {
            ZkFingerInterop.ZKFPM_CloseDevice(_dispositivo);
            _dispositivo = IntPtr.Zero;
        }
    }

    public void Dispose()
    {
        lock (_cerrojo)
        {
            if (_desechado)
            {
                return;
            }
            _desechado = true;

            if (_baseDatos != IntPtr.Zero)
            {
                ZkFingerInterop.ZKFPM_DBFree(_baseDatos);
                _baseDatos = IntPtr.Zero;
            }
            CerrarDispositivo();
            if (_libreriaIniciada)
            {
                ZkFingerInterop.ZKFPM_Terminate();
                _libreriaIniciada = false;
            }
        }
    }
}

/// <summary>Fallo del lector que se le puede enseñar a una persona.</summary>
public sealed class LectorException : Exception
{
    public LectorException(string mensaje) : base(mensaje) { }
}
