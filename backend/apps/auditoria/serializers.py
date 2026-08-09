"""Lectura de la traza de auditoría (RF-02).

## Los nombres no salen de una relación

``Auditoria`` guarda ``usuario_id`` y ``sede_id`` como enteros planos, sin
clave foránea, y es deliberado: la traza tiene que sobrevivir a que se
elimine el usuario que hizo la acción. Justo por eso el ORM no puede traer
los nombres solo, y resolverlos fila por fila serían dos consultas por
registro.

Se resuelven en LOTE: una consulta de usuarios y una de sedes por página, y
un diccionario. Con veinte filas por página la diferencia entre esto y el
camino ingenuo son 2 consultas frente a 41.

Un usuario ya eliminado no aparece en el diccionario y su nombre queda en
``None``; la fila sigue siendo válida y se enseña con su id. Perder el nombre
es el precio de que la traza sobreviva, y es el precio correcto.
"""
from rest_framework import serializers

from .models import Auditoria


class AuditoriaSerializer(serializers.ModelSerializer):
    """Una entrada de la traza, con los nombres ya resueltos.

    Los tres campos ``*_nombre`` los rellena la vista a través del contexto,
    no una consulta por fila. Ver el docstring del módulo.
    """

    usuario_nombre = serializers.SerializerMethodField()
    sede_nombre = serializers.SerializerMethodField()
    accion_nombre = serializers.CharField(source='get_accion_display', read_only=True)

    #: ``True`` cuando quien actuó fue el PROVEEDOR y no el gimnasio.
    #:
    #: La columna ``usuario_plataforma_id`` existe desde el principio para
    #: distinguirlo —un restablecimiento de contraseña hecho desde soporte no
    #: puede parecer hecho por el propio gimnasio— y hasta ahora no la leía
    #: nadie.
    es_soporte = serializers.SerializerMethodField()

    class Meta:
        model = Auditoria
        fields = (
            'id', 'fecha_hora', 'accion', 'accion_nombre', 'entidad', 'entidad_id',
            'usuario_id', 'usuario_nombre', 'sede_id', 'sede_nombre',
            'es_soporte', 'valor_anterior', 'valor_nuevo', 'ip',
        )
        read_only_fields = fields

    def get_usuario_nombre(self, obj):
        if obj.usuario_plataforma_id is not None:
            return 'Soporte del proveedor'
        return self.context.get('usuarios', {}).get(obj.usuario_id)

    def get_sede_nombre(self, obj):
        return self.context.get('sedes', {}).get(obj.sede_id)

    def get_es_soporte(self, obj):
        return obj.usuario_plataforma_id is not None
