"""Particiones mensuales de ``auditoria`` hasta septiembre de 2028.

La migración 0001 creó a mano las de julio, agosto y septiembre de 2026, y
0002 dejó ``fn_crear_particion_auditoria()`` lista para las siguientes. Lo que
no había era nadie que la llamara: a partir del 1 de octubre de 2026, cada
fila de auditoría caería en ``auditoria_default``.

## Por qué eso importa aunque no rompa nada

No rompe nada, y ese es justo el problema. Las inserciones siguen
funcionando y las consultas también; lo que se pierde es la razón de haber
particionado: PostgreSQL ya no puede descartar meses enteros al planificar
(*partition pruning*), así que "los movimientos de octubre" pasa a recorrer
todo lo acumulado desde octubre. La degradación es gradual y silenciosa,
y en una tabla que solo crece y nunca se borra.

Peor todavía, el arreglo se encarece con el tiempo. Una vez hay filas de
octubre dentro de ``auditoria_default``, ``CREATE TABLE ... PARTITION OF``
para octubre falla: esas filas tendrían que estar en dos sitios a la vez.
Hay que desenganchar la partición por defecto, mover las filas y volver a
engancharla -- con la tabla en uso y tantas más filas cuanto más se tarde.

## Qué hace esta migración

Crea de una vez los 24 meses siguientes (octubre de 2026 a septiembre de
2028) llamando a ``fn_crear_particion_auditoria()``, que además de la tabla
aplica su política RLS: una partición sin política sería un agujero de
aislamiento entre gimnasios, no un detalle de rendimiento.

Veinticuatro y no doscientos: son dos años de margen, suficientes para
montar con calma la tarea programada que las genere sola, y pocas como para
que el catálogo del sistema no se llene de tablas vacías.

**Esto no sustituye a esa tarea programada, la aplaza.** En septiembre de
2028 el problema vuelve exactamente igual. Lo que compra es tiempo para
resolverlo bien.

## El rescate, por si se aplica tarde

Si para cuando esto se ejecute ya hubiera filas en ``auditoria_default``
dentro del rango (es decir, si se despliega después del 1 de octubre de
2026), la migración hace ella misma la operación cara: desengancha la
partición por defecto, crea las mensuales, mueve las filas a su sitio y la
vuelve a enganchar. Todo dentro de la transacción de la migración, así que
o sale entero o no sale nada.

``OVERRIDING SYSTEM VALUE`` en el INSERT no es opcional: ``auditoria.id`` es
``GENERATED ALWAYS AS IDENTITY`` y sin eso PostgreSQL rechaza escribir el id
original. Y conservar el id original sí importa: es la mitad de la clave
primaria y lo que referencia cualquier informe de auditoría ya emitido.
"""
from django.db import migrations

#: Primer mes que esta migración crea. Los tres anteriores (julio, agosto y
#: septiembre de 2026) los creó la migración 0001.
PRIMER_MES = '2026-10-01'

#: Límite superior EXCLUSIVO: se crean los meses hasta 2028-09 inclusive.
FIN_EXCLUSIVO = '2028-10-01'

SQL_CREAR = f"""
DO $$
DECLARE
    v_mes           DATE := DATE '{PRIMER_MES}';
    v_fin           DATE := DATE '{FIN_EXCLUSIVO}';
    v_rescate       BOOLEAN;
    v_movidas       BIGINT := 0;
    v_creadas       INTEGER := 0;
BEGIN
    -- ¿Hay ya filas que pertenecerían a alguna de las particiones que vamos
    -- a crear? Solo entonces hace falta la maniobra cara.
    SELECT EXISTS (
        SELECT 1 FROM auditoria_default
        WHERE fecha_hora >= v_mes AND fecha_hora < v_fin
    ) INTO v_rescate;

    IF v_rescate THEN
        -- Desenganchada, `auditoria_default` es una tabla normal de la que se
        -- puede leer y borrar; enganchada, PostgreSQL no dejaría crear una
        -- partición que solape con sus filas.
        ALTER TABLE auditoria DETACH PARTITION auditoria_default;
    END IF;

    WHILE v_mes < v_fin LOOP
        -- La función crea la tabla Y su política de aislamiento. Nunca un
        -- CREATE TABLE suelto: dejaría la partición sin RLS.
        PERFORM fn_crear_particion_auditoria(v_mes);
        v_creadas := v_creadas + 1;
        v_mes := (v_mes + INTERVAL '1 month')::DATE;
    END LOOP;

    IF v_rescate THEN
        INSERT INTO auditoria OVERRIDING SYSTEM VALUE
        SELECT * FROM auditoria_default
        WHERE fecha_hora >= DATE '{PRIMER_MES}' AND fecha_hora < v_fin;

        GET DIAGNOSTICS v_movidas = ROW_COUNT;

        DELETE FROM auditoria_default
        WHERE fecha_hora >= DATE '{PRIMER_MES}' AND fecha_hora < v_fin;

        -- ATTACH revalida que ninguna fila que quede en la partición por
        -- defecto solape con las nuevas: por eso el DELETE va antes.
        ALTER TABLE auditoria ATTACH PARTITION auditoria_default DEFAULT;
    END IF;

    RAISE NOTICE 'auditoria: % meses asegurados (% filas rescatadas de auditoria_default)',
        v_creadas, v_movidas;
END;
$$;
"""

#: La marcha atrás borra SOLO las particiones vacías que creó esta migración.
#: Una partición con filas es historial de auditoría: revertir una migración
#: no es motivo para destruirlo, y un `DROP TABLE` aquí lo haría en silencio.
#: Si quedan meses con datos, se conservan y se avisa por consola.
SQL_DESHACER = f"""
DO $$
DECLARE
    v_mes      DATE := DATE '{PRIMER_MES}';
    v_fin      DATE := DATE '{FIN_EXCLUSIVO}';
    v_nombre   TEXT;
    v_filas    BIGINT;
    v_borradas INTEGER := 0;
    v_vivas    INTEGER := 0;
BEGIN
    WHILE v_mes < v_fin LOOP
        v_nombre := 'auditoria_' || to_char(v_mes, 'YYYY_MM');

        IF EXISTS (SELECT 1 FROM pg_class WHERE relname = v_nombre) THEN
            EXECUTE format('SELECT count(*) FROM %I', v_nombre) INTO v_filas;
            IF v_filas = 0 THEN
                EXECUTE format('DROP TABLE %I', v_nombre);
                v_borradas := v_borradas + 1;
            ELSE
                v_vivas := v_vivas + 1;
            END IF;
        END IF;

        v_mes := (v_mes + INTERVAL '1 month')::DATE;
    END LOOP;

    RAISE NOTICE 'auditoria: % particiones vacias eliminadas, % conservadas por tener filas',
        v_borradas, v_vivas;
END;
$$;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0005_permiso_auditoria'),
    ]

    operations = [
        migrations.RunSQL(sql=SQL_CREAR, reverse_sql=SQL_DESHACER),
    ]
