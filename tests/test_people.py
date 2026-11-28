from datetime import timedelta

import pytest
from django.conf import settings
from django.core import mail
from django.test import Client, RequestFactory
from django.utils import timezone

from accounts.invites import invite_url, issue_invite, open_invite, reset_url, send_invite
from accounts.models import Organization, User
from accounts.people import (
    account_statuses,
    email_in_other_org,
    invite_player,
    link_matching_users,
)
from league.models import Invite, Player
from tests.factories import add_flight, add_player, add_team, admin_of, make_event

pytestmark = pytest.mark.django_db


@pytest.fixture
def org():
    return Organization.objects.create(name="Waco Regional")


@pytest.fixture
def request_():
    return RequestFactory().get("/")


def _invite(org, email, role="player", **kw):
    return Invite.objects.create(organization=org, email=email, role=role, **kw)


def _open_count(org, email):
    now = timezone.now()
    return Invite.objects.filter(
        organization=org, email__iexact=email, accepted_at=None, expires_at__gt=now
    ).count()


def _status(player):
    return account_statuses([player], timezone.now())[player.pk]


def test_issue_expires_previous_both_roles(org):
    _invite(org, "sam@x.com", "admin")
    _invite(org, "sam@x.com", "player")
    new = issue_invite(org, "sam@x.com", "player")
    assert _open_count(org, "sam@x.com") == 1
    assert open_invite(org.pk, "sam@x.com") == new


def test_issue_is_case_insensitive(org):
    old = _invite(org, "Sam@x.com")
    issue_invite(org, "sam@x.com", "player")
    old.refresh_from_db()
    assert old.is_expired()


def test_send_invite_one_mail_with_link(org, request_):
    invite = issue_invite(org, "sam@x.com", "player")
    send_invite(request_, invite)
    assert len(mail.outbox) == 1
    msg = mail.outbox[0]
    assert msg.subject == "You're invited to Waco Regional on Stryde"
    assert msg.to == ["sam@x.com"]
    assert invite_url(request_, invite) in msg.body
    assert "7 days" in msg.body


def test_send_invite_body_is_not_html_escaped(request_):
    org = Organization.objects.create(name="Smith & Sons O'Brien League")
    send_invite(request_, issue_invite(org, "sam@x.com", "player"))
    body = mail.outbox[0].body
    assert "Smith & Sons O'Brien League" in body
    assert "&amp;" not in body and "&#x27;" not in body


def test_send_invite_uses_default_from_email(org, request_):
    send_invite(request_, issue_invite(org, "sam@x.com", "player"))
    assert mail.outbox[0].from_email == settings.DEFAULT_FROM_EMAIL


def test_status_active_linked(org):
    user = User.objects.create_user("u@x.com", "pw", organization=org)
    assert _status(Player.objects.create(organization=org, name="L", user=user)) == "active"


def test_status_active_by_email_any_case(org):
    User.objects.create_user("dana@x.com", "pw", organization=org)
    assert _status(add_player(org, "Dana", "Dana@X.com")) == "active"


def test_status_invited_by_admin_invite_email(org):
    _invite(org, "pat@x.com", "admin")
    assert _status(add_player(org, "Pat", "pat@x.com")) == "invited"


def test_status_invited_by_player_fk(org):
    p = add_player(org, "NoMail")
    _invite(org, "other@x.com", player=p)
    assert _status(p) == "invited"


def test_status_not_invited(org):
    assert _status(add_player(org, "Nobody", "n@x.com")) == "not_invited"
    assert _status(add_player(org, "Blank")) == "not_invited"


def test_status_ignores_expired_and_accepted(org):
    now = timezone.now()
    a = add_player(org, "A", "a@x.com")
    b = add_player(org, "B", "b@x.com")
    _invite(org, "a@x.com", expires_at=now - timedelta(days=1))
    _invite(org, "b@x.com", accepted_at=now)
    assert account_statuses([a, b], now) == {a.pk: "not_invited", b.pk: "not_invited"}


