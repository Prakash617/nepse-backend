"""User auth URL routes."""

from django.urls import path

from apps.users.views import google_login_view, login_view, logout_view, me_view, register_view

urlpatterns = [
    path("register/", register_view, name="register"),
    path("login/", login_view, name="login"),
    path("google/", google_login_view, name="google-login"),
    path("logout/", logout_view, name="logout"),
    path("me/", me_view, name="me"),
]
