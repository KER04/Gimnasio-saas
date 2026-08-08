using System.Runtime.InteropServices;

namespace AgenteLector.Zk;

/// <summary>
/// Enlace con <c>libzkfp.dll</c>, la librería del ZKFinger SDK de ZKTeco.
///
/// <para>
/// ESTE ES EL ÚNICO ARCHIVO DEL AGENTE ATADO AL HARDWARE. Todo lo demás —el
/// servidor local, la sincronización, el bucle de la puerta— trabaja contra
/// <see cref="ILectorHuella"/> y no sabe qué marca de lector hay debajo. Si
/// algún día se cambia de aparato, se reescribe esto y nada más.
/// </para>
///
/// <para>
/// <b>Aviso importante:</b> estas firmas están escritas contra la
/// documentación del ZKFinger SDK 5.x. No se han podido comprobar contra la
/// DLL instalada, porque el SDK solo existe para Windows y necesita el lector
/// conectado. Si al arrancar salta un <see cref="EntryPointNotFoundException"/>
/// o los tamaños de los búferes no cuadran, es AQUÍ donde hay que mirar:
/// abre la DLL con <c>dumpbin /exports libzkfp.dll</c> y compara. Ningún
/// otro archivo debería necesitar cambios.
/// </para>
///
/// <para>
/// La DLL es de 32 o 64 bits según el instalador del SDK. El proyecto debe
/// compilarse para la MISMA arquitectura o la carga falla con un
/// <see cref="BadImageFormatException"/> que no dice gran cosa; ver el
/// <c>PlatformTarget</c> del .csproj.
/// </para>
/// </summary>
internal static class ZkFingerInterop
{
    private const string Libreria = "libzkfp.dll";

    /// <summary>Código de retorno de éxito. Todo lo demás es un fallo.</summary>
    public const int Ok = 0;

    // --- Ciclo de vida de la librería ---

    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_Init();

    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_Terminate();

    // --- El aparato ---

    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_GetDeviceCount();

    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern IntPtr ZKFPM_OpenDevice(int indice);

    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_CloseDevice(IntPtr dispositivo);

    /// <summary>
    /// Parámetros del aparato. Los que interesan: 1 = ancho de la imagen,
    /// 2 = alto. Se piden para saber cuánto búfer reservar; no se guarda
    /// ninguna imagen, solo hace falta el tamaño para la llamada de captura.
    /// </summary>
    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_GetParameters(
        IntPtr dispositivo, int codigo, byte[] valor, ref int tamano);

    /// <summary>
    /// Espera a que haya un dedo y devuelve imagen y plantilla.
    ///
    /// <para>
    /// Es BLOQUEANTE con un tiempo de espera corto interno: devuelve un
    /// código de "no hay dedo" enseguida si no hay nadie tocando el sensor.
    /// Por eso el bucle de la puerta puede llamarla en rueda sin quemar la
    /// CPU, y por eso la captura de enrolamiento tiene que reintentar.
    /// </para>
    /// </summary>
    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_AcquireFingerprint(
        IntPtr dispositivo,
        byte[] imagen, uint tamanoImagen,
        byte[] plantilla, ref int tamanoPlantilla);

    // --- Base de plantillas en memoria (la comparación 1:N) ---

    /// <summary>
    /// Crea el índice en memoria contra el que se identifica. Es cosa del
    /// SDK y no una estructura nuestra: el algoritmo de comparación es suyo.
    /// </summary>
    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern IntPtr ZKFPM_DBInit();

    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_DBFree(IntPtr baseDatos);

    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_DBClear(IntPtr baseDatos);

    /// <param name="id">
    /// Identificador que devolverá <see cref="ZKFPM_DBIdentify"/> al
    /// reconocer esta plantilla. El agente mete aquí el id de la HUELLA, no
    /// el del cliente: un socio puede tener varios dedos y hay que poder
    /// distinguir cuál leyó.
    /// </param>
    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_DBAdd(
        IntPtr baseDatos, int id, byte[] plantilla, int tamano);

    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_DBDel(IntPtr baseDatos, int id);

    /// <summary>
    /// Comparación 1:N. Esto es lo que hace que el check-in sea instantáneo y
    /// siga funcionando sin internet.
    /// </summary>
    /// <param name="puntuacion">
    /// Cuánto se parece. Cuanto más alto, más seguro. El SDK trae un umbral
    /// por defecto y solo devuelve éxito si se supera.
    /// </param>
    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_DBIdentify(
        IntPtr baseDatos, byte[] plantilla, int tamano,
        ref int id, ref int puntuacion);

    /// <summary>
    /// Compara DOS plantillas y devuelve la puntuación (no un código de
    /// error: el valor de retorno ES la puntuación).
    ///
    /// <para>
    /// El agente la usa para calcular la CALIDAD de un enrolamiento: si las
    /// tres muestras del mismo dedo se parecen mucho entre sí, la captura fue
    /// buena; si no, el socio movió el dedo o el sensor está sucio. Ver
    /// <see cref="LectorHuella"/>.
    /// </para>
    /// </summary>
    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_DBMatch(
        IntPtr baseDatos,
        byte[] plantilla1, int tamano1,
        byte[] plantilla2, int tamano2);

    /// <summary>
    /// Funde tres capturas del mismo dedo en la plantilla de REGISTRO.
    ///
    /// <para>
    /// Por esto el enrolamiento pide el dedo tres veces y no una: una sola
    /// captura sirve para verificar, pero como plantilla de registro es peor
    /// —recoge la parte del dedo que tocó el sensor esa vez y nada más—, y el
    /// socio acaba peleándose con el lector cada mañana.
    /// </para>
    /// </summary>
    [DllImport(Libreria, CallingConvention = CallingConvention.StdCall)]
    public static extern int ZKFPM_DBMerge(
        IntPtr baseDatos,
        byte[] plantilla1, byte[] plantilla2, byte[] plantilla3,
        byte[] plantillaRegistro, ref int tamanoRegistro);
}
