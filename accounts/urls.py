from django.contrib.auth import views as auth_views
from django.urls import path

from . import admins_views, players_views, views

urlpatterns = [
    path("", views.home, name="home"),
    path("login/", views.LoginView.as_view(), name="login"),
    path("logout/", views.LogoutView.as_view(), name="logout"),
    path("invite/<str:token>/", views.invite_accept, name="invite_accept"),
    path("signup/", views.signup, name="signup"),
    path("join/<str:code>/", views.join, name="join"),
    path("players/", players_views.player_list, name="player_list"),
    path("players/new/", players_views.player_create, name="player_create"),
    path("players/<int:pk>/edit/", players_views.player_edit, name="player_edit"),
    path("players/<int:pk>/invite/", players_views.player_invite, name="player_invite"),
    path("players/<int:pk>/invite-link/", players_views.player_invite_link, name="player_invite_link"),
    path("players/<int:pk>/reset-link/", players_views.player_reset_link, name="player_reset_link"),
    path("admins/", admins_views.admin_list, name="admin_list"),
    path("admins/add/", admins_views.admin_add, name="admin_add"),
    path("admins/<int:user_pk>/remove/", admins_views.admin_remove, name="admin_remove"),
    path("admins/invites/<int:pk>/cancel/", admins_views.admin_invite_cancel, name="admin_invite_cancel"),
    path("account/", views.AccountView.as_view(), name="account"),
    path("password-reset/", views.PasswordResetView.as_view(), name="password_reset"),
    path(
        "password-reset/sent/",
        auth_views.PasswordResetDoneView.as_view(),
        name="password_reset_done",
    ),
    path(
        "reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
    path(
        "reset/done/",
        auth_views.PasswordResetCompleteView.as_view(),
        name="password_reset_complete",
    ),
]
