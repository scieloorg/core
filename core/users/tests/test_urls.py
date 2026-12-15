import pytest
from django.urls import resolve, reverse

from core.users.models import User

pytestmark = pytest.mark.django_db


def test_detail(user: User):
    assert (
        reverse("users:detail", kwargs={"username": user.username})
        == f"/pt-br/users/{user.username}/"
    )
    assert resolve(f"/pt-br/users/{user.username}/").view_name == "users:detail"


def test_update():
    assert reverse("users:update") == "/pt-br/users/~update/"
    assert resolve("/pt-br/users/~update/").view_name == "users:update"


def test_redirect():
    assert reverse("users:redirect") == "/pt-br/users/~redirect/"
    assert resolve("/pt-br/users/~redirect/").view_name == "users:redirect"
