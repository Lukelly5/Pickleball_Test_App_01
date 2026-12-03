import html as htmllib
import re

import pytest
from django.core import mail
from django.core.management import call_command
from django.test import Client

from accounts.models import User
from league.models import Event, Invite, Match, Player, Team
from league.setup import COMPLETED_LOCKED, PUBLISHED_LOCKED, WITHDRAW_HINT

pytestmark = pytest.mark.django_db

PASSWORD = "pickleball"


@pytest.fixture(autouse=True)
def debug_on(settings):
    settings.DEBUG = True  # seed_demo refuses to run with DEBUG off


@pytest.fixture
def demo(client):
    call_command("seed_demo", "--tonight")
    return client


def text(response):
    return htmllib.unescape(response.content.decode())


def badge(html, email):
    """The status badge text on the Players row that shows this email."""
    row = html.split(email)[1].split("</tr>")[0]
    return re.search(r'data-status="[a-z_]+"[^>]*>([^<]+)<', row).group(1)


def test_walkthrough_invite_a_player(demo):
    demo.login(username="admin@example.com", password=PASSWORD)
    target = Player.objects.get(email="blake.adams@example.com")

    page = text(demo.get("/players/?q=Blake"))
    assert "Blake Adams" in page and badge(page, target.email) == "Not invited"

    r = demo.post(f"/players/{target.pk}/invite/")
    assert r.status_code == 200 and len(mail.outbox) == 1
    assert mail.outbox[0].to == [target.email]
    invite = Invite.objects.get(email=target.email, accepted_at=None)
    assert badge(text(demo.get("/players/?q=Blake")), target.email) == "Invited"

    fresh = Client()
    url = f"/invite/{invite.token}/"
    assert fresh.get(url).status_code == 200
    r = fresh.post(url, {"new_password1": "Zq7-tidal-meadow-91", "new_password2": "Zq7-tidal-meadow-91"}, follow=True)
    assert r.redirect_chain[-1][0] == "/me/" and "My Games" in text(r)
    assert User.objects.get(email=target.email).organization_id == target.organization_id

    assert badge(text(demo.get("/players/?q=Blake")), target.email) == "Active"


def test_walkthrough_add_and_remove_an_admin(demo):
    demo.login(username="admin@example.com", password=PASSWORD)
    player_user = User.objects.get(email="player@example.com")

    demo.post("/admins/add/", {"email": "player@example.com"})
    player_user.refresh_from_db()
    assert player_user.is_admin

    nav = Client()
    nav.login(username="player@example.com", password=PASSWORD)
    page = text(nav.get("/events/"))
    assert 'href="/events/"' in page and 'href="/me/"' in page

    page = text(demo.get("/admins/"))
    assert f"/admins/{player_user.pk}/remove/" in page
    demo.post(f"/admins/{player_user.pk}/remove/")
    player_user.refresh_from_db()
    assert not player_user.is_admin
    assert nav.get("/events/").status_code in (302, 403, 404)
    assert nav.get("/me/").status_code == 200

    page = text(demo.get("/admins/"))
    assert f"/admins/{player_user.pk}/remove/" not in page
    assert "You can't remove the last admin." in page


