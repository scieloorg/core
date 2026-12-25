from wagtail.permission_policies import ModelPermissionPolicy


class UserScopedPermissionPolicy(ModelPermissionPolicy):
    """
    ModelPermissionPolicy que também restringe os registros por usuário.
    As subclasses definem filter_queryset(queryset, user).
    """

    def filter_queryset(self, queryset, user):
        raise NotImplementedError

    def user_has_permission_for_instance(self, user, action, instance):
        return (
            self.user_has_permission(user, action)
            and self.filter_queryset(self.model._default_manager.all(), user)
            .filter(pk=instance.pk)
            .exists()
        )