def test_status_other_org_user_not_active(org):
    other = Organization.objects.create(name="Elsewhere")
    User.objects.create_user("dana@x.com", "pw", organization=other)
    assert _status(add_player(org, "Dana", "dana@x.com")) == "not_invited"


def test_status_is_bulk(org, django_assert_max_num_queries):
    players = [add_player(org, f"P{i}", f"p{i}@x.com") for i in range(10)]
    with django_assert_max_num_queries(3):
        account_statuses(players, timezone.now())


def test_link_matching_users_links_once(org):
    other = Organization.objects.create(name="Elsewhere")
    user = User.objects.create_user("dana@x.com", "pw", organization=org)
    mine = add_player(org, "Dana", "Dana@x.com")
    theirs = add_player(other, "Dana2", "dana@x.com")
    link_matching_users([mine, theirs])
    mine.refresh_from_db()
    theirs.refresh_from_db()
    assert mine.user == user
    assert theirs.user is None

    again = add_player(org, "Dana3", "dana@x.com")
    link_matching_users([again])
    again.refresh_from_db()
    assert again.user is None
    mine.refresh_from_db()
    assert mine.user == user


def test_invite_player_send_reuses_admin_invite(org, request_):
    boss = admin_of(org)
    p = add_player(org, "Pat", "pat@x.com")
    old = _invite(org, "pat@x.com", "admin")
    invite = invite_player(request_, p, boss, send=True)
    old.refresh_from_db()
    assert invite.role == "admin"
    assert invite.player == p
    assert old.is_expired()
    assert _open_count(org, "pat@x.com") == 1
    assert len(mail.outbox) == 1


def test_invite_player_send_creates_player_invite(org, request_):
    boss = admin_of(org)
    p = add_player(org, "Pat", "pat@x.com")
    invite = invite_player(request_, p, boss, send=True)
    assert invite.role == "player"
    assert invite.created_by == boss
    assert len(mail.outbox) == 1


def test_invite_player_copy_reuses_open(org, request_):
    p = add_player(org, "Pat", "pat@x.com")
    existing = _invite(org, "pat@x.com", "admin")
    assert invite_player(request_, p, admin_of(org), send=False) == existing
    assert mail.outbox == []


def test_invite_player_copy_creates_without_mail(org, request_):
    p = add_player(org, "Pat", "pat@x.com")
    invite = invite_player(request_, p, admin_of(org), send=False)
    assert invite.role == "player"
    assert invite.player == p
    assert mail.outbox == []


def test_reset_url_sets_password(org, request_):
    user = User.objects.create_user("u@x.com", "old", organization=org)
    client = Client()
    first = client.get(reset_url(request_, user).replace("http://testserver", ""))
    assert first.status_code == 302
    page = client.get(first["Location"])
    assert page.status_code == 200
    done = client.post(first["Location"], {"new_password1": "Br4nd-new-pw!", "new_password2": "Br4nd-new-pw!"})
    assert done.status_code == 302
    assert Client().login(username="u@x.com", password="Br4nd-new-pw!")


def test_email_in_other_org(org):
    other = Organization.objects.create(name="Elsewhere")
    User.objects.create_user("a@x.com", "pw", organization=other)
    User.objects.create_user("b@x.com", "pw", organization=None)
    User.objects.create_user("c@x.com", "pw", organization=org)
    assert email_in_other_org(org, "A@x.com")
    assert email_in_other_org(org, "b@x.com")
    assert not email_in_other_org(org, "c@x.com")
    assert not email_in_other_org(org, "nobody@x.com")


def test_teams_tab_and_status_agree():
    event = make_event(status="published")
    org = event.organization
    team = add_team(add_flight(event), "Kings", [add_player(org, "Dana", "Dana@X.com")])
    User.objects.create_user("dana@x.com", "pw", organization=org)
    client = Client()
    client.force_login(admin_of(org))
    html = client.get(f"/events/{event.pk}/teams/").content.decode()
    assert team.name in html
    line = html.split("Dana")[1].split("</li>")[0]
    assert 'data-status="active"' in line
