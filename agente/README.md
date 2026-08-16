# Agente del lector de huellas

Programa que corre en el PC del mostrador y conecta el lector **ZKTeco
ZK-9500** con el sistema del gimnasio.

## Por qué existe

Un navegador no puede hablar con un lector USB. El ZK-9500 se maneja con el
SDK de ZKTeco, que es una librería de Windows, así que hace falta un programa
de escritorio que sí pueda. Este.

Hace tres cosas:

1. **Baja las huellas** del gimnasio y las tiene en memoria.
2. **Vigila la puerta**: reconoce a quien llega y le pregunta al servidor si
   puede pasar.
3. **Levanta un servidor en `127.0.0.1`** para que la pantalla de enrolamiento
   del navegador pueda tomar una huella nueva.

**Dónde se decide cada cosa.** El reconocimiento —quién es— es local e
instantáneo. La decisión —si puede pasar— es del servidor, que aplica
membresía y antipassback igual que en el mostrador. Partirlo así hace que el
check-in no dependa de la latencia pero las reglas de negocio sigan viviendo
en un solo sitio.

---

## Instalación

### 1. El SDK de ZKTeco

Instala el **ZKFinger SDK** para Windows (viene con el lector, o se descarga
de la web de ZKTeco). Sin él, `libzkfp.dll` no existe y el agente arranca pero
dice que no hay lector.

Apunta si es de **32 o 64 bits**: hace falta para el paso siguiente.

### 2. Compilar

```bash
# SDK de 32 bits (lo habitual)
dotnet publish AgenteLector -c Release -r win-x86 --self-contained false

# SDK de 64 bits
dotnet publish AgenteLector -c Release -r win-x64 --self-contained false
```

Tienen que coincidir. Un proceso de 64 bits no puede cargar una DLL de 32, y
el fallo es un `BadImageFormatException` que no dice de qué va.

### 3. Registrar el lector en el sistema

En el navegador: **Configuración › Lectores de huella › Registrar lector**.

Se registra el **computador**, no el aparato: lo que identifica a este lector
es el PC donde está enchufado.

Al guardar aparece una **clave**. Cópiala en ese momento: no se puede volver a
consultar, igual que una contraseña. Si se pierde, se genera otra — y hacerlo
deja fuera al equipo que tenía la anterior hasta que se le ponga la nueva.

Hazlo **desde el mismo computador** donde vas a instalar el agente, así pegas
la clave sin tener que llevarla de un lado a otro.

### 4. Configurar

Copia `config.example.json` a `config.json` y rellénalo:

```json
{
  "Agente": {
    "UrlServidor": "https://migimnasio.up.railway.app",
    "TokenLector": "12.la-clave-completa-que-te-dieron",
    "OrigenesPermitidos": ["https://migimnasio.up.railway.app"]
  }
}
```

| Campo | Qué es |
|---|---|
| `UrlServidor` | La misma dirección que escribes en el navegador |
| `TokenLector` | La clave **completa**, con el número y el punto del principio |
| `OrigenesPermitidos` | Quién puede pedirle capturas al lector. Admite comodín: `https://*.tudominio.com` |
| `VigilarPuerta` | `false` en el equipo de la oficina, donde el lector solo sirve para enrolar |
| `PermitirEntradaSinConexion` | Ver más abajo |

El agente **no arranca** si falta algo, y dice qué falta. Es deliberado:
arrancar a medias significa descubrir el problema cuando el primer socio ponga
el dedo.

### 5. Que arranque con Windows

Crea un acceso directo a `AgenteLector.exe` en:

```
shell:startup
```

(pégalo en el explorador de archivos y te lleva a la carpeta.)

---

## Comprobar que funciona

Abre en el navegador de ese equipo:

```
http://127.0.0.1:9501/estado
```

Debería responder algo así:

```json
{
  "lector_conectado": true,
  "modelo": "ZKTeco ZK-9500",
  "sede": "Sede Principal",
  "huellas_cargadas": 143,
  "ultima_sincronizacion": "2026-08-08T06:12:03-05:00",
  "entradas_pendientes": 0
}
```

- `lector_conectado: false` → el aparato no está enchufado, o falta el SDK.
- `huellas_cargadas: 0` → todavía no ha sincronizado, o la clave no vale
  (mira la consola: lo dice con todas las letras).

---

## Decisiones que conviene conocer

### Las plantillas viven solo en memoria

Son datos biométricos: dejarlas en un archivo del mostrador multiplica por
cada equipo el sitio donde alguien puede llevárselas. Apagar el programa las
borra y al arrancar se vuelven a pedir.

El precio es que un equipo recién encendido no reconoce a nadie hasta la
primera sincronización —unos segundos— y que sin internet **en ese momento**
no puede empezar a trabajar. Una vez cargadas, la caída de internet ya no
importa: el reconocimiento es local.

