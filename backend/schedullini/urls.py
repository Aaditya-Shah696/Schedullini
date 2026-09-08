from django.urls import include, path

from core.views import healthz

urlpatterns = [
    path("healthz", healthz, name="healthz"),
    path("api/", include("catalog.urls")),
    path("api/", include("planning.urls")),
    path("api/", include("agentchat.urls")),
    path("api/", include("transcripts.urls")),
    path("api/", include("accounts.urls")),
]
