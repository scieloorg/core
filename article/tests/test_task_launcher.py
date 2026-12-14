import inspect
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import RequestFactory, TestCase
from django.urls import reverse
from wagtail.admin.menu import admin_menu

from article.task_launcher import ARTICLE_TASKS, FIELDS
from collection.models import Collection
from tracker.launcher.registry import SIGNATURE_ONLY_PARAMS, get_task
from tracker.models import TaskTracker
from tracker.wagtail_hooks import RUN_TASKS_PARENT_MENU

User = get_user_model()

HARVEST_DELAY = "article.tasks.task_harvest_articles.delay"


class ArticleTaskRegistryTest(TestCase):
    def test_registry_matches_task_signatures(self):
        """
        Todo parâmetro da task está no formulário ou em ``hidden_params``
        (exceto usuário e continuação), e o formulário não tem campo que a
        task não aceite.
        """
        for launchable_task in ARTICLE_TASKS:
            with self.subTest(task=launchable_task.key):
                signature = inspect.signature(launchable_task.task.run)
                params = set(signature.parameters) - set(SIGNATURE_ONLY_PARAMS) - {"self"}
                fields = set(launchable_task.field_names)
                hidden = set(launchable_task.hidden_params)
                self.assertFalse(fields & hidden, "campo também está em hidden_params")
                self.assertEqual(fields | hidden, params)
                self.assertTrue(fields <= set(FIELDS))
                self.assertEqual(
                    len(launchable_task.field_names), len(fields), "campo repetido"
                )

    def test_all_are_registered(self):
        for launchable_task in ARTICLE_TASKS:
            self.assertIs(get_task(launchable_task.key), launchable_task)

    def test_tracker_names_are_the_task_names(self):
        # tarefas retomáveis registram com o nome da própria task
        # (ver tracker.execution.resumable.start_resumable)
        for launchable_task in ARTICLE_TASKS:
            self.assertEqual(launchable_task.tracker_names, (launchable_task.task.name,))


