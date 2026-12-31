from rest_framework.permissions import BasePermission


class CanEliminatePidProviderXML(BasePermission):
    """
    A eliminação não pode ser desfeita: não basta estar autenticado, é preciso
    ter a permissão de excluir registros de PID.
    """

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.has_perm("pid_provider.delete_pidproviderxml")
        )
