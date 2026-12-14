from django.urls import path

from tracker.launcher.views import RunTaskView, TaskIndexView

app_name = "task_launcher"

urlpatterns = [
    path("", TaskIndexView.as_view(), name="index"),
    path("<slug:key>/", RunTaskView.as_view(), name="run"),
]
