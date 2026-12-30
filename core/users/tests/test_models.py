import pytest
from django.utils.translation import get_language

from core.users.models import User

pytestmark = pytest.mark.django_db


def test_user_get_absolute_url(user: User):
    assert user.get_absolute_url() == f"/{get_language()}/users/{user.username}/"
