from django.urls import path

from accounts import views

urlpatterns = [
    path("me", views.me, name="me"),
    path("demo", views.demo, name="demo"),
]
