"""Acceso concedido a mano por el proveedor, con fecha de caducidad.

`NULL` = sin límite, que es como quedan todos los gimnasios existentes: una
migración no puede dejar a nadie fuera de su propio sistema.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('plataforma', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='tenant',
            name='acceso_hasta',
            field=models.DateField(blank=True, null=True),
        ),
    ]
