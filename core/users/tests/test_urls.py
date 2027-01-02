import pytest
from django.urls import resolve, reverse
from django.utils.translation import override

from core.users.models import User

pytestmark = pytest.mark.django_db


@pytest.fixture(params=["pt-br", "es", "en"])
def language(request):
    with override(request.param):
        yield request.param


def test_detail(user: User, language):
    path = f"/{language}/users/{user.username}/"
    assert reverse("users:detail", kwargs={"username": user.username}) == path
    assert resolve(path).view_name == "users:detail"


def test_update(language):
    path = f"/{language}/users/~update/"
    assert reverse("users:update") == path
    assert resolve(path).view_name == "users:update"


def test_redirect(language):
    path = f"/{language}/users/~redirect/"
    assert reverse("users:redirect") == path
    assert resolve(path).view_name == "users:redirect"
