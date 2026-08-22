# Trainess

SaaS multi-inquilino de gestión para gimnasios. Una sola aplicación y una sola
base de datos que se rentan por suscripción: cada gimnasio contratante es un
*tenant* aislado que no puede ver los datos de ningún otro.

En producción: **[trainessfit.com](https://www.trainessfit.com)**

| Pieza | Qué es |
|---|---|
| **Backend** | Django 6 + DRF sobre PostgreSQL, con Row Level Security |
| **Frontend** | Angular 20 (standalone, señales, Tailwind v4) |
| **Agente del lector** | .NET 8 en el PC del mostrador — **vive fuera de este repo** |
| **Autenticación** | JWT, con el gimnasio firmado dentro del token |

> **El agente del lector de huellas no está aquí.** Es un proyecto .NET
> independiente que corre en Windows, junto al lector ZKTeco ZK-9500. Se
> mantiene aparte porque solo se compila y se prueba en la máquina que tiene
> el aparato conectado. Su historial hasta la separación sigue en este
> repositorio, bajo `agente/`, en los commits anteriores al que lo retiró.

---

## Aislamiento entre gimnasios

Es el requisito crítico del proyecto y se sostiene sobre tres capas
independientes. Si una falla, las otras dos siguen en pie.

1. **`tenant_id` en toda tabla de negocio**, con claves únicas compuestas
   (`UNIQUE(tenant_id, cedula)`) y **61 claves foráneas compuestas**
   `(hijo_id, tenant_id) → (padre.id, padre.tenant_id)`. Impiden **a nivel de
   motor** que una fila referencie a un padre de otro gimnasio.
2. **Row Level Security de PostgreSQL**, con `FORCE`, sobre **35 tablas**. La
   aplicación se conecta con un rol **sin privilegios y sin `BYPASSRLS`**, así
   que las políticas le aplican de verdad.
3. **Middleware** que fija `app.tenant_id` dentro de la transacción de cada
   petición. El gimnasio sale del **JWT firmado**, no de nada que controle el
   cliente.

**Por qué RLS y no filtrar en el ORM.** Filtrar en el código funciona hasta
que alguien escribe una consulta sin el filtro, y ese error no da la cara:
devuelve datos de más y nadie lo nota hasta que lo nota un cliente. Con RLS,
la consulta mal escrita simplemente no devuelve nada ajeno.

Si no se resuelve ningún gimnasio, el middleware **no fija nada**: falla
cerrado, y las consultas devuelven cero filas en vez de fugarse.

---

## Puesta en marcha

### Requisitos

Python 3.12+, Node 20+, PostgreSQL 16+.

### Base de datos

```bash
docker run -d --name gimnasio-db \
  -e POSTGRES_DB=gimnasio -e POSTGRES_PASSWORD=<clave> \
  -p 5432:5432 postgres:16
```

Crea el rol de la aplicación **sin privilegios y sin `BYPASSRLS`** — es lo que
hace que el aislamiento sea real:

```sql
CREATE ROLE app_user LOGIN PASSWORD '<clave>' NOSUPERUSER NOBYPASSRLS CREATEDB;
```

### Backend

```bash
cd backend
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env      # y rellena los valores
python manage.py migrate --database=ddl
python manage.py test
```

`DATABASES` tiene dos conexiones deliberadamente separadas:

| Alias | Rol | Uso |
|---|---|---|
| `default` | sin privilegios | la aplicación — RLS le aplica |
| `ddl` | superusuario | **solo** migraciones |

**La aplicación nunca corre como superusuario.** Los superusuarios de
PostgreSQL ignoran RLS incluso con `FORCE`, así que `prod.py` se niega a
arrancar si `DB_APP_USER` y `DB_DDL_USER` son el mismo rol. Sin esa
comprobación todo parecería funcionar mientras cada gimnasio ve la caja de los
demás.

### El primer gimnasio

```bash
python manage.py crear_tenant \
  --nombre "Gimnasio X" --subdominio gimx \
  --correo admin@gimx.com --password <clave> \
  --sede "Sede Principal"
```

Siembra el gimnasio, la sede, los cuatro roles del sistema con sus 48
permisos, los catálogos base y el usuario administrador.

### Levantar

```bash
python manage.py runserver 0.0.0.0:8000     # backend
cd ../frontend && npm install && npx ng serve
```

`0.0.0.0` y no `127.0.0.1` si Django corre en WSL y algo lo llama desde
Windows: atado al loopback solo escucha dentro de WSL.

---

## Dominios y subdominios

Cada gimnasio entra por el suyo (`migimnasio.trainessfit.com`), y de ahí sale
su identidad sin que nadie escriba nada. Dos reglas que **no** son evidentes:

- **`www` no es un gimnasio.** Ni `api`, `app`, `admin` o `panel`. Están en
  `SUBDOMINIOS_RESERVADOS` y no se le pueden asignar a nadie, así que
  `subdominio.util.ts` los descarta antes de deducir. Leerlos como gimnasio
  esconde el campo "código de gimnasio" del login y deja fuera a todo el
  mundo. Pasó al estrenar el dominio.
- **Entrando por `www` o por `localhost`** no hay subdominio que deducir, así
  que el login pide el código y lo manda en el cuerpo de la petición. Es la
  misma vía que usa el desarrollo local.

En desarrollo, `gimx.localhost:4200` funciona sin tocar DNS: los navegadores
resuelven cualquier `*.localhost` a la máquina local.

---

## Despliegue

Railway, cuatro servicios: `backend`, `frontend`, `Postgres` y `Redis`.

### Lo que hay que dejar configurado

**Pre-deploy Command del backend.** Sin esto las migraciones no corren nunca,
y la primera que toque una tabla consultada en cada petición tumba el sitio
entero:

```
python manage.py migrate --database=ddl
```

**Build Command.** Sin esto el admin de Django responde 500, porque el
almacenamiento con manifiesto revienta si el manifiesto no existe:

```
python manage.py collectstatic --noinput
```

### Variables de entorno

| Variable | Para qué |
|---|---|
| `DJANGO_SETTINGS_MODULE` | `config.settings.prod`. Sin ella arranca en modo desarrollo **sin avisar** |
| `DJANGO_SECRET_KEY` | |
| `DJANGO_ALLOWED_HOSTS` | El host del API |
| `DJANGO_CORS_ALLOWED_ORIGINS` | Orígenes exactos del frontend |
| `DJANGO_CORS_ALLOWED_ORIGIN_REGEXES` | Para el comodín: `^https://[a-z0-9-]+\.tudominio\.com$` |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | El host donde vive el admin, no el del frontend |
| `DB_NAME`, `DB_HOST`, `DB_PORT` | |
| `DB_APP_USER` / `DB_APP_PASSWORD` | Rol sin privilegios |
| `DB_DDL_USER` / `DB_DDL_PASSWORD` | Superusuario, solo migraciones |
| `REDIS_URL` | Obligatorio con más de un worker: sin caché compartida el límite de peticiones no protege |
| `BIOMETRIA_KEY` | Clave Fernet de las huellas. **Ver abajo** |
| `DJANGO_DEBUG` | Sin definir. Encenderla expone traza, configuración y SQL |
| `DJANGO_LOG_LEVEL` | Opcional, por defecto `WARNING` |

**Sobre la expresión regular de CORS:** anclada en los dos extremos y con los
puntos escapados. Sin el `$` final, `https://tudominio.com.atacante.com`
pasaría por buena, y una regla de CORS demasiado abierta no da ningún error.

### `BIOMETRIA_KEY` merece un párrafo aparte

Cifra las plantillas de huella. **Si se pierde o cambia hay que reenrolar a
todos los clientes**: las plantillas guardadas dejan de descifrarse. Guárdala
también fuera de Railway, en un gestor de contraseñas — recrear el servicio
sin copiarla es más fácil de lo que parece.

Se genera con:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

---

## Estructura

```
backend/apps/
├── core/            infraestructura multi-inquilino: middleware, contexto de
│                    gimnasio, esquema SQL, pruebas de aislamiento
├── autenticacion/   login, registro, refresh, JWT con claim de gimnasio
├── plataforma/      gimnasios, suscripciones, facturación (nivel proveedor)
├── organizacion/    sedes, roles, permisos, usuarios
├── clientes/        clientes, autorizaciones de datos, huellas
├── membresias/      planes y membresías
├── inventario/      productos, stock por sede, kardex
├── ventas/          ventas, pagos, abonos, gastos
├── asistencia/      asistencias y control de acceso
├── entrenamiento/   medidas corporales, ejercicios, rutinas
└── auditoria/       bitácora particionada y su consulta

frontend/src/app/
├── core/            servicios, modelos, resolución de gimnasio, utilidades
├── features/        una carpeta por pantalla; `plataforma/` es el panel del
│                    proveedor, separado del de los gimnasios
├── layout/          marco de las pantallas autenticadas
└── shared/          diálogo y componentes comunes
```

---

## Biometría

Las plantillas de huella se guardan **cifradas con Fernet** en
`huellas_clientes`, nunca la imagen del dedo. En el mostrador viven solo en
memoria: **nada biométrico toca el disco de ese PC**.

El reparto de responsabilidades importa. **Reconocer quién es** ocurre en
local y es instantáneo; **decidir si puede pasar** lo hace el servidor, que
aplica membresía y antipassback. Así el control de acceso no depende de la
latencia, pero las reglas de negocio viven en un solo sitio.

El formato de plantilla (`ZKFinger10`) es propietario del SDK. **Cambiar de
marca de lector obliga a reenrolar a todo el mundo**: las plantillas no se
pueden convertir, porque para generar una de otro fabricante haría falta la
imagen original, y esa nunca se guarda.

---

## Pruebas

```bash
cd backend && python manage.py test
```

**455 pruebas**, incluida la batería de aislamiento entre gimnasios. Su
validez se comprobó por mutación: al retirar RLS, las pruebas fallan.

El frontend tiene cobertura mínima — Karma necesita Chrome y no siempre está
disponible en el entorno de desarrollo.

---

## Lo que falta

Escrito aquí para que sea una decisión y no un olvido:

- **Sin integración continua.** Las pruebas se ejecutan a mano.
- **Purga de datos (RF-21).** Cancelar un gimnasio fija `fecha_purga_datos` a
  91 días vista y ningún código actúa sobre esa fecha. Con biometría de por
  medio es el hueco más importante.
- **Sin recuperación de contraseña por correo.** No hay configuración SMTP;
  restablecer depende del proveedor desde su panel.
- **Sin impersonación (RF-20)** para soporte.
- **Límite de peticiones solo en el login.**
