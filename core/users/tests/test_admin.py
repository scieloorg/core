from secrets import token_urlsafe

import pytest
from django.urls import reverse

from core.users.models import User

pytestmark = pytest.mark.django_db


class TestUserAdmin:
    def test_changelist(self, admin_client):
        url = reverse("admin:users_user_changelist")
        response = admin_client.get(url)
        assert response.status_code == 200

    def test_search(self, admin_client):
        url = reverse("admin:users_user_changelist")
        response = admin_client.get(url, data={"q": "test"})
        assert response.status_code == 200

    def test_add(self, admin_client):
        url = reverse("admin:users_user_add")
        response = admin_client.get(url)
        assert response.status_code == 200

        password = token_urlsafe(24)
        response = admin_client.post(
            url,
            data={
                "username": "test",
                "usable_password": "true",
                "password1": password,
                "password2": password,
            },
        )
        assert response.status_code == 302
        assert User.objects.get(username="test").check_password(password)

    def test_add_without_local_password(self, admin_client):
        response = admin_client.post(
            reverse("admin:users_user_add"),
            data={"username": "external", "usable_password": "false"},
        )
        assert response.status_code == 302
        assert not User.objects.get(username="external").has_usable_password()

    def test_view_user(self, admin_client):
        user = User.objects.get(username="admin")
        url = reverse("admin:users_user_change", kwargs={"object_id": user.pk})
        response = admin_client.get(url)
        assert response.status_code == 200
