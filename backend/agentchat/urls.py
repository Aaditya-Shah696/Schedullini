from django.urls import path

from agentchat import views

urlpatterns = [
    path("chat/threads", views.threads, name="chat_threads"),
    path("chat/threads/<str:thread_id>", views.thread_detail, name="chat_thread_detail"),
    path("chat/threads/<str:thread_id>/messages", views.thread_messages, name="chat_thread_messages"),
]
