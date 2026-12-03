"""URL configuration for Stryde."""
from django.conf import settings
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("", include("accounts.urls")),
    path("", include("league.urls")),
]

# The deployed demo publishes its admin login, so Django's admin site is local-only.
if settings.ADMIN_SITE_ENABLED:
    urlpatterns.insert(0, path("admin/", admin.site.urls))