class HarvestFormTest(TestCase):
    def setUp(self):
        Collection.objects.create(acron3="scl", main_name="SciELO Brasil")
        self.harvest = get_task("harvest_articles")

    def test_empty_form_gives_task_defaults(self):
        form = self.harvest.build_form(data={})
        self.assertTrue(form.is_valid(), form.errors)
        defaults = {
            name: p.default
            for name, p in inspect.signature(self.harvest.task.run).parameters.items()
        }
        # campos vazios equivalem aos valores padrão da task
        # (None/False são equivalentes para as opções booleanas)
        for name, value in form.task_kwargs().items():
            self.assertEqual(bool(value), bool(defaults[name]), name)

    def test_form_kwargs(self):
        form = self.harvest.build_form(
            data={
                "collection_acron_list": ["scl"],
                "journal_acron_list": "rsp; bjmbr, rsp",
                "from_date": "2024-01-31",
                "until_date": "2024-02-29",
                "opac_url": " https://www.scielo.br ",
                "limit": "50",
                "stop": "3",
                "force_update": "on",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        kwargs = form.task_kwargs()
        self.assertEqual(kwargs["collection_acron_list"], ["scl"])
        self.assertEqual(kwargs["journal_acron_list"], ["bjmbr", "rsp"])
        self.assertEqual(kwargs["from_date"], "2024-01-31")
        self.assertEqual(kwargs["until_date"], "2024-02-29")
        self.assertEqual(kwargs["opac_url"], "https://www.scielo.br")
        self.assertEqual(kwargs["limit"], 50)
        self.assertEqual(kwargs["stop"], 3)
        self.assertIsNone(kwargs["timeout"])
        self.assertIs(kwargs["force_update"], True)
        self.assertIs(kwargs["export_to_articlemeta"], False)

    def test_invalid_values(self):
        form = self.harvest.build_form(
            data={
                "collection_acron_list": ["nope"],
                "from_date": "2024-02-31",
                "limit": "0",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertEqual(
            set(form.errors), {"collection_acron_list", "from_date", "limit"}
        )


class ArticleTaskViewsTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="admin", email="a@example.com", password="x"
        )
        Collection.objects.create(acron3="scl", main_name="SciELO Brasil")
        self.client.force_login(self.admin)
        self.index_url = reverse("task_launcher:index")
        self.harvest_url = reverse("task_launcher:run", args=["harvest_articles"])

    def test_index_lists_tasks_and_recent_runs(self):
        TaskTracker.create(name="article.tasks.task_harvest_articles", item="scl-rsp")
        response = self.client.get(self.index_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.harvest_url)
        self.assertContains(response, "scl-rsp")
        self.assertContains(
            response,
            reverse("wagtailsnippets_tracker_tasktracker:list")
            + "?name=article.tasks.task_harvest_articles",
        )

    def test_run_tasks_is_first_item_of_tasks_menu(self):
        request = RequestFactory().get("/admin/")
        request.user = self.admin
        top_level = admin_menu.render_component(request)
        tasks_menu = next(i for i in top_level if i.name == RUN_TASKS_PARENT_MENU)
        self.assertEqual(tasks_menu.menu_items[0].url, self.index_url)
        self.assertNotIn("run-tasks", [i.name for i in top_level])
        # o menu compartilhado não é alterado
        again = next(
            i
            for i in admin_menu.render_component(request)
            if i.name == RUN_TASKS_PARENT_MENU
        )
        urls = [i.url for i in again.menu_items]
        self.assertEqual(urls.count(self.index_url), 1)

    def test_form_renders(self):
        response = self.client.get(self.harvest_url)
        self.assertEqual(response.status_code, 200)
        for name in get_task("harvest_articles").field_names:
            self.assertContains(response, f'name="{name}"')

    def test_unknown_task_is_404(self):
        response = self.client.get(
            reverse("task_launcher:run", args=["nope"]), follow=True
        )
        self.assertEqual(response.status_code, 404)

    def test_post_schedules_the_task(self):
        with patch(HARVEST_DELAY) as delay:
            response = self.client.post(
                self.harvest_url,
                {
                    "collection_acron_list": ["scl"],
                    "journal_acron_list": "rsp",
                    "from_date": "2024-01-31",
                    "force_update": "on",
                },
            )
        self.assertRedirects(response, self.index_url, fetch_redirect_response=False)
        delay.assert_called_once_with(
            user_id=self.admin.id,
            username="admin",
            collection_acron_list=["scl"],
            journal_acron_list=["rsp"],
            from_date="2024-01-31",
            until_date=None,
            opac_url=None,
            limit=None,
            stop=None,
            timeout=None,
            force_update=True,
            auto_solve_pid_conflict=False,
            export_to_articlemeta=False,
        )

    def test_invalid_post_does_not_schedule(self):
        with patch(HARVEST_DELAY) as delay:
            response = self.client.post(self.harvest_url, {"from_date": "abc"})
        self.assertEqual(response.status_code, 200)
        delay.assert_not_called()

    def test_only_superusers(self):
        staff = User.objects.create_user(username="editor", password="x")
        staff.user_permissions.add(Permission.objects.get(codename="access_admin"))
        self.client.force_login(staff)
        for url in (self.index_url, self.harvest_url):
            # o admin do Wagtail transforma o PermissionDenied em redirecionamento
            response = self.client.get(url)
            self.assertIn(response.status_code, (302, 403), url)
            if response.status_code == 302:
                self.assertNotIn("/tracker/tasks/", response["Location"], url)
        with patch(HARVEST_DELAY) as delay:
            self.client.post(self.harvest_url, {})
        delay.assert_not_called()
        home = self.client.get(reverse("wagtailadmin_home"))
        self.assertNotContains(home, self.index_url)
