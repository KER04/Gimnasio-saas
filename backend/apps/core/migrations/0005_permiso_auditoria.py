"""Permiso ``config.auditoria``: poder LEER la traza que ya se escribe.

## Por qué hacía falta uno nuevo

El sistema registra desde el principio quién autorizó un ingreso sin
membresía vigente, quién anuló una venta o quién restableció una contraseña
(RF-02). Nada de eso se podía consultar: ``apps/auditoria`` solo tenía el
modelo y el servicio de escritura, así que la única forma de responder "¿quién
hizo esto?" era entrar a la base de datos.

Se crea un permiso propio en vez de reutilizar ``config.usuarios``, que era la
opción barata: leer la traza no es administrar cuentas. Con uno propio se le
puede dar a quien lleva la contabilidad sin darle además la capacidad de crear
usuarios o cambiarles la contraseña, que es exactamente lo que no se quiere
mezclar en el módulo que sirve para vigilar.

## Se concede a los gimnasios que YA existen

Un permiso nuevo no lo tiene nadie. Sin esta parte, la pantalla saldría en 403
para todo el mundo en las instalaciones en marcha, incluido el dueño, y habría
que ir rol por rol a mano.

Se le da al rol ``administrador`` y solo a él, igual que ``config.usuarios``:
la traza dice lo que hace el personal, así que darla al administrador de sede
—que es parte de ese personal— sería dejar que se vigile a sí mismo.

Reversible: la marcha atrás borra las concesiones y el permiso.
"""
from django.db import migrations

CODIGO = 'config.auditoria'

CREAR = f"""
INSERT INTO permisos (codigo, modulo, descripcion) VALUES
    ('{CODIGO}', 'config', 'Consultar la traza de auditoría')
ON CONFLICT (codigo) DO NOTHING;

-- A los administradores que ya existen. `ON CONFLICT` porque esta migración
-- tiene que poder volver a pasarse sin duplicar nada.
INSERT INTO roles_permisos (rol_id, permiso_id, tenant_id)
SELECT r.id, p.id, r.tenant_id
  FROM roles r
  CROSS JOIN permisos p
 WHERE r.nombre = 'administrador'
   AND p.codigo = '{CODIGO}'
ON CONFLICT DO NOTHING;
"""

DESHACER = f"""
DELETE FROM roles_permisos
 WHERE permiso_id = (SELECT id FROM permisos WHERE codigo = '{CODIGO}');
DELETE FROM permisos WHERE codigo = '{CODIGO}';
"""


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0004_vistas_zona_horaria_del_tenant'),
    ]

    operations = [
        migrations.RunSQL(sql=CREAR, reverse_sql=DESHACER),
    ]
