import html as html_lib
import re

import pytest
from django.core import mail
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import Organization, User
from league.models import Invite, Player
from tests.factories import add_player, admin_of

pytestmark = pytest.mark.django_db

HX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def org():
    return Organization.objects.create(name="Waco Regional")


@pytest.fixture
def client(org):
    c = Client()
    c.force_login(admin_of(org))
    return c


def url(name, player):
    return reverse(name, args=[player.pk])


def accept_urls(html):
    return re.findall(r"http://testserver/invite/[\w-]+/?", html)


def test_send_invite(org, client):
    p = add_player(org, "Dana", "dana@x.com")
    r = client.post(url("player_invite", p), **HX)
    assert r.status_code == 200
    assert len(mail.outbox) == 1
    html = r.content.decode()
    assert "Invite sent to dana@x.com." in html
    assert len(accept_urls(html)) == 1
    assert Invite.objects.get(player=p).token in html
    assert "Invited" in client.get(reverse("player_list")).content.decode()


def test_send_invite_full_page_flashes(org, client):
    p = add_player(org, "Dana", "dana@x.com")
    r = client.post(url("player_invite", p))
    assert r.status_code == 200
    assert "Invite sent to dana@x.com." in r.content.decode()


def test_resend_replaces_link(org, client):
    p = add_player(org, "Dana", "dana@x.com")
    client.post(url("player_invite", p), **HX)
    first = Invite.objects.get(player=p)
    html = client.post(url("player_invite", p), **HX).content.decode()
    first.refresh_from_db()
    assert first.expires_at <= timezone.now()
    new = Invite.objects.filter(player=p, expires_at__gt=timezone.now()).get()
    assert new.token in html and first.token not in html
    assert "Resend" in client.get(reverse("player_list")).content.decode()


def test_copy_link_no_mail(org, client):
    p = add_player(org, "Dana", "dana@x.com")
    r = client.post(url("player_invite_link", p), **HX)
    html = r.content.decode()
    assert mail.outbox == []
    assert Invite.objects.get(player=p).token in html
    assert "Invited" in client.get(reverse("player_list")).content.decode()
    again = client.post(url("player_invite_link", p), **HX).content.decode()
    assert accept_urls(again) == accept_urls(html)
    assert Invite.objects.filter(player=p).count() == 1


def test_no_email_player_refused(org, client):
    p = add_player(org, "Dana")
    html = client.get(reverse("player_list")).content.decode()
    assert "Add an email first" in html and "disabled" in html
    for name in ("player_invite", "player_invite_link"):
        r = client.post(url(name, p), **HX)
        assert r.status_code == 200
        assert "Add an email first" in r.content.decode()
        assert client.post(url(name, p)).status_code == 400
    assert not Invite.objects.exists()


def test_active_player_gets_reset_not_invite(org, client):
    p = add_player(org, "Dana", "dana@x.com")
    User.objects.create_user("dana@x.com", "pw", organization=org)
    html = client.get(reverse("player_list")).content.decode()
    assert "Copy reset link" in html and "Send invite" not in html
    assert client.post(url("player_invite", p)).status_code == 400
    assert client.post(url("player_invite_link", p)).status_code == 400
    r = client.post(url("player_invite", p), **HX)
    assert r.status_code == 200 and "already has an account" in r.content.decode()
    assert not Invite.objects.exists()
    r = client.post(url("player_reset_link", p), **HX)
    assert r.status_code == 200 and "/reset/" in r.content.decode()


def test_reset_link_refused_for_non_active(org, client):
    p = add_player(org, "Dana", "dana@x.com")
    r = client.post(url("player_reset_link", p), **HX)
    assert r.status_code == 200 and "/reset/" not in r.content.decode()
    assert "Only players with an account can have a reset link." in r.content.decode()
    assert client.post(url("player_reset_link", p)).status_code == 400


def test_actions_require_post_and_org(org, client):
    p = add_player(org, "Dana", "dana@x.com")
    other = add_player(Organization.objects.create(name="Other"), "Cal", "cal@x.com")
    for name in ("player_invite", "player_invite_link", "player_reset_link"):
        assert client.get(url(name, p)).status_code == 405
        assert client.post(url(name, other)).status_code == 404
        member = User.objects.create_user(f"{name}@x.com", "pw", organization=org)
        c = Client()
        c.force_login(member)
        assert c.post(url(name, p)).status_code == 403


def test_mail_failure_still_shows_copy_link(org, client, monkeypatch):
    def boom(request, invite):
        raise OSError("smtp down")

    monkeypatch.setattr("accounts.people.send_invite", boom)
    p = add_player(org, "Dana", "dana@x.com")
    r = client.post(url("player_invite", p), **HX)
    html = html_lib.unescape(r.content.decode())
    assert r.status_code == 200
    assert "Couldn't send the email. Copy the link instead." in html
    assert Invite.objects.get(player=p).token in html


def test_org_less_admin_refused_everywhere(org):
    p = add_player(org, "Dana", "dana@x.com")
    root = User.objects.create_superuser("root@x.com", "pw")
    c = Client()
    c.force_login(root)
    assert c.get(reverse("player_list")).status_code == 404
    assert c.get(reverse("player_create")).status_code == 404
    assert c.post(reverse("player_create"), {"name": "N", "email": "n@x.com"}).status_code == 404
    assert c.post(url("player_invite", p)).status_code == 404
    assert c.post(url("player_reset_link", p)).status_code == 404
    assert c.get(reverse("admin_list")).status_code == 404
    assert c.post(reverse("admin_add"), {"email": "nobody@x.com"}).status_code == 404
    assert c.post(reverse("admin_remove", args=[root.pk])).status_code == 404
    assert not Invite.objects.exists()
    assert Player.objects.count() == 1
    assert User.objects.count() == 1
