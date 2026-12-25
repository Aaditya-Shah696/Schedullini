from django.urls import path

from planning import views

urlpatterns = [
    path("plan", views.plan, name="plan"),
    path("plan/edits", views.plan_edits, name="plan_edits"),
    path("plan/generate", views.plan_generate, name="plan_generate"),
    path("plan/undo", views.plan_undo, name="plan_undo"),
    path("plan/what-if", views.plan_what_if, name="plan_what_if"),
    path("plan/progress", views.plan_progress, name="plan_progress"),
]
