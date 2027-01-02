import pytest
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.db.models import Prefetch
from django.http import HttpRequest, HttpResponseRedirect
from django.test import RequestFactory
from django.urls import reverse
from django.utils.translation import gettext

from core.users.forms import UserAdminChangeForm
from core.users.models import User
from core.users.tests.factories import UserFactory
from core.users.views import CustomUserEditView, UserRedirectView, UserUpdateView, user_detail_view

pytestmark = pytest.mark.django_db


class TestUserUpdateView:
    """
    TODO:
        extracting view initialization code as class-scoped fixture
        would be great if only pytest-django supported non-function-scoped
        fixture db access -- this is a work-in-progress for now:
        https://github.com/pytest-dev/pytest-django/pull/258
    """

    def dummy_get_response(self, request: HttpRequest):
        return None

    def test_get_success_url(self, user: User, rf: RequestFactory):
        view = UserUpdateView()
        request = rf.get("/fake-url/")
        request.user = user

        view.request = request

        assert view.get_success_url() == reverse(
            "users:detail", kwargs={"username": user.username}
        )

    def test_get_object(self, user: User, rf: RequestFactory):
        view = UserUpdateView()
        request = rf.get("/fake-url/")
        request.user = user

        view.request = request

        assert view.get_object() == user

    def test_form_valid(self, user: User, rf: RequestFactory):
        view = UserUpdateView()
        request = rf.get("/fake-url/")

        # Add the session/message middleware to the request
        SessionMiddleware(self.dummy_get_response).process_request(request)
        MessageMiddleware(self.dummy_get_response).process_request(request)
        request.user = user

        view.request = request

        # Initialize the form
        form = UserAdminChangeForm()
        form.cleaned_data = []
        view.form_valid(form)

        messages_sent = [m.message for m in messages.get_messages(request)]
        assert messages_sent == [gettext("Information successfully updated")]


class TestUserRedirectView:
    def test_get_redirect_url(self, user: User, rf: RequestFactory):
        view = UserRedirectView()
        request = rf.get("/fake-url")
        request.user = user

        view.request = request

        assert view.get_redirect_url() == reverse(
            "users:detail", kwargs={"username": user.username}
        )


class TestUserDetailView:
    def test_authenticated(self, user: User, rf: RequestFactory):
        request = rf.get("/fake-url/")
        request.user = UserFactory()

        response = user_detail_view(request, username=user.username)

        assert response.status_code == 200

    def test_not_authenticated(self, user: User, rf: RequestFactory):
        request = rf.get("/fake-url/")
        request.user = AnonymousUser()

        response = user_detail_view(request, username=user.username)
        login_url = reverse(settings.LOGIN_URL)

        assert isinstance(response, HttpResponseRedirect)
        assert response.status_code == 302
        assert response.url == f"{login_url}?next=/fake-url/"


class TestCustomUserEditView:
    def test_get_queryset_prefetches_relations(self, user: User, rf: RequestFactory):
        view = CustomUserEditView()
        request = rf.get("/fake-url/")
        request.user = user
        view.request = request

        queryset = view.get_queryset()

        prefetch_lookups = queryset._prefetch_related_lookups
        lookup_names = []
        for lookup in prefetch_lookups:
            if isinstance(lookup, Prefetch):
                lookup_names.append(lookup.prefetch_through)
            else:
                lookup_names.append(lookup)

        assert "journal" in lookup_names
        assert "collection" in lookup_names
        assert "groups" in lookup_names
        assert "user_permissions" in lookup_names

    def test_get_queryset_returns_all_users(self, user: User, rf: RequestFactory):
        view = CustomUserEditView()
        request = rf.get("/fake-url/")
        request.user = user
        view.request = request

        queryset = view.get_queryset()

        assert user in queryset
