import pytest
from django.test import Client

from accounts.models import Organization, User
from league.models import Event, GameScore, Match, Player, Team
from tests.factories import add_flight, add_player, add_team, admin_of, make_event

pytestmark = pytest.mark.django_db


@pytest.fixture
def league():
    event = make_event(weeks=4, courts=3, status=Event.Status.PUBLISHED)
    f1 = add_flight(event, level="intermediate", games=(2, 2, 2, 2))
    f2 = add_flight(event, level="advanced", games=(2, 2, 2, 2))
    dink = add_team(f1, "Dinkers")
    smash = add_team(f1, "Smashers")
    add_team(f2, "Lobsters")
    add_team(f2, "Kings")
    m = Match.objects.create(
        flight=f1, week=event.weeks.get(number=1), round_no=1, court_no=1, team_a=dink, team_b=smash
    )
    GameScore.objects.create(match=m, game_no=1, points_a=11, points_b=7)
    m.winner, m.status = dink, Match.Status.FINAL
    m.save()
    event.ensure_share_token()
    return event


@pytest.fixture
def client(league):
    c = Client()
    c.force_login(admin_of(league.organization))
    return c


def url(event, query=""):
    return f"/events/{event.pk}/standings/{query}"


def test_admin_sees_tables(client, league):
    r = client.get(url(league))
    html = r.content.decode()
    assert r.status_code == 200
    assert "Intermediate" in html and "Advanced" in html
    assert "after Week 1" in html
    tab = html.split(f'href="/events/{league.pk}/standings/"')[1].split(">")[0]
    assert 'aria-current="page"' in tab


def test_player_sees_you(league):
    team = Team.objects.get(name="Dinkers")
    player = team.players.first()
    user = User.objects.create_user("p@example.com", "pw", organization=league.organization)
    Player.objects.filter(pk=player.pk).update(user=user)
    c = Client()
    c.force_login(user)
    html = c.get(url(league)).content.decode()
    assert "data-you" in html
    row = html.split("Dinkers")[1].split("</tr>")[0]
    assert "You" in row


def test_share_page(league):
    c = Client()
    r = c.get(f"/s/{league.share_token}/standings/")
    html = r.content.decode()
    assert r.status_code == 200 and r["X-Robots-Tag"] == "noindex"
    assert "data-you" not in html and "data-nav" not in html
    assert "Intermediate" in html


def test_empty_state(client, league):
    Match.objects.all().delete()
    html = client.get(url(league)).content.decode()
    assert "Standings appear after the first score is entered." in html


def test_flight_without_scores_shows_zeros(client, league):
    html = client.get(url(league)).content.decode()
    assert "No scores yet" in html and "Lobsters" in html


def test_filter_flight(client, league):
    from league.models import Flight

    f2 = Flight.objects.get(division__level="advanced")
    html = client.get(url(league, f"?flight={f2.pk}")).content.decode()
    assert "Advanced" in html and "<h2" in html
    assert "Intermediate —" not in html and "Dinkers" not in html


def test_junk_filters(client, league):
    for q in ("?flight=abc", "?division=nope"):
        r = client.get(url(league, q))
        html = r.content.decode()
        assert r.status_code == 200
        assert "Intermediate" in html and "Advanced" in html


def test_htmx_partial(client, league):
    r = client.get(url(league), HTTP_HX_REQUEST="true")
    assert "<html" not in r.content.decode()
    assert "HX-Request" in r["Vary"]
    r = client.get(url(league), HTTP_HX_REQUEST="true", HTTP_HX_HISTORY_RESTORE_REQUEST="true")
    assert "<html" in r.content.decode()


def test_draft_guard(client, league):
    Event.objects.filter(pk=league.pk).update(status=Event.Status.DRAFT)
    r = client.get(url(league))
    assert r.status_code == 302 and "preview" in r["Location"]
    user = User.objects.create_user("q@example.com", "pw", organization=league.organization)
    c = Client()
    c.force_login(user)
    assert c.get(url(league)).status_code == 404


def test_other_org_404(client, league):
    other = Organization.objects.create(name="Other")
    c = Client()
    c.force_login(admin_of(other, "o@example.com"))
    assert c.get(url(league)).status_code == 404


def test_tonight_button_plain(client, league):
    html = client.get(url(league)).content.decode()
    link = html.split("?view=tonight")[1].split(">")[0]
    assert "hx-target" not in link
    tag = html.split('<a href="')
    tonight = [t for t in tag if t.startswith(f"/events/{league.pk}/schedule/?view=tonight")][0]
    assert "hx-target" not in tonight.split(">")[0]


def test_phone_columns_hidden(client, league):
    html = client.get(url(league)).content.decode()
    for label in ("Pct", "PF", "PA"):
        th = html.split(f">{label}</th>")[0].rsplit("<th", 1)[1]
        assert "hidden md:table-cell" in th
