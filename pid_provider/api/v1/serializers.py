from rest_framework import serializers


class EliminatePidV3Serializer(serializers.Serializer):
    pid_v3 = serializers.CharField(max_length=23)
