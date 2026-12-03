import re

import pytest

from accounts.models import Organization, User

pytestmark = pytest.mark.django_db


def test_new_orgs_get_distinct_url_safe_join_codes():
    a, b = Organization.objects.create(name="A"), Organization.objects.create(name="B")
    assert a.join_code and a.join_code != b.join_code
    assert re.fullmatch(r"[A-Za-z0-9_-]+", a.join_code)


def test_players_page_shows_copyable_join_link(client):
    org = Organization.objects.create(name="A")
    admin = User.objects.create_user("a@example.com", "x", organization=org, is_admin=True)
    client.force_login(admin)
    html = client.get("/players/").content.decode()
    assert f"http://testserver/join/{org.join_code}/" in html
    assert "Club join link" in html and ">Copy<" in html


def test_join_link_not_in_htmx_rows_partial(client):
    org = Organization.objects.create(name="A")
    client.force_login(User.objects.create_user("a@example.com", "x", organization=org, is_admin=True))
    html = client.get("/players/", headers={"HX-Request": "true"}).content.decode()
    assert "Club join link" not in html
