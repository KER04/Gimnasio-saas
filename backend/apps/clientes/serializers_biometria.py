"""Serializers de biometría (RF-15): huellas y lectores.

Aparte de ``serializers.py`` porque no tienen nada que ver con la ficha del
cliente: aquí se maneja un dato sensible con reglas propias.
"""
import base64
import datetime

from django.utils import timezone
from rest_framework import serializers

from apps.organizacion.models import Sede

from .models import AutorizacionDatos, DispositivoBiometrico, HuellaCliente


class HuellaSerializer(serializers.ModelSerializer):
    """Una huella enrolada.

    NUNCA expone ``plantilla_cifrada``: la plantilla solo sale del servidor
    por el endpoint de sincronización del agente, y solo hacia un lector
    autenticado. Aquí se enseña qué dedos hay tomados y con qué calidad, que
    es lo que necesita la ficha del cliente.
    """

    dedo_nombre = serializers.CharField(source='get_dedo_display', read_only=True)

    class Meta:
        model = HuellaCliente
        fields = ('id', 'dedo', 'dedo_nombre', 'calidad', 'formato', 'fecha_captura')
        read_only_fields = fields


class EnrolarHuellaSerializer(serializers.Serializer):
    """Alta de una huella.

    La plantilla llega en base64 porque viaja en JSON: son bytes binarios del
    SDK y no hay forma de meterlos en un campo de texto sin codificar.
    """

    dedo = serializers.ChoiceField(choices=HuellaCliente.DedoHuella.choices)
    plantilla = serializers.CharField(
        help_text='Plantilla del SDK en base64. No la imagen: la imagen no se guarda nunca.',
    )
    calidad = serializers.IntegerField(min_value=0, max_value=100)
    formato = serializers.CharField(required=False, max_length=30)

    def validate_plantilla(self, valor):
        try:
            crudo = base64.b64decode(valor, validate=True)
        except Exception:
            raise serializers.ValidationError('La plantilla no es base64 válido.')
        if not crudo:
            raise serializers.ValidationError('La plantilla está vacía.')
        return crudo

    def validate_calidad(self, valor):
        # `ck_huellas_calidad` ya lo impone, pero además una plantilla mala
        # condena al socio a que el lector no lo reconozca cada mañana. Se
        # avisa antes de guardarla, no después.
        if valor < 40:
            raise serializers.ValidationError(
                'La calidad de la captura es demasiado baja para usarla a diario. '
                'Limpia el sensor y el dedo, y vuelve a intentarlo.',
            )
        return valor

    def validate(self, datos):
        """El consentimiento biométrico es OBLIGATORIO y aparte del de datos.

        La Ley 1581 trata la biometría como dato sensible: sin autorización
        expresa y vigente no se puede capturar. El cliente puede haber
        aceptado el tratamiento general y NEGADO este, y el sistema tiene que
        dejarlo entrar igual por cédula (RF-15, casos alternos).
        """
        cliente = self.context['cliente']
        autorizacion = cliente.autorizaciones.filter(
            tipo=AutorizacionDatos.TipoAutorizacion.BIOMETRIA,
        ).first()

        if autorizacion is None or not autorizacion.otorgada:
            raise serializers.ValidationError({
                'dedo': (
                    'Este cliente no ha autorizado el uso de su huella. Regístralo en '
                    'su ficha antes de enrolar: la biometría es un dato sensible y '
                    'exige autorización expresa.'
                ),
            })
        if autorizacion.revocada_en is not None:
            raise serializers.ValidationError({
                'dedo': 'El cliente revocó su autorización biométrica.',
            })
        return datos


class AutorizacionBiometricaSerializer(serializers.Serializer):
    """Otorgar o retirar la autorización biométrica de un cliente.

    Un solo booleano a propósito: no hay medias tintas legales entre
    "autoriza" y "no autoriza", y la fecha la pone el servidor -- dejarla en
    manos del cliente HTTP permitiría antedatar un consentimiento.
    """

    otorgada = serializers.BooleanField()


