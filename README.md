<div align="center">

<img src="frontend/public/trainess-completo.png" alt="Trainess" width="260" />

# Trainess

**SaaS multi-inquilino de gestión para gimnasios, con control de acceso biométrico.**

Un solo despliegue atiende a muchos gimnasios. Ninguno puede ver los datos de otro —
y eso no lo garantiza el código de la aplicación, sino PostgreSQL.

[![Django](https://img.shields.io/badge/Django-6.0-092E20?logo=django&logoColor=white)](https://www.djangoproject.com/)
[![DRF](https://img.shields.io/badge/DRF-3.17-A30000)](https://www.django-rest-framework.org/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Angular](https://img.shields.io/badge/Angular-20-DD0031?logo=angular&logoColor=white)](https://angular.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.9-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![Tailwind](https://img.shields.io/badge/Tailwind-4.3-06B6D4?logo=tailwindcss&logoColor=white)](https://tailwindcss.com/)
[![.NET](https://img.shields.io/badge/.NET-8.0-512BD4?logo=dotnet&logoColor=white)](https://dotnet.microsoft.com/)
[![Railway](https://img.shields.io/badge/Railway-desplegado-0B0D0E?logo=railway&logoColor=white)](https://railway.app/)

**[Ver en producción → trainessfit.com](https://www.trainessfit.com)**

</div>

> [!NOTE]
> **Capturas pendientes.** El repositorio todavía no incluye imágenes de la
> aplicación en uso.

---

## El problema

Un gimnasio pequeño lleva las membresías en un cuaderno o en Excel. El resultado
es siempre el mismo: socios que entran con la membresía vencida, nadie sabe quién
debe dinero, el inventario no cuadra y no se puede consultar nada fuera del
mostrador.

El software que existe suele instalarse en **un solo computador**: sin varias
sedes, sin respaldo y sin acceso remoto.

**Trainess** es una aplicación web multi-inquilino. Cada gimnasio entra por su
propia dirección (`migimnasio.trainessfit.com`), trabaja desde cualquier
dispositivo y controla el acceso con **huella dactilar** mediante un lector
físico en el mostrador.

| | |
|---|---|
| **Para quién** | Gimnasios pequeños y medianos, de una a varias sedes |
| **Quién lo opera** | Administradores, recepcionistas y entrenadores, con permisos distintos |
| **Modelo** | Suscripción. El proveedor administra a sus gimnasios desde un panel aparte |

---

## Funcionalidades

| | Funcionalidad | Qué resuelve |
|---|---|---|
| 🔐 | **Acceso por huella dactilar** | El socio apoya el dedo y entra. El servidor valida membresía y antipassback antes de permitir el paso |
| 🏢 | **Multi-inquilino con aislamiento real** | Un despliegue, muchos gimnasios. El aislamiento vive en la base de datos, no en `if` |
| 👥 | **Clientes y membresías** | Altas, renovaciones, historial y aviso de vencimiento |
| 🏬 | **Múltiples sedes** | Stock, usuarios y asistencias por sede dentro del mismo gimnasio |
| 🛡️ | **Roles y permisos (RBAC)** | 4 roles de sistema y 48 permisos granulares por acción |
| 💰 | **Punto de venta e inventario** | Ventas, pagos, abonos, kardex y stock con control por disparadores en la base |
| 📉 | **Cartera y gastos** | Quién debe, cuánto y desde cuándo |
| 🏋️ | **Rutinas y medidas** | Ejercicios, rutinas por día, récords personales y control de medidas corporales |
| 📋 | **Auditoría legible** | Quién hizo qué y cuándo, traducido a lenguaje natural, no a JSON crudo |
| 📊 | **Informes** | En la zona horaria del gimnasio, no la del servidor |
| 🎛️ | **Panel del proveedor** | Alta de gimnasios, suscripciones, facturación, cobros y concesión de acceso |

---

## Technical Highlights

Lo que hace este proyecto distinto de un CRUD.

### Aislamiento multi-inquilino en el motor, no en la aplicación

Tres capas independientes. Si una falla, las otras dos siguen en pie.

1. **Row Level Security de PostgreSQL con `FORCE`** sobre **35 tablas**. Cada una
   lleva una política `tenant_id = fn_tenant_actual()`.
2. **61 claves foráneas compuestas** `(hijo_id, tenant_id) → (padre.id, padre.tenant_id)`.
   Hacen **estructuralmente imposible** que una fila referencie a un padre de otro
   gimnasio, incluso con RLS desactivado.
3. **Middleware** que fija `app.tenant_id` dentro de la transacción de cada petición,
   leyéndolo del **JWT firmado**.

**Por qué importa:** filtrar por `tenant_id` en el ORM funciona hasta que alguien
escribe una consulta sin el filtro. Ese error no lanza excepción — devuelve datos
de más, y nadie lo nota hasta que lo nota un cliente. Con RLS, la consulta mal
escrita simplemente no ve nada ajeno.

### Dos conexiones de base de datos con privilegios distintos

| Alias | Rol | Uso |
|---|---|---|
| `default` | Sin privilegios, sin `BYPASSRLS` | Toda la aplicación |
| `ddl` | Superusuario | **Solo** migraciones |

Los superusuarios de PostgreSQL **ignoran RLS incluso con `FORCE`**. Si la
aplicación corriera con ese rol, todo funcionaría aparentemente mientras cada
gimnasio ve la caja de los demás. Por eso `prod.py` **se niega a arrancar** si
ambos roles coinciden: es una comprobación de arranque, no un comentario.

### Integración con hardware biométrico

Un navegador no puede hablar con un lector USB. Un **agente de escritorio en .NET 8**
corre en el PC del mostrador, se comunica con el SDK de ZKTeco por **P/Invoke** y
levanta un servidor HTTP en `127.0.0.1` al que sí puede llamar la página.

**El reparto de responsabilidades es la decisión interesante:** *reconocer quién es*
ocurre en local y es instantáneo; *decidir si puede pasar* lo hace el servidor, que
aplica membresía y antipassback. El control de acceso no depende de la latencia,
pero las reglas de negocio viven en un solo sitio.

Sin conexión, el agente deja pasar y encola las entradas con su hora real. Es una
decisión de negocio deliberada y configurable: con la fila en la puerta a las seis
de la mañana, dejar fuera a socios al día hace más daño que dejar pasar a alguno
vencido durante el corte.

> El agente es un proyecto .NET independiente y **no está en este repositorio**:
> solo se compila y se prueba en la máquina que tiene el lector conectado. Su
> historial está en los commits anteriores al que lo separó.

### Datos biométricos tratados como tales

- Se guarda la **plantilla matemática cifrada con Fernet**, nunca la imagen del dedo.
- En el mostrador viven **solo en memoria**: nada biométrico toca ese disco.
- Autorización explícita del titular registrada en tabla propia (Ley 1581 de Colombia).
- Se documenta en el modelo que el formato es propietario del SDK, porque cambiar de
  marca de lector obliga a reenrolar: las plantillas no se pueden convertir.

### Fechas en la zona horaria del gimnasio

Con `USE_TZ`, Django conecta en UTC. A partir de las 19:00 en Bogotá la base ya está
en el día siguiente, así que una membresía "válida hasta hoy" caducaba a media tarde
de su último día. Existe `hoy_del_gimnasio(tenant)` y **vistas SQL dedicadas** para
que todos los informes cuenten los días como los cuenta el dueño del negocio.

### Auditoría sobre tabla particionada

`auditoria` es la tabla que más crece. Está **particionada por fecha** con clave
primaria compuesta, y una función PL/pgSQL crea las particiones nuevas **aplicándoles
RLS al vuelo** — sin eso, una partición nueva nacería sin aislamiento.

La consulta traduce los cambios a lenguaje natural (`precio: 65.000 → 70.000`) en vez
de volcar el JSONB: leer el JSON crudo cuesta lo mismo que entrar a la base de datos,
que es de lo que se venía.

### Otros detalles

- **Recuentos por gimnasio calculados entrando en el contexto RLS de cada uno**, y
  **después** de paginar: solo se paga por las filas que se van a mostrar.
- **35 índices** y **98 restricciones** (`UNIQUE`, `CHECK`) declarados en los modelos.
- **Limitación de intentos de login** por IP (20/min) y por correo (5/min), con Redis
  como caché compartida — `LocMemCache` es por proceso y no protege con varios workers.
- **Frontend con señales de Angular 20**, componentes standalone y carga diferida por ruta.

---

## Arquitectura

```mermaid
flowchart TB
    subgraph mostrador["🏬 PC del mostrador"]
        NAV["Navegador<br/>gimnasio.trainessfit.com"]
        AG["Agente .NET 8<br/>127.0.0.1:9501"]
        LEC["Lector ZKTeco<br/>ZK-9500"]
    end

    subgraph nube["☁️ Railway"]
        FE["Frontend<br/>Angular 20"]
        API["API<br/>Django 6 + DRF"]
        DB[("PostgreSQL<br/>+ Row Level Security")]
        RD[("Redis<br/>caché y throttling")]
    end

    NAV -->|"HTTPS · JWT"| API
    NAV -->|"sirve la SPA"| FE
    NAV -->|"CORS local<br/>capturar huella"| AG
    AG -->|"P/Invoke"| LEC
    AG -->|"token de dispositivo<br/>sincroniza y reporta"| API
    API --> DB
    API --> RD
```

**Flujo de una entrada por huella**

```mermaid
sequenceDiagram
    participant S as Socio
    participant A as Agente .NET
    participant API as API Django
    participant DB as PostgreSQL

    A->>API: descarga plantillas cifradas de su sede
    Note over A: las mantiene solo en memoria
    S->>A: apoya el dedo
    A->>A: identifica en local (instantáneo)
    A->>API: ¿puede pasar el socio 123?
    API->>DB: membresía vigente + antipassback (bajo RLS)
    DB-->>API: resultado
    API-->>A: permitido / denegado + motivo
    A-->>S: abre, o avisa en el mostrador
```

Si la API no responde, el agente decide según su configuración y **encola la entrada
con su hora real** para reportarla al volver la conexión.

---

## Tech Stack

### Backend
`Python 3.12/3.13` · `Django 6.0` · `Django REST Framework 3.17` · `SimpleJWT 5.5`
`psycopg 3.3` · `cryptography 50` (Fernet) · `django-environ` · `gunicorn` · `WhiteNoise`

### Frontend
`Angular 20.2` (standalone, señales, `@if`/`@for`) · `TypeScript 5.9` · `RxJS 7.8`
`Tailwind CSS 4.3` · Sistema de diseño propio con tema claro y oscuro

### Base de datos
`PostgreSQL 16` · Row Level Security · Tablas particionadas · PL/pgSQL · Vistas · Disparadores
`Redis` (caché compartida y limitación de peticiones)

### Agente de mostrador *(repositorio aparte)*
`.NET 8` · `ASP.NET Core` (API mínima) · `P/Invoke` → ZKFinger SDK · `xUnit`

### Infraestructura
`Railway` (4 servicios: backend, frontend, PostgreSQL, Redis) · Dominios con comodín de subdominio
Despliegue continuo desde `main`

### Testing
`unittest` de Django — **455 pruebas** en el backend · `Karma` + `Jasmine` en el frontend

---

## Estructura

```text
gimnasio-saas/
├── backend/
│   ├── apps/
│   │   ├── core/            multi-inquilino: middleware, contexto, esquema SQL, RBAC
│   │   ├── autenticacion/   login, refresh, JWT con claim de gimnasio
│   │   ├── plataforma/      panel del proveedor: gimnasios, suscripciones, facturación
│   │   ├── organizacion/    sedes, roles, permisos, usuarios
│   │   ├── clientes/        clientes, autorización de datos, biometría
│   │   ├── membresias/      planes y membresías
│   │   ├── inventario/      productos, stock por sede, kardex
│   │   ├── ventas/          ventas, pagos, abonos, gastos
│   │   ├── asistencia/      asistencias y control de acceso
│   │   ├── entrenamiento/   medidas, ejercicios, rutinas
│   │   └── auditoria/       bitácora particionada y su consulta
│   └── config/settings/     base · dev · prod
├── frontend/src/app/
│   ├── core/                servicios, modelos, resolución de gimnasio, utilidades
│   ├── features/            una carpeta por pantalla; `plataforma/` es el panel del proveedor
│   ├── layout/              marco de las pantallas autenticadas
│   └── shared/              diálogo y componentes comunes
├── DESPLIEGUE.md            guía de puesta en producción
└── README.md
```

**Responsabilidades clave**

- **`apps/core`** — el corazón del multi-inquilino: `TenantMiddleware`, `tenant_context()`,
  la migración que crea el esquema SQL completo con sus políticas RLS, y la clase de
  permisos `TienePermiso`.
- **`apps/plataforma`** — dominio del **proveedor**, separado del de los gimnasios: sus
  rutas están exentas del middleware de inquilino y usan su propia autenticación.
- **`frontend/src/app/core/tenant`** — deduce el gimnasio del subdominio, con funciones
  puras que se prueban sin navegador.

---

## Seguridad

Solo lo que está implementado y verificable en el código.

| Medida | Implementación |
|---|---|
| **Autenticación** | JWT (SimpleJWT) con `access` + `refresh`; el gimnasio viaja firmado como claim |
| **Autorización (RBAC)** | `TienePermiso` sobre 48 permisos por código; 4 roles de sistema por gimnasio |
| **Aislamiento de inquilinos** | RLS con `FORCE` en 35 tablas + 61 FK compuestas + middleware |
| **Falla cerrado** | Sin gimnasio resuelto no se fija `app.tenant_id`: las consultas devuelven **cero filas** |
| **Rol sin privilegios** | La aplicación no puede alterar el esquema; comprobación de arranque que lo impide |
| **Contraseñas** | Hash de Django (PBKDF2) con validadores activos |
| **Cifrado de biometría** | Fernet sobre las plantillas, con clave fuera del código |
| **Límite de intentos** | Throttling de login por IP y por correo, con caché compartida |
| **CORS** | Lista de orígenes y expresión regular anclada para subdominios; sin comodín total |
| **CSRF** | `CSRF_TRUSTED_ORIGINS` explícito para el admin |
| **Cabeceras seguras** | HSTS con `preload`, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy` |
| **Inyección SQL** | ORM con consultas parametrizadas; el SQL crudo usa marcadores |
| **Secretos** | Todo por variables de entorno (`django-environ`); nada en el repositorio |
| **Enumeración de clientes** | Los gimnasios se exponen por `uuid_publico`, no por id secuencial |

> **No implementado:** recuperación de contraseña por correo (no hay SMTP configurado),
> autenticación de dos factores, y el throttling solo cubre el login.

---

## Base de datos

**PostgreSQL 16**, con **44 modelos** y **21 migraciones**. El esquema completo —tablas,
políticas RLS, funciones, disparadores, vistas y particiones— se crea desde migraciones
de Django con SQL explícito, no desde un `.sql` suelto: la verdad ejecutable del modelo
son las migraciones.

```mermaid
erDiagram
    TENANT ||--o{ SEDE : "tiene"
    TENANT ||--o{ USUARIO : "tiene"
    TENANT ||--o{ CLIENTE : "tiene"
    TENANT ||--o{ ROL : "define"
    ROL ||--o{ ROL_PERMISO : "agrupa"
    USUARIO }o--|| ROL : "desempeña"
    USUARIO ||--o{ USUARIO_SEDE : "trabaja en"
    SEDE ||--o{ USUARIO_SEDE : ""
    CLIENTE ||--o{ MEMBRESIA : "contrata"
    CLIENTE ||--o{ HUELLA_CLIENTE : "registra"
    CLIENTE ||--o{ ASISTENCIA : "genera"
    CLIENTE ||--o{ AUTORIZACION_DATOS : "otorga"
    PLAN ||--o{ MEMBRESIA : ""
    MEMBRESIA }o--|| SEDE : ""
    VENTA ||--o{ DETALLE_VENTA : ""
    VENTA ||--o{ PAGO : ""
    VENTA }o--o| CLIENTE : ""
    PRODUCTO ||--o{ DETALLE_VENTA : ""
    PRODUCTO ||--o{ STOCK_SEDE : ""
    SEDE ||--o{ STOCK_SEDE : ""
    TENANT ||--o{ AUDITORIA : "registra"
```

*Diagrama simplificado: se omiten inventario, entrenamiento, contabilidad y facturación
del proveedor para que quepa.*

**Decisiones del esquema**

- **`tenant_id` en toda tabla de negocio**, y unicidades compuestas por gimnasio
  (`UNIQUE(tenant_id, cedula)`): dos gimnasios pueden tener el mismo socio.
- **Claves foráneas compuestas** que arrastran `tenant_id`: la integridad referencial
  y el aislamiento son la misma restricción.
- **`auditoria` particionada por fecha**, con creación automática de particiones que
  heredan las políticas RLS.
- **Vistas SQL** que resuelven la zona horaria del gimnasio para los informes.
- **Disparadores** que mantienen el stock por sede coherente con los movimientos.
- **35 índices** y **98 restricciones** declaradas.

---

## API

REST sobre `/api/`, con **46 rutas registradas**.

**Autenticación**

```http
POST /api/auth/login/      { correo, password, subdominio? }  →  { access, refresh }
POST /api/auth/refresh/    { refresh }                        →  { access }
GET  /api/auth/me/         Authorization: Bearer <access>
```

El gimnasio se resuelve por **subdominio del `Host`**, por el **claim del JWT** o por el
campo `subdominio` del cuerpo en el login — necesario cuando el frontend y la API viven
en dominios distintos.

**Recursos principales**

| Prefijo | Recurso |
|---|---|
| `/api/clientes/` | Clientes, autorizaciones de datos |
| `/api/membresias/`, `/api/planes/` | Membresías y planes |
| `/api/productos/`, `/api/movimientos-inventario/` | Inventario y kardex |
| `/api/ventas/`, `/api/pagos/` | Punto de venta y cobros |
| `/api/asistencias/` | Asistencias y check-in |
| `/api/biometria/` | Enrolamiento y sincronización del lector |
| `/api/reportes/` | Informes agregados |
| `/api/auditoria/` | Bitácora |
| `/api/plataforma/` | Panel del proveedor (autenticación propia) |

El agente del lector usa un esquema de autenticación aparte —
`Authorization: Dispositivo <gimnasio>.<secreto>` — que **solo** puede descargar las
plantillas de su sede y reportar entradas. Aunque alguien se llevara el PC del
mostrador, con esa clave no puede vender, cobrar ni consultar la caja.

Respuestas paginadas en formato DRF (`count`, `next`, `previous`, `results`) y errores
con el manejador estándar de DRF.

> No hay OpenAPI/Swagger generado. Es una mejora pendiente.

---

## Instalación

### Requisitos

`Python 3.12+` · `Node 20+` · `PostgreSQL 16+`

### Clonar

```bash
git clone <url-del-repositorio>
cd gimnasio-saas
```

### Base de datos

```bash
docker run -d --name gimnasio-db \
  -e POSTGRES_DB=gimnasio -e POSTGRES_PASSWORD=<clave> \
  -p 5432:5432 postgres:16
```

Crea el rol de la aplicación **sin privilegios y sin `BYPASSRLS`** — es lo que hace que
el aislamiento sea real:

```sql
CREATE ROLE app_user LOGIN PASSWORD '<clave>' NOSUPERUSER NOBYPASSRLS CREATEDB;
```

### Variables de entorno

Parte de `backend/.env.example`:

| Variable | Para qué |
|---|---|
| `DJANGO_SETTINGS_MODULE` | `config.settings.dev` en local |
| `DJANGO_SECRET_KEY` | |
| `DJANGO_ALLOWED_HOSTS` | |
| `DB_NAME`, `DB_HOST`, `DB_PORT` | |
| `DB_APP_USER` / `DB_APP_PASSWORD` | Rol sin privilegios |
| `DB_DDL_USER` / `DB_DDL_PASSWORD` | Superusuario, solo migraciones |
| `REDIS_URL` | Opcional en local; obligatorio en producción con varios workers |
| `BIOMETRIA_KEY` | Clave Fernet de las huellas |

`BIOMETRIA_KEY` se genera con:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### Backend

```bash
cd backend
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # y rellénalo
python manage.py migrate --database=ddl
```

### Primer gimnasio

```bash
python manage.py crear_tenant \
  --nombre "Gimnasio X" --subdominio gimx \
  --correo admin@gimx.com --password <clave> \
  --sede "Sede Principal"
```

Siembra el gimnasio, la sede, los 4 roles del sistema con sus 48 permisos, los catálogos
base y el usuario administrador.

### Levantar

```bash
python manage.py runserver 0.0.0.0:8000       # backend
cd ../frontend && npm install && npx ng serve # frontend
```

Entra por `http://gimx.localhost:4200`. Los navegadores resuelven cualquier `*.localhost`
a la máquina local, así que el comportamiento de producción se reproduce sin tocar DNS.

Para producción, ver **[DESPLIEGUE.md](DESPLIEGUE.md)**.

---

## Testing

```bash
cd backend && python manage.py test
```

**455 pruebas** en el backend, incluidas:

- **Aislamiento entre gimnasios**, comprobado en cada llamada a la API y no solo en el
  modelo.
- **Reglas de negocio**: vigencia de membresías, antipassback, anulaciones, cartera.
- **Biometría**: cifrado, autorización de datos, sincronización, entradas sin conexión.
- **Middleware de inquilino**: resolución por JWT, sesión y subdominio, y su fallo cerrado.

**La validez de la batería se comprobó por mutación:** al retirar RLS, las pruebas
fallan. Se detectó así un falso positivo real — `TestCase` envuelve cada prueba en una
única transacción, de modo que un `SET LOCAL` de la siembra sobrevivía y enmascaraba un
error que sí se daba en producción.

> **Honestidad sobre la cobertura:** el frontend tiene cobertura mínima (6 archivos de
> prueba). Karma requiere Chrome, no siempre disponible en el entorno de desarrollo.
> No hay integración continua: las pruebas se ejecutan a mano.

---

## Decisiones de ingeniería

<details>
<summary><b>¿Por qué PostgreSQL y no otro motor?</b></summary>

Por Row Level Security. Es lo que permite que el aislamiento entre gimnasios sea una
propiedad del motor y no una disciplina del equipo. El proyecto **no soporta otro
motor** a propósito: también usa tablas particionadas, vistas, disparadores y PL/pgSQL.
</details>

<details>
<summary><b>¿Por qué una sola base de datos y no una por gimnasio?</b></summary>

Una base por inquilino simplifica el aislamiento pero multiplica las migraciones, las
conexiones y el coste por cliente — inviable para gimnasios pequeños. Con RLS se
obtiene aislamiento comparable manteniendo un solo esquema que migrar.
</details>

<details>
<summary><b>¿Por qué el tenant viaja en el JWT y no en la URL?</b></summary>

Porque la URL la controla el cliente. El claim va firmado, y el middleware **rechaza con
403** si el subdominio del `Host` resuelve a un gimnasio distinto del token: un token
nunca debería viajar hacia un subdominio ajeno.
</details>

<details>
<summary><b>¿Por qué un agente de escritorio y no WebUSB?</b></summary>

El ZK-9500 se maneja con el SDK de ZKTeco, una librería nativa de Windows. Ningún
navegador puede cargarla. El agente además permite que el reconocimiento sea local e
instantáneo y que el gimnasio siga funcionando sin internet.
</details>

<details>
<summary><b>¿Por qué el subdominio no se deduce del hostname en el frontend?</b></summary>

Se dedujo, y costó una caída completa: `www.trainessfit.com` se leyó como el gimnasio
`www`, el login escondió el campo "código de gimnasio" creyendo que ya lo sabía, y nadie
pudo entrar. Ahora los prefijos de infraestructura se descartan explícitamente y el
dominio base es una constante por entorno.
</details>

<details>
<summary><b>¿Por qué los recuentos se calculan después de paginar?</b></summary>

Cada recuento exige entrar en el contexto RLS de su gimnasio. Calcularlos sobre el
conjunto completo pagaría por filas que nunca se muestran.
</details>

---

## Qué demuestra este proyecto

- **Diseño de arquitectura multi-inquilino** — aislamiento en tres capas independientes,
  con la crítica delegada al motor de base de datos (RLS con `FORCE` sobre 35 tablas).
- **Modelado de datos avanzado** — 44 modelos, claves foráneas compuestas que combinan
  integridad referencial y aislamiento, tablas particionadas con creación automática de
  particiones, vistas, disparadores y PL/pgSQL.
- **Seguridad aplicada** — RBAC con permisos granulares, separación de privilegios entre
  conexiones, cifrado de datos biométricos, throttling, comprobaciones de arranque que
  impiden desplegar una configuración insegura.
- **Diseño de API REST** — 46 rutas, autenticación JWT con resolución de inquilino por
  tres vías, y un esquema de autenticación de dispositivo con alcance mínimo.
- **Integración con hardware** — P/Invoke contra un SDK nativo, con toda la lógica no
  dependiente del aparato aislada tras una interfaz para poder probarla sin él.
- **Desarrollo frontend moderno** — Angular 20 con señales y componentes standalone,
  sistema de diseño propio con tema claro y oscuro.
- **Criterio de pruebas** — 455 pruebas centradas en decisiones y reglas de negocio, con
  la batería validada por mutación en vez de por porcentaje de cobertura.
- **Operación en producción** — despliegue real con dominios propios, subdominios con
  comodín, CORS por expresión regular anclada y diagnóstico de incidentes sobre logs.
- **Cumplimiento normativo** — tratamiento de datos biométricos conforme a la Ley 1581
  de Colombia, con autorización explícita registrada.

---

## Roadmap

- [x] Aislamiento multi-inquilino con RLS y pruebas de fuga
- [x] Autenticación JWT con resolución de inquilino
- [x] RBAC con permisos granulares
- [x] Clientes, membresías, asistencias
- [x] Punto de venta, inventario y cartera
- [x] Rutinas y medidas corporales
- [x] Control de acceso biométrico de extremo a extremo
- [x] Auditoría particionada y legible
- [x] Panel del proveedor con suscripciones y facturación
- [x] Despliegue en producción con dominio propio
- [ ] Purga de datos tras la cancelación (RF-21)
- [ ] Impersonación para soporte (RF-20)
- [ ] Recuperación de contraseña por correo
- [ ] Integración continua que ejecute las pruebas
- [ ] Documentación OpenAPI/Swagger
- [ ] Ampliar la cobertura de pruebas del frontend

---

## Autor

**Kevin Estrada**
Desarrollador Full-Stack

<!-- Completar con los enlaces reales antes de publicar -->
- GitHub: `[pendiente]`
- LinkedIn: `[pendiente]`
- Portafolio: `[pendiente]`

---

<div align="center">
<sub>Trainess · Construido con Django, Angular y PostgreSQL</sub>
</div>
