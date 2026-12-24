from django.urls import include, path, re_path

from core.views import healthz, spa

urlpatterns = [
    path("healthz", healthz, name="healthz"),
    path("api/", include("catalog.urls")),
    path("api/", include("planning.urls")),
    path("api/", include("agentchat.urls")),
    path("api/", include("transcripts.urls")),
    path("api/", include("accounts.urls")),
    # Client-side routes; a dot means a missing file, which should stay a 404.
    re_path(r"^(?!api/|static/)[^.]+$", spa, name="spa"),
]