### Sin internet, se deja entrar

Por defecto (`PermitirEntradaSinConexion: true`) el agente deja pasar y guarda
la entrada para contarla cuando vuelva la conexión, con **su hora real**.

Es una decisión deliberada: con la fila en la puerta a las seis de la mañana,
dejar fuera a socios que están al día porque se cayó la red hace más daño que
dejar pasar a alguno vencido durante el rato que dure el corte. Si tu gimnasio
prefiere lo contrario, ponlo en `false` y nadie entra por huella sin conexión.

Lo que se guarda en disco mientras tanto es un número de cliente y una hora.
**Nada biométrico toca el disco nunca.**

### El enrolamiento pide el dedo tres veces

Lo exige el SDK para construir una plantilla de *registro*. Con una sola
captura se recoge la parte del dedo que tocó el sensor esa vez y nada más, y
el socio acaba peleándose con el lector cada mañana. La pantalla va diciendo
cuántas lleva.

### Enrolar tiene prioridad sobre la puerta

El aparato es uno. Mientras se enrola, la puerta no deja pasar a nadie
—unos segundos—. Al revés sería peor: el bucle de la puerta se comería las
muestras del enrolamiento y enrolar sería imposible en el equipo donde está el
lector.

### El navegador tiene que pedir permiso para llegar a `127.0.0.1`

Cuando la página es PÚBLICA (`https://gim.tudominio.com`) y llama a algo de
la red local, Chrome exige que el servidor local dé permiso explícito con la
cabecera `Access-Control-Allow-Private-Network`. El agente la manda, y solo a
los orígenes que CORS ya aprobó.

**No se ve en desarrollo**: allí la página es `localhost:4200`, que ya es red
local, y Chrome no pide nada. Aparece al estrenar el dominio real, y el
síntoma despista mucho: el agente funciona, registra asistencias y responde
por `curl`, pero el navegador insiste en que no hay lector.

Si vuelve a pasar, mira la consola. Un error que hable de *Private Network
Access* o de *local network* es esto; uno que hable de
`Access-Control-Allow-Origin` es que falta el dominio en
`OrigenesPermitidos`.

### El token no es el de una persona

Solo abre tres puertas: bajar las plantillas de su gimnasio, reportar una
entrada y reportar un intento fallido. Aunque alguien se llevara el PC del
mostrador, con esa clave no puede vender, ni cobrar, ni mirar la caja. Se
revoca dando de baja el lector, sin tocar a ninguna persona.

---

## Probarlo SIN el lector

Sirve para comprobar que el servidor, la clave del lector y la pantalla están
bien antes de meter el hardware en la ecuación. Si algo falla aquí, no es
culpa del SDK.

**1. Arranca el backend** (en su entorno virtual):

```bash
python manage.py runserver 0.0.0.0:8000
```

`0.0.0.0` y no `127.0.0.1`: si Django corre dentro de **WSL** y el agente en
Windows, son dos máquinas distintas para esto. Atado a `127.0.0.1`, Django
solo escucha dentro de WSL y el agente recibe "conexión rechazada".

Necesita `BIOMETRIA_KEY` en su `.env`, o los endpoints de biometría responden
503 diciéndolo. Generarla:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

**2. Registra un lector** en el navegador (Configuración › Lectores de huella)
y copia la clave.

**3. Escribe `config.local.json`** apuntando a tu servidor local. **No toques
`config.json`**: ese es el de producción y se queda como está.

```json
{
  "Agente": {
    "UrlServidor": "http://localhost:8000",
    "TokenLector": "la-clave-que-copiaste",
    "OrigenesPermitidos": ["http://localhost:4200"],
    "VigilarPuerta": true,
    "PuertoLocal": 9501
  }
}
```

El archivo tiene que estar **completo**: `--config` no se mezcla con
`config.json`, lo sustituye entero (ver *Los dos archivos*, más abajo). Si
falta algo, el agente lo dice al arrancar y no arranca.

`PuertoLocal` se deja en **9501** aunque sea el mismo de producción: el
frontend busca el agente en `127.0.0.1:9501` y ese número está fijo en el
código. Cambiarlo aquí no rompe el arranque —el agente levanta tan campante—
pero la pantalla de enrolamiento deja de encontrarlo, sin decir por qué. El
precio es que **no puedes tener los dos agentes corriendo a la vez**: el
segundo no podrá ocupar el puerto.

Pon `VigilarPuerta: false` si vas a usar `--simulado` para probar el
enrolamiento: el lector falso "ve" un dedo cada dos décimas y llenas la
asistencia de entradas. Con el lector de verdad, déjalo en `true`.

**4. Arranca el agente** apuntando a ese archivo:

```bash
# Con el lector de verdad conectado
dotnet run --project AgenteLector -- --config config.local.json

# Sin lector, con uno falso
dotnet run --project AgenteLector -- --config config.local.json --simulado
```

