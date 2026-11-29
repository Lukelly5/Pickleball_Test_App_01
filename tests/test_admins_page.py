import pytest
from django.core import mail
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import Organization, User
from league.models import Invite
from tests.factories import add_player, admin_of

pytestmark = pytest.mark.django_db


@pytest.fixture
def org():
    return Organization.objects.create(name="Waco Regional")


@pytest.fixture
def admin(org):
    return admin_of(org)


@pytest.fixture
def client(admin):
    c = Client()
    c.force_login(admin)
    return c


def second_admin(org, email="b@example.com"):
    return User.objects.create_user(email, "pw", organization=org, is_admin=True)


def flashes(response):
    return [str(m) for m in response.context["messages"]]


def test_lists_admins_and_open_admin_invites(org, admin, client):
    add_player(org, "Ann Admin", "a@example.com")
    second_admin(org, "plain@example.com")
    other = Organization.objects.create(name="Elsewhere")
    admin_of(other, "far@example.com")
    Invite.objects.create(organization=org, email="new@example.com", role=Invite.Role.ADMIN)
    Invite.objects.create(
        organization=org, email="old@example.com", role=Invite.Role.ADMIN,
        expires_at=timezone.now() - timezone.timedelta(days=1),
    )
    Invite.objects.create(
        organization=org, email="done@example.com", role=Invite.Role.ADMIN,
        accepted_at=timezone.now(),
    )
    Invite.objects.create(organization=org, email="pl@example.com", role=Invite.Role.PLAYER)
    html = client.get(reverse("admin_list")).content.decode()
    assert "Ann Admin" in html
    assert "plain@example.com" in html
    assert "far@example.com" not in html
    assert "new@example.com" in html
    assert "Invited" in html and "Active" in html
    assert "/invite/" in html
    for absent in ("old@example.com", "done@example.com", "pl@example.com"):
        assert absent not in html


def test_add_promotes_existing_player_user(org, client):
    user = User.objects.create_user("dana@x.com", "pw", organization=org)
    add_player(org, "Dana", "dana@x.com")
    r = client.post(reverse("admin_add"), {"email": "Dana@X.com"}, follow=True)
    user.refresh_from_db()
    assert user.is_admin
    assert not Invite.objects.exists()
    assert "Dana@X.com is now an admin." in flashes(r)
    other = Client()
    other.force_login(user)
    nav = other.get(reverse("my_games")).content.decode()
    assert "My Events" in nav and "My Games" in nav


def test_add_already_admin(org, admin, client):
    r = client.post(reverse("admin_add"), {"email": "A@example.com"}, follow=True)
    assert "A@example.com is already an admin." in flashes(r)
    assert not Invite.objects.exists()


def test_add_other_org_refused(org, client):
    other = Organization.objects.create(name="Elsewhere")
    far = User.objects.create_user("far@example.com", "pw", organization=other)
    r = client.post(reverse("admin_add"), {"email": "far@example.com"}, follow=True)
    far.refresh_from_db()
    assert not far.is_admin
    assert "That email belongs to an account in another organization." in flashes(r)
    assert not Invite.objects.exists()
    assert mail.outbox == []


def test_add_new_email_invites(org, client):
    player = add_player(org, "Eve", "eve@x.com")
    r = client.post(reverse("admin_add"), {"email": "eve@x.com"}, follow=True)
    invite = Invite.objects.get()
    assert invite.role == Invite.Role.ADMIN and invite.player == player
    assert len(mail.outbox) == 1
    assert "Invite sent to eve@x.com." in flashes(r)
    html = r.content.decode()
    assert "eve@x.com" in html and invite.token in html


def test_add_invalid_email_changes_nothing(org, client):
    for bad in ("", "nope"):
        r = client.post(reverse("admin_add"), {"email": bad})
        assert r.status_code == 200
        assert "role=\"alert\"" in r.content.decode()
    assert not Invite.objects.exists()
    assert mail.outbox == []


def test_remove_admin_keeps_account(org, admin, client):
    other = second_admin(org)
    other.is_staff = True
    other.save()
    r = client.post(reverse("admin_remove", args=[other.pk]), follow=True)
    other.refresh_from_db()
    assert not other.is_admin and other.is_staff
    assert User.objects.filter(pk=other.pk).exists()
    assert r.redirect_chain[-1][0] == reverse("admin_list")


def test_last_admin_disabled_and_refused(org, admin, client):
    html = client.get(reverse("admin_list")).content.decode()
    assert "disabled" in html
    assert "You can't remove the last admin." in html
    r = client.post(reverse("admin_remove", args=[admin.pk]), follow=True)
    admin.refresh_from_db()
    assert admin.is_admin
    assert "You can't remove the last admin." in flashes(r)


def test_remove_counts_under_lock(org, admin):
    b = second_admin(org)
    ca, cb = Client(), Client()
    ca.force_login(admin)
    cb.force_login(b)
    cb.post(reverse("admin_remove", args=[admin.pk]))
    r = cb.post(reverse("admin_remove", args=[b.pk]), follow=True)
    b.refresh_from_db()
    assert b.is_admin
    assert "You can't remove the last admin." in flashes(r)


def test_remove_self_redirects_home(org, admin, client):
    second_admin(org)
    second_admin(org, "c@example.com")
    r = client.post(reverse("admin_remove", args=[admin.pk]))
    assert r.status_code == 302 and r.url == reverse("home")
    admin.refresh_from_db()
    assert not admin.is_admin
    msgs = [str(m) for m in r.wsgi_request._messages]
    assert "You're no longer an admin." in msgs


def test_cancel_invite(org, client):
    invite = Invite.objects.create(organization=org, email="n@x.com", role=Invite.Role.ADMIN)
    r = client.post(reverse("admin_invite_cancel", args=[invite.pk]))
    assert r.status_code == 302
    assert "n@x.com" not in client.get(reverse("admin_list")).content.decode()
    invite.refresh_from_db()
    assert invite.expires_at <= timezone.now()


def test_permissions_and_org(org, admin, client):
    other_org = Organization.objects.create(name="Elsewhere")
    far = admin_of(other_org, "far@example.com")
    far_invite = Invite.objects.create(organization=other_org, email="f@x.com", role=Invite.Role.ADMIN)
    player = User.objects.create_user("p@example.com", "pw", organization=org)
    pc = Client()
    pc.force_login(player)
    for name, args in [("admin_list", []), ("admin_add", []), ("admin_remove", [admin.pk]),
                       ("admin_invite_cancel", [far_invite.pk])]:
        assert pc.post(reverse(name, args=args)).status_code == 403
    assert pc.get(reverse("admin_list")).status_code == 403
    assert client.post(reverse("admin_remove", args=[far.pk])).status_code == 404
    assert client.post(reverse("admin_remove", args=[player.pk])).status_code == 404
    assert client.post(reverse("admin_invite_cancel", args=[far_invite.pk])).status_code == 404
    far.refresh_from_db()
    assert far.is_admin
    for name, args in [("admin_add", []), ("admin_remove", [admin.pk]), ("admin_invite_cancel", [1])]:
        assert client.get(reverse(name, args=args)).status_code == 405


def test_mail_failure_still_creates_invite(org, client, monkeypatch):
    def boom(request, invite):
        raise OSError("smtp down")

    monkeypatch.setattr("accounts.people.send_invite", boom)
    r = client.post(reverse("admin_add"), {"email": "new@example.com"}, follow=True)
    assert "Couldn't send the email. Copy the link instead." in flashes(r)
    assert Invite.objects.filter(email="new@example.com", role=Invite.Role.ADMIN).exists()
    assert "new@example.com" in r.content.decode()
