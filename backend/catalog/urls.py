from django.urls import path

from catalog import views

urlpatterns = [
    path("catalog/courses", views.courses, name="catalog_courses"),
    path("catalog/courses/<path:code>", views.course, name="catalog_course"),
    path("catalog/majors", views.majors, name="catalog_majors"),
]
