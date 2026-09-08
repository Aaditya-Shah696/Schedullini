from django.urls import path

from transcripts import views

urlpatterns = [
    path("transcripts", views.upload, name="transcript_upload"),
    path("transcripts/<str:transcript_id>", views.detail, name="transcript_detail"),
    path("transcripts/<str:transcript_id>/confirm", views.confirm, name="transcript_confirm"),
]
