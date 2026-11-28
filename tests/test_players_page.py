import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.invites import open_invite
from accounts.models import Organization, User
from league.models import Event, Invite, Player
from tests.factories import add_flight, add_player, add_team, admin_of, make_event

pytestmark = pytest.mark.django_db

EMPTY = "No players yet. Players are added when you create teams, or here."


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


def names(html):
    return [n for n in ("Zed", "adam", "Bea", "Joanne", "Cal") if n in html]


def test_admin_only(org):
    user = User.objects.create_user("p@example.com", "pw", organization=org)
    c = Client()
    c.force_login(user)
    assert c.get(reverse("player_list")).status_code == 403
    assert c.get(reverse("player_create")).status_code == 403
    assert Client().get(reverse("player_list")).status_code == 302


def test_lists_org_players_sorted(org, client):
    for n in ("Zed", "adam", "Bea"):
        add_player(org, n)
    other = Organization.objects.create(name="Other")
    add_player(other, "Cal")
    html = client.get(reverse("player_list")).content.decode()
    assert html.index("adam") < html.index("Bea") < html.index("Zed")
    assert "Cal" not in html


def test_search_name_or_email(org, client):
    add_player(org, "Joanne")
    add_player(org, "Bea", "ann@x.com")
    add_player(org, "Cal", "cal@x.com")
    html = client.get(reverse("player_list"), {"q": "ann"}).content.decode()
    assert "Joanne" in html and "Bea" in html and "Cal" not in html
    frag = client.get(reverse("player_list"), {"q": "ann"}, HTTP_HX_REQUEST="true").content.decode()
    assert "<html" not in frag and "Joanne" in frag and "Cal" not in frag


def test_teams_column(org, client):
    old = make_event("Old League", status=Event.Status.COMPLETED)
    old.start_date = old.start_date.replace(year=2026)
    old.save()
    new = make_event("New League")
    p = add_player(org, "Dana")
    add_team(add_flight(old), "Oldies", players=(p, add_player(org, "X1")))
    t = add_team(add_flight(new), "Newbies", players=(p, add_player(org, "X2")))
    html = client.get(reverse("player_list"), {"q": "Dana"}).content.decode()
    assert "Newbies · New League" in html and "Oldies · Old League" in html
    assert html.index("Newbies") < html.index("Oldies")
    assert html.count("data-muted") == 1
    t.withdrawn_at = timezone.now()
    t.save()
    html = client.get(reverse("player_list"), {"q": "Dana"}).content.decode()
    assert html.count("data-muted") == 2


def test_badges(org, client):
    user = User.objects.create_user("act@x.com", "pw", organization=org)
    linked = add_player(org, "Linked", "act@x.com")
    inv = add_player(org, "Invd", "inv@x.com")
    Invite.objects.create(organization=org, email="inv@x.com", role="player", player=inv)
    add_player(org, "Nope", "no@x.com")
    html = client.get(reverse("player_list")).content.decode()
    assert "Active" in html and "Invited" in html and "Not invited" in html
    linked.refresh_from_db()
    assert linked.user_id == user.pk


def test_empty_state(client):
    html = client.get(reverse("player_list")).content.decode()
    assert EMPTY in html and "Add player" in html


def test_add_player(org, client):
    url = reverse("player_create")
    r = client.post(url, {"name": "Ann", "email": "ann@x.com"})
    assert r.status_code == 302 and r.url == reverse("player_list")
    assert Player.objects.get(email="ann@x.com").organization == org
    r = client.post(url, {"name": "Bob", "email": "ANN@x.com"})
    assert "Ann already uses that email." in r.content.decode()
    assert Player.objects.count() == 1
    User.objects.create_user("o@y.com", "pw", organization=Organization.objects.create(name="O"))
    r = client.post(url, {"name": "Bob", "email": "o@y.com"})
    assert "That email belongs to an account in another organization." in r.content.decode()
    assert client.post(url, {"name": "Bob", "email": ""}).status_code == 302
    assert Player.objects.count() == 2


def test_add_htmx(client):
    r = client.get(reverse("player_create"), HTTP_HX_REQUEST="true")
    assert "<html" not in r.content.decode() and "<form" in r.content.decode()
    r = client.post(reverse("player_create"), {"name": "Ann"}, HTTP_HX_REQUEST="true")
    assert r.status_code == 200 and r["HX-Redirect"] == reverse("player_list")


def test_edit_player_name(org, client):
    p = add_player(org, "Ann", "ann@x.com")
    r = client.post(reverse("player_edit", args=[p.pk]), {"name": "Anne", "email": "ann@x.com"})
    assert r.status_code == 302
    p.refresh_from_db()
    assert p.name == "Anne"


def test_edit_active_email_locked(org, client):
    user = User.objects.create_user("ann@x.com", "pw", organization=org)
    p = Player.objects.create(organization=org, name="Ann", email="ann@x.com", user=user)
    url = reverse("player_edit", args=[p.pk])
    assert "This is their login email." in client.get(url).content.decode()
    client.post(url, {"name": "Ann", "email": "new@x.com"})
    p.refresh_from_db()
    assert p.email == "ann@x.com"


def test_edit_pending_email_expires_invite(org, client):
    p = add_player(org, "Ann", "old@x.com")
    Invite.objects.create(organization=org, email="old@x.com", role="player", player=p)
    assert open_invite(org.pk, "old@x.com")
    client.post(reverse("player_edit", args=[p.pk]), {"name": "Ann", "email": "new@x.com"})
    p.refresh_from_db()
    assert p.email == "new@x.com"
    assert open_invite(org.pk, "old@x.com") is None


def test_edit_duplicate_email_changes_nothing(org, client):
    add_player(org, "Bob", "bob@x.com")
    p = add_player(org, "Ann", "old@x.com")
    inv = Invite.objects.create(organization=org, email="old@x.com", role="player", player=p)
    r = client.post(reverse("player_edit", args=[p.pk]), {"name": "Anne", "email": "Bob@x.com"})
    assert "Bob already uses that email." in r.content.decode()
    p.refresh_from_db()
    assert (p.name, p.email) == ("Ann", "old@x.com")
    assert Player.objects.get(name="Bob").email == "bob@x.com"
    assert open_invite(org.pk, "old@x.com") == inv


def test_edit_matching_same_org_user_links(org, client):
    user = User.objects.create_user("login@x.com", "pw", organization=org)
    p = add_player(org, "Ann", "old@x.com")
    client.post(reverse("player_edit", args=[p.pk]), {"name": "Ann", "email": "login@x.com"})
    p.refresh_from_db()
    assert p.user_id == user.pk


def test_wrong_org_edit_404(client):
    other = Organization.objects.create(name="Other")
    p = add_player(other, "Cal")
    url = reverse("player_edit", args=[p.pk])
    assert client.get(url).status_code == 404
    assert client.post(url, {"name": "X"}).status_code == 404


def test_nav_shows_players(client):
    html = client.get(reverse("player_list")).content.decode()
    assert f'href="{reverse("player_list")}"' in html
