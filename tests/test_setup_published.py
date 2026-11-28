import html as htmllib
from datetime import datetime, timezone

import pytest
from django.contrib.messages import get_messages

from accounts.models import User
from league.models import Event, Flight, Match, Team
from league.scheduling import generate_event
from league.setup import COMPLETED_LOCKED, PUBLISHED_LOCKED, WITHDRAW_HINT
from league.team_edits import withdraw_team
from tests.factories import add_flight, add_player, add_team, admin_of, make_event

pytestmark = pytest.mark.django_db

STEPS = ("basics", "scoring", "flights", "teams", "games")
NEXT = {"basics": "scoring", "scoring": "flights", "flights": "teams", "teams": "games", "games": "games"}


@pytest.fixture
def setup(client):
    event = make_event(weeks=4, courts=2)
    flight = add_flight(event, games=(1, 1, 1, 1))
    for n in "ABCD":
        add_team(flight, n)
    generate_event(event)
    client.force_login(admin_of(event.organization))
    return event, flight


def publish(event):
    Event.objects.filter(pk=event.pk).update(status=Event.Status.PUBLISHED)
    event.refresh_from_db()


def complete(event):
    Event.objects.filter(pk=event.pk).update(status=Event.Status.COMPLETED)
    event.refresh_from_db()


def save_team(client, event, flight, team, **fields):
    members = list(team.members.select_related("player").order_by("pk"))
    data = {"action": "save_team", "flight": flight.pk, "team": team.pk, "name": team.name,
            "player1": f"{members[0].player.name} <{members[0].player.email}>" if members[0].player.email else members[0].player.name,
            "player2": members[1].player.name}
    data.update(fields)
    return client.post(f"/events/{event.pk}/setup/teams/?flight={flight.pk}", data)


def page(client, event, step, query=""):
    return htmllib.unescape(client.get(f"/events/{event.pk}/setup/{step}/{query}").content.decode())


def text(response):
    return htmllib.unescape(response.content.decode())


