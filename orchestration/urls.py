from django.urls import path

from orchestration.views import SweepStalledHookView, WorkflowResultHookView

app_name = "orchestration"

urlpatterns = [
    path("workflow-result", WorkflowResultHookView.as_view(), name="workflow-result"),
    path("sweep-stalled", SweepStalledHookView.as_view(), name="sweep-stalled"),
]