En la consola tiene que salir algo así:

```
Agente del lector escuchando en http://127.0.0.1:9501. Servidor: http://localhost:8000
Sincronizado con Sede Principal: 0 huellas.
```

Si en vez de eso sale que el servidor no acepta la clave, la clave está mal
copiada: genera otra desde la pantalla de lectores.

**5. Comprueba el estado:**

```bash
curl http://127.0.0.1:9501/estado
```

**6. Abre la ficha de un cliente** en el navegador, registra su autorización
biométrica y pulsa *Tomar huella*. El lector falso pone y levanta un dedo
solo, así que la barra de las tres muestras se completa y la huella queda
guardada. Es exactamente el mismo camino que con el aparato de verdad: lo
único distinto es de dónde salen los bytes.

## Probarlo contra PRODUCCIÓN

Producción es otra base de datos: **el token de desarrollo no sirve allí**, y
los clientes, las sedes y los gimnasios son otros. Hay que registrar un lector
nuevo.

Antes de empezar, tres cosas tienen que estar hechas en el servidor:

1. **El código de biometría desplegado.** Si `/api/biometria/sincronizar/`
   responde 404, todavía no está subido y no hay nada que probar.
2. **`BIOMETRIA_KEY` en las variables de entorno.** Sin ella los endpoints
   responden 503 diciéndolo. Se genera con:
   ```bash
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
   Si la cambias después, **hay que reenrolar a todo el mundo**: las
   plantillas viejas dejan de descifrarse.
3. **La dirección del frontend en `DJANGO_CORS_ALLOWED_ORIGINS`**, para que la
   pantalla de enrolamiento pueda hablar con la API.

### Los dos archivos

En el agente hay **dos configuraciones** y se elige con `--config`:

```
config.json         -> producción   (el que arranca con Windows, sin argumentos)
config.local.json   -> tu servidor local
```

```bash
AgenteLector.exe                              # producción
AgenteLector.exe --config config.local.json   # local
```

Existen separados por una razón concreta: con un solo archivo que se edita a
mano, tarde o temprano se prueba contra producción sin querer — o peor, se
mandan a producción las huellas de prueba, que son datos biométricos de
verdad de personas de verdad.

**Cada archivo se lee entero y solo.** `--config` no fusiona con `config.json`:
lo sustituye. Es deliberado — si heredara lo que no se nombra, olvidar la
línea de `UrlServidor` dejaría el agente hablando con producción mientras tú
crees estar en local, que es exactamente el accidente que estos dos archivos
existen para evitar. A cambio, cada uno tiene que estar completo.

Ninguno de los dos va al repositorio: los dos llevan la clave de un lector.
El `.gitignore` los cubre y solo deja pasar `config.example.json`.

El de producción queda así:

```json
{
  "Agente": {
    "UrlServidor": "https://gimnasio-saas-production.up.railway.app",
    "TokenLector": "la-clave-del-lector-registrado-EN-PRODUCCIÓN",
    "OrigenesPermitidos": ["https://gimnasio-saas-production.up.railway.app"],
    "VigilarPuerta": true
  }
}
```

Para comprobar que llegó bien, mira la consola al arrancar: tiene que decir el
nombre de la sede de producción y cuántas huellas bajó.

## Probarlo CON el lector

Lo mismo, pero:

- instala el ZKFinger SDK y conecta el aparato;
- arranca **sin** `--simulado`;
- `GET /estado` tiene que decir `"lector_conectado": true` y el modelo real.

Si dice `false`, el aparato no está enchufado o falta el SDK. Si el programa
ni arranca y habla de `libzkfp.dll`, es el SDK. Si habla de arquitecturas, es
el `-r win-x86` / `-r win-x64` del paso de compilación.

---

## Desarrollo

```bash
dotnet test                                    # 19 pruebas, sin hardware
dotnet run --project AgenteLector -- --simulado
```

`--simulado` arranca con un lector falso: sirve para probar el servidor local,
la sincronización, el bucle de la puerta y la cola sin conexión en cualquier
máquina. **Nunca se enciende solo** — un mostrador que creyera estar leyendo
huellas cuando se las inventa sería peor que uno que dice no tener lector.

### Lo que NO está verificado

Las firmas de `Zk/ZkFingerInterop.cs` están escritas contra la documentación
del ZKFinger SDK 5.x, pero **no se han podido comprobar contra la DLL real**:
el SDK solo existe para Windows y necesita el lector conectado.

Si al arrancar salta un `EntryPointNotFoundException`, o los tamaños de los
búferes no cuadran, es ahí donde hay que mirar:

```
dumpbin /exports libzkfp.dll
```

Ese archivo es el **único** atado al hardware. Todo lo demás trabaja contra
`ILectorHuella` y no sabe qué marca hay debajo.
