"""Settings are read once at import, so each case runs in a fresh Python process."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROBE = (
    "import django; django.setup(); from django.conf import settings as s; "
    "print(s.DEBUG, s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, s.SECURE_SSL_REDIRECT, "
    "'stryde.onrender.com' in s.ALLOWED_HOSTS, s.CSRF_TRUSTED_ORIGINS, "
    "'whitenoise.middleware.WhiteNoiseMiddleware' in s.MIDDLEWARE)"
)


def _run(**env):
    full = {k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_", "RENDER_"))}
    full.update(DJANGO_SETTINGS_MODULE="config.settings", **env)
    return subprocess.run(
        [sys.executable, "-c", PROBE], cwd=ROOT, env=full, capture_output=True, text=True
    )


def test_production_requires_secret_key():
    r = _run(DJANGO_DEBUG="0")
    assert r.returncode != 0
    assert "DJANGO_SECRET_KEY must be set when DEBUG is off." in r.stderr


def test_production_settings_are_secure():
    r = _run(
        DJANGO_DEBUG="0",
        DJANGO_SECRET_KEY="x" * 50,
        RENDER_EXTERNAL_HOSTNAME="stryde.onrender.com",
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == [
        "False", "True", "True", "True", "True", "['https://stryde.onrender.com']", "True",
    ]


def test_dev_defaults_still_work():
    r = _run(DJANGO_DEBUG="1")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["True", "False", "False", "False", "False", "[]", "False"]


def test_sqlite_takes_the_write_lock_up_front():
    """Two workers signing people up at once must wait for each other, not fail with
    "database is locked": IMMEDIATE transactions take the write lock at BEGIN."""
    from django.conf import settings

    options = settings.DATABASES["default"]["OPTIONS"]
    assert options["transaction_mode"] == "IMMEDIATE"
    assert options["timeout"] >= 20


ADMIN_PROBE = (
    "import django; django.setup(); from django.urls import resolve, Resolver404\n"
    "try:\n    resolve('/admin/'); print('mounted')\nexcept Resolver404:\n    print('hidden')"
)


def _resolve_admin(**env):
    full = {k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_", "RENDER_"))}
    full.update(DJANGO_SETTINGS_MODULE="config.settings", **env)
    r = subprocess.run([sys.executable, "-c", ADMIN_PROBE], cwd=ROOT, env=full, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_django_admin_site_hidden_in_production():
    # The demo admin login is public, so /admin/ must not be reachable on the deploy.
    assert _resolve_admin(DJANGO_DEBUG="0", DJANGO_SECRET_KEY="x" * 50) == "hidden"


def test_django_admin_site_mounted_in_development():
    assert _resolve_admin(DJANGO_DEBUG="1") == "mounted"