class DispositivoSerializer(serializers.ModelSerializer):
    """Un lector instalado en una sede.

    ``token_hash`` no aparece por ningún lado: el token se enseña UNA vez al
    registrarlo, igual que las contraseñas generadas, y de la base solo sale
    su hash.
    """

    sede_nombre = serializers.CharField(source='sede.nombre', read_only=True)

    class Meta:
        model = DispositivoBiometrico
        fields = (
            'id', 'nombre', 'identificador', 'modelo', 'sede', 'sede_nombre',
            'activo', 'ultima_sincronizacion', 'creado_en',
        )
        read_only_fields = ('id', 'ultima_sincronizacion', 'creado_en')
        extra_kwargs = {
            'modelo': {'required': False},
            'activo': {'required': False},
        }

    def validate_sede(self, valor):
        # RLS ya hace que una sede de otro gimnasio no exista aquí.
        if not valor.activa:
            raise serializers.ValidationError('Esa sede está cerrada.')
        return valor

    def validate_identificador(self, valor):
        identificador = valor.strip()
        if not identificador:
            raise serializers.ValidationError(
                'El identificador no puede estar vacío: es lo que distingue a este '
                'lector de otro en la misma sede.',
            )
        existentes = DispositivoBiometrico.objects.filter(identificador__iexact=identificador)
        if self.instance is not None:
            existentes = existentes.exclude(pk=self.instance.pk)
        if existentes.exists():
            raise serializers.ValidationError('Ya hay un lector con ese identificador.')
        return identificador


class PlantillaSincronizadaSerializer(serializers.Serializer):
    """Lo que el agente descarga por cada huella de su sede.

    Va la plantilla EN CLARO, en base64: el agente la necesita para poder
    comparar sin conexión. Sale del servidor solo por HTTPS y solo hacia un
    lector que se autenticó con su token.
    """

    cliente_id = serializers.IntegerField()
    cliente_nombre = serializers.CharField()
    huella_id = serializers.IntegerField()
    dedo = serializers.CharField()
    formato = serializers.CharField()
    plantilla = serializers.CharField()


class AsistenciaPorHuellaSerializer(serializers.Serializer):
    """Lo que el agente reporta cuando reconoce a alguien."""

    cliente = serializers.IntegerField()
    #: Calidad de la captura que produjo el reconocimiento, para poder
    #: detectar lectores que se están ensuciando.
    calidad = serializers.IntegerField(required=False, min_value=0, max_value=100)
    #: Cuándo entró de VERDAD.
    #:
    #: El agente guarda las entradas mientras no hay internet y las manda
    #: cuando vuelve. Sin este campo, una mañana entera de asistencias
    #: quedaría registrada a la hora en que se restableció la conexión, y el
    #: informe de horas pico —que es para lo que se mira— diría cualquier
    #: cosa. Opcional: si no viene, se usa el momento de la petición.
    fecha_hora = serializers.DateTimeField(required=False)

    #: Si esta entrada estuvo esperando en la cola del agente.
    #:
    #: Va aparte de ``fecha_hora`` y no se deduce de ella: el agente manda la
    #: hora SIEMPRE, también en el caso normal, porque siempre es más exacta
    #: que el momento en que llega la petición. Deducirlo marcaba como
    #: "registrada sin conexión" absolutamente toda entrada por huella, y la
    #: columna dejaba de distinguir nada.
    registrado_offline = serializers.BooleanField(required=False, default=False)

    def validate_fecha_hora(self, valor):
        """El agente no puede fechar una entrada donde le convenga.

        El reloj del PC del mostrador lo pone cualquiera, así que este campo
        es un dato que el servidor acepta pero no se cree del todo: sirve
        para corregir un retraso de reporte, no para inventar historia. Se
        admite hasta un día hacia atrás —de sobra para el corte de red más
        largo que tiene sentido— y nada hacia adelante.
        """
        ahora = timezone.now()
        if valor > ahora + datetime.timedelta(minutes=5):
            raise serializers.ValidationError('Esa hora está en el futuro.')
        if valor < ahora - datetime.timedelta(days=1):
            raise serializers.ValidationError(
                'Esa entrada es de hace más de un día: no se registra con esa fecha.',
            )
        return valor


class IntentoFallidoSerializer(serializers.Serializer):
    """Un intento que no reconoció a nadie.

    No lleva plantilla ni imagen: guardar biometría de alguien sin
    identificar no tendría base legal. Solo el hecho y su calidad, que sirven
    para saber si el sensor necesita limpieza.
    """

    calidad_captura = serializers.IntegerField(required=False, allow_null=True,
                                               min_value=0, max_value=100)