def test_walkthrough_my_games(demo):
    from django.db.models import Q
    from django.utils import timezone

    me = Player.objects.get(email="player@example.com")
    my_teams = list(me.teams.all())
    mine = Q(team_a__in=my_teams) | Q(team_b__in=my_teams)

    # Score one of their Week 1 games as admin so a record is not 0-0.
    scored = Match.objects.filter(mine, week__number=1).order_by("pk").first()
    demo.login(username="admin@example.com", password=PASSWORD)
    url = f"/events/{scored.week.event_id}/matches/{scored.pk}/score/"
    assert demo.post(url, {"g1a": "11", "g1b": "5", "g2a": "11", "g2b": "7"}).status_code == 302
    scored.refresh_from_db()
    winner, loser = scored.winner, (scored.team_b if scored.winner_id == scored.team_a_id else scored.team_a)

    nxt = (
        Match.objects.filter(mine, week__date__gte=timezone.localdate(), status="scheduled")
        .select_related("week", "team_a", "team_b", "flight__division__event")
        .order_by("week__date", "round_no", "court_no")
        .first()
    )
    opponent = nxt.team_b if nxt.team_a in my_teams else nxt.team_a

    player = Client()
    player.login(username="player@example.com", password=PASSWORD)
    page = text(player.get("/me/"))
    assert "Next up" in page
    assert nxt.week.event.name in page and f"Week {nxt.week.number}" in page and "Tonight" in page
    assert f"Round {nxt.round_no}" in page and f"Court </span><b>{nxt.court_no}</b>" in page
    assert f"vs {opponent.name}" in page
    assert "Schedule" in page and "Standings" in page
    expected = sorted("1–0" if t == winner else "0–1" if t == loser else "0–0" for t in my_teams)
    shown = sorted(re.findall(r'tabular-nums text-ink">(\d+–\d+)<', page))
    assert shown == expected
    assert shown != ["0–0"] * len(my_teams)


def test_walkthrough_published_setup(demo):
    demo.login(username="admin@example.com", password=PASSWORD)
    league = Event.objects.get(name="Spring Tuesday League")
    assert league.status == Event.Status.PUBLISHED
    base = f"/events/{league.pk}/setup"
    matches = list(Match.objects.order_by("pk").values_list("pk", "team_a", "team_b", "week", "round_no", "court_no"))

    assert PUBLISHED_LOCKED in text(demo.get(f"{base}/basics/"))
    team = Team.objects.filter(flight__division__event=league).order_by("pk").first()
    flight = team.flight
    teams_url = f"{base}/teams/?flight={flight.pk}"
    members = list(team.members.select_related("player").order_by("pk"))
    spare = Player.objects.filter(organization=league.organization, teams=None).first()
    if spare is None:
        spare = Player.objects.create(organization=league.organization, name="Spare Sam")

    def save(**over):
        data = {"action": "save_team", "flight": flight.pk, "team": team.pk, "name": team.name,
                "player1": members[0].player.name, "player2": members[1].player.name}
        data.update(over)
        return demo.post(teams_url, data)

    # Rename the event.
    demo.post(f"{base}/basics/", {"name": "Spring Tuesday Classic"})
    league.refresh_from_db()
    assert league.name == "Spring Tuesday Classic"

    # Rename a team, then swap a player; the games stay as they were.
    assert save(name="Renamed Ravens").status_code == 302
    team.refresh_from_db()
    assert team.name == "Renamed Ravens"
    assert save(name="Renamed Ravens", player2=spare.name).status_code == 302
    assert set(team.members.values_list("player_id", flat=True)) == {members[0].player_id, spare.pk}
    assert list(Match.objects.order_by("pk").values_list("pk", "team_a", "team_b", "week", "round_no", "court_no")) == matches
    assert Match.objects.filter(team_a=team).exists() or Match.objects.filter(team_b=team).exists()
    league.refresh_from_db()
    assert not league.schedule_stale

    # Flights and games steps are read-only.
    for step in ("flights", "games"):
        assert PUBLISHED_LOCKED in text(demo.get(f"{base}/{step}/"))
    page = text(demo.get(teams_url))
    assert "+ Add team" not in page and "/delete/" not in page and WITHDRAW_HINT in page

    # A typed delete is refused.
    r = demo.post(f"/events/{league.pk}/setup/teams/{team.pk}/delete/", {"confirm": "1"}, follow=True)
    assert Team.objects.filter(pk=team.pk).exists()
    assert PUBLISHED_LOCKED in text(r)

    # Completed leagues are read-only.
    Event.objects.filter(pk=league.pk).update(status=Event.Status.COMPLETED)
    assert COMPLETED_LOCKED in text(demo.get(f"{base}/basics/"))