def flashes(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


def snapshot():
    return list(Match.objects.order_by("pk").values_list("pk", "team_a", "team_b", "week", "round_no", "court_no"))


def members(team):
    return set(team.members.values_list("player__name", flat=True))


def stale(event):
    event.refresh_from_db()
    return event.schedule_stale


def test_published_banner_on_every_step(client, setup):
    event, _ = setup
    for step in STEPS:
        assert PUBLISHED_LOCKED not in page(client, event, step)
    publish(event)
    for step in STEPS:
        assert PUBLISHED_LOCKED in page(client, event, step)
    complete(event)
    for step in STEPS:
        html = page(client, event, step)
        assert COMPLETED_LOCKED in html and PUBLISHED_LOCKED not in html


def test_published_rename_keeps_games(client, setup):
    event, flight = setup
    publish(event)
    before = snapshot()
    assert save_team(client, event, flight, Team.objects.get(name="A"), name="Aces").status_code == 302
    assert Team.objects.filter(name="Aces").exists()
    assert snapshot() == before and not stale(event)


def test_published_swap_keeps_games_and_not_stale(client, setup):
    event, flight = setup
    publish(event)
    add_player(event.organization, "Newbie")
    team = Team.objects.get(name="A")
    before = snapshot()
    assert save_team(client, event, flight, team, player2="Newbie").status_code == 302
    assert members(team) == {"A A", "Newbie"}
    assert snapshot() == before and not stale(event)


def test_published_swap_keeps_roster_rule(client, setup):
    event, flight = setup
    publish(event)
    team = Team.objects.get(name="A")
    response = save_team(client, event, flight, team, player2="")
    assert response.status_code == 200
    assert "Add both players, or leave both blank." in text(response)
    assert members(team) == {"A A", "A B"}


def test_published_new_team_refused(client, setup):
    event, flight = setup
    publish(event)
    response = client.post(f"/events/{event.pk}/setup/teams/?flight={flight.pk}",
                           {"action": "save_team", "flight": flight.pk, "name": "E", "player1": "P1", "player2": "P2"})
    assert not Team.objects.filter(name="E").exists() and Team.objects.count() == 4
    assert PUBLISHED_LOCKED in text(response)


def test_published_team_from_other_flight_refused(client, setup):
    event, flight = setup
    publish(event)
    other = add_flight(event, level="advanced", format="mixed")
    stranger = add_team(other, "Z")
    client.post(f"/events/{event.pk}/setup/teams/?flight={flight.pk}",
                {"action": "save_team", "flight": flight.pk, "team": stranger.pk, "name": "Y",
                 "player1": "P1", "player2": "P2"})
    assert not Team.objects.filter(name="Y").exists()
    stranger.refresh_from_db()
    assert stranger.name == "Z"


@pytest.mark.parametrize("data", [{}, {"confirm": "1"}])
def test_published_delete_refused(client, setup, data):
    event, flight = setup
    publish(event)
    team = Team.objects.get(name="A")
    before = snapshot()
    response = client.post(f"/events/{event.pk}/setup/teams/{team.pk}/delete/", data)
    assert response.status_code == 302
    assert Team.objects.filter(pk=team.pk).exists() and snapshot() == before
    assert PUBLISHED_LOCKED in flashes(response)


def test_published_teams_page_has_no_add_or_delete(client, setup):
    event, flight = setup
    publish(event)
    html = page(client, event, "teams", f"?flight={flight.pk}")
    assert "+ Add team" not in html
    assert "/delete/" not in html
    for team in Team.objects.all():
        assert f"&edit={team.pk}" in html
    assert WITHDRAW_HINT in html
    assert f'href="/events/{event.pk}/teams/"' in html


def test_published_withdrawn_team_not_editable(client, setup):
    event, flight = setup
    publish(event)
    team = Team.objects.get(name="A")
    withdraw_team(event, team.pk, User.objects.get(), datetime(2027, 3, 10, tzinfo=timezone.utc))
    html = page(client, event, "teams", f"?flight={flight.pk}")
    assert ">A<" in html
    assert f"&edit={team.pk}" not in html
    assert f"&edit={Team.objects.get(name='B').pk}" in html
    save_team(client, event, flight, team, name="Aces")
    team.refresh_from_db()
    assert team.name == "A"


def test_published_basics_only_name(client, setup):
    event, _ = setup
    publish(event)
    client.post(f"/events/{event.pk}/setup/basics/",
                {"name": "Fall League", "start_date": "2027-03-02", "weeks": "4", "courts": "5", "nav": "next"})
    event.refresh_from_db()
    assert (event.name, event.courts) == ("Fall League", 2)


def test_published_scoring_only_score_entry(client, setup):
    event, _ = setup
    publish(event)
    before = (event.points_to_win, event.player_score_entry)
    client.post(f"/events/{event.pk}/setup/scoring/", {
        "match_format": event.match_format, "points_to_win": before[0] + 4,
        "win_by_two": "on" if event.win_by_two else "",
        "player_score_entry": "" if before[1] else "on", "nav": "next",
    })
    event.refresh_from_db()
    assert (event.points_to_win, event.player_score_entry) == (before[0], not before[1])


def test_published_flights_and_games_refused(client, setup):
    event, flight = setup
    publish(event)
    before = snapshot()
    client.post(f"/events/{event.pk}/setup/flights/", {"cells": ["advanced:mixed"], "nav": "next"})
    assert list(Flight.objects.filter(division__event=event)) == [flight]
    data = {f"f{flight.pk}-plan": "custom", **{f"f{flight.pk}-w{i}": "2" for i in range(1, 5)}, "confirm": "1"}
    response = client.post(f"/events/{event.pk}/setup/games/generate/", data)
    assert snapshot() == before
    assert PUBLISHED_LOCKED in flashes(response)


def test_completed_refuses_everything(client, setup):
    event, flight = setup
    complete(event)
    team = Team.objects.get(name="A")
    add_player(event.organization, "Newbie")
    assert 'disabled' in page(client, event, "basics").split('name="name"')[1].split(">")[0]
    response = client.post(f"/events/{event.pk}/setup/basics/",
                           {"name": "Fall League", "start_date": "2027-03-02", "weeks": "4", "courts": "2"},
                           follow=True)
    assert COMPLETED_LOCKED in text(response)
    response = client.post(f"/events/{event.pk}/setup/scoring/", {
        "match_format": event.match_format, "points_to_win": event.points_to_win,
        "player_score_entry": "" if event.player_score_entry else "on",
    }, follow=True)
    assert COMPLETED_LOCKED in text(response)
    for fields in ({"name": "Aces"}, {"player2": "Newbie"}):
        response = save_team(client, event, flight, team, **fields)
        assert COMPLETED_LOCKED in text(response)
    before_entry = event.player_score_entry
    event.refresh_from_db()
    team.refresh_from_db()
    assert (event.name, event.player_score_entry) == ("Spring Tuesday League", before_entry)
    assert team.name == "A" and members(team) == {"A A", "A B"}


@pytest.mark.parametrize("lock", [publish, complete])
def test_navigation_never_blocked(client, setup, lock):
    event, _ = setup
    lock(event)
    for step in STEPS:
        data = {"nav": "next", **({"name": event.name} if step == "basics" else {})}
        response = client.post(f"/events/{event.pk}/setup/{step}/", data)
        assert response.status_code == 302, step
        assert response.url == f"/events/{event.pk}/setup/{NEXT[step]}/"


def test_draft_unchanged(client, setup):
    event, flight = setup
    assert save_team(client, event, flight, Team.objects.get(name="A"), name="Aces").status_code == 302
    assert Team.objects.filter(name="Aces").exists() and not stale(event)
    client.post(f"/events/{event.pk}/setup/teams/?flight={flight.pk}",
                {"action": "save_team", "flight": flight.pk, "name": "E", "player1": "P1", "player2": "P2"})
    assert Team.objects.filter(name="E").exists()
    add_player(event.organization, "Newbie")
    save_team(client, event, flight, Team.objects.get(name="B"), player2="Newbie")
    assert stale(event)
    client.post(f"/events/{event.pk}/setup/teams/{Team.objects.get(name='C').pk}/delete/")
    assert not Team.objects.filter(name="C").exists()


def test_draft_team_delete_is_one_click(client, setup):
    event, _ = setup
    team = Team.objects.get(name="A")
    client.post(f"/events/{event.pk}/setup/teams/{team.pk}/delete/")
    assert not Team.objects.filter(pk=team.pk).exists()


def test_junk_delete_param_is_ignored(client, setup):
    event, flight = setup
    publish(event)
    for junk in ("x", "99999"):
        assert client.get(f"/events/{event.pk}/setup/teams/?flight={flight.pk}&delete={junk}").status_code == 200


def test_weeks_hint_matches_mode(client, setup):
    event, _ = setup
    published_hint = "This league is published, so the weeks can't change."
    completed_hint = "This league is completed, so the weeks can't change."
    html = page(client, event, "basics")
    assert published_hint not in html and completed_hint not in html
    publish(event)
    html = page(client, event, "basics")
    assert published_hint in html and "Scores have been entered" not in html
    complete(event)
    html = page(client, event, "basics")
    assert completed_hint in html and published_hint not in html
