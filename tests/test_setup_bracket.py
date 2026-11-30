"""Slice 9, Task 5: tournament format, seeds, pools and advancing teams in the wizard."""

import re

import pytest

from accounts.models import Organization
from league import pools
from league.models import Event, Pool
from league.setup import PUBLISHED_LOCKED, step_done
from tests.factories import add_flight, add_team, admin_of, make_event, make_tournament

pytestmark = pytest.mark.django_db
BASICS = {
    "name": "Shootout", "start_date": "2027-03-13", "courts": "4",
    "window_minutes": "180", "game_minutes": "15", "nav": "next",
}


def text(response) -> str:
    return re.sub(r"\s+", " ", response.content.decode())


@pytest.fixture
def admin(client):
    user = admin_of(Organization.objects.get_or_create(name="Waco Regional")[0])
    client.force_login(user)
    return user


def tournament(n=6, fmt="pools", n_pools=1):
    event = make_tournament(fmt=fmt)
    event.setup_step = 5
    event.save()
    flight = add_flight(event, games=())
    for i in range(1, n + 1):
        team = add_team(flight, f"T{i}")
        team.seed = i
        team.save()
    if fmt == "pools":
        pools.set_pool_count(flight, n_pools)
    return event, flight


def teams_url(event, flight):
    return f"/events/{event.pk}/setup/teams/?flight={flight.pk}"


def games_url(event):
    return f"/events/{event.pk}/setup/games/"


def test_basics_tournament_saves_format_and_third_place(client, admin):
    event, _ = tournament()
    page = text(client.get(f"/events/{event.pk}/setup/basics/"))
    assert "Pool play, then bracket" in page and "Straight bracket" in page
    assert "Third-place match" in page
    client.post(
        f"/events/{event.pk}/setup/basics/",
        {**BASICS, "tournament_format": "bracket", "third_place": "on"},
    )
    event.refresh_from_db()
    assert (event.tournament_format, event.third_place) == ("bracket", True)


def test_basics_new_tournament_defaults_to_pools(client, admin):
    page = text(client.get("/events/new/?type=tournament"))
    assert re.search(r'value="pools"[^>]*checked', page)
    client.post("/events/new/", {**BASICS, "type": "tournament"})
    assert Event.objects.get(name="Shootout").tournament_format == "pools"


def test_basics_league_has_no_format_field(client, admin):
    page = text(client.get("/events/new/"))
    assert 'name="tournament_format"' not in page and 'name="third_place"' not in page


def test_new_pool_flight_gets_pool_a(client, admin):
    event = make_tournament()
    client.post(f"/events/{event.pk}/setup/flights/", {"cells": ["beginner:mens"], "nav": "next"})
    flight = event.divisions.get().flights.get()
    assert list(flight.pools.values_list("name", flat=True)) == ["A"]


def test_teams_seed_up_moves_team(client, admin):
    event, flight = tournament(3)
    t3 = flight.teams.get(name="T3")
    response = client.post(teams_url(event, flight), {"seed": f"{t3.pk}:up", "flight": flight.pk})
    assert response.status_code == 302
    assert [t.name for t in pools.seeded_teams(flight)] == ["T1", "T3", "T2"]
    page = text(client.get(teams_url(event, flight)))
    assert page.index(">T1<") < page.index(">T3<") < page.index(">T2<")


def test_teams_pool_count_splits_snake(client, admin):
    event, flight = tournament(6)
    client.post(teams_url(event, flight), {"pools": "2", "action": "pools", "flight": flight.pk})
    assert {t.name: t.pool.name for t in pools.seeded_teams(flight)} == {
        "T1": "A", "T2": "B", "T3": "B", "T4": "A", "T5": "A", "T6": "B",
    }
    page = text(client.get(teams_url(event, flight)))
    assert 'name="pools"' in page and "Pools" in page


def test_teams_pool_count_out_of_range_refused(client, admin):
    event, flight = tournament(6)
    client.post(teams_url(event, flight), {"pools": "9", "action": "pools", "flight": flight.pk})
    assert flight.pools.count() == 1


def test_teams_move_team_to_other_pool(client, admin):
    event, flight = tournament(6, n_pools=2)
    t1 = flight.teams.get(name="T1")
    b = flight.pools.get(name="B")
    client.post(
        teams_url(event, flight),
        {"pools": "2", "action": "pools", "flight": flight.pk, f"pool_of_{t1.pk}": b.pk},
    )
    t1.refresh_from_db()
    assert t1.pool == b and pools.pool_sizes(flight) == [2, 4]


def test_teams_pool_problem_blocks_step(client, admin):
    event, flight = tournament(3, n_pools=2)
    assert step_done(event)["teams"] is False
    page = text(client.get(teams_url(event, flight)))
    message = f"{flight.name} needs at least 2 teams in every pool.".replace("'", "&#x27;")
    assert message in page


def test_teams_pool_controls_hidden_for_straight_bracket(client, admin):
    event, flight = tournament(4, fmt="bracket")
    page = text(client.get(teams_url(event, flight)))
    assert 'name="pools"' not in page and "pool_of_" not in page
    assert 'name="seed"' in page


def test_league_teams_step_has_no_seed_controls(client, admin):
    event = make_event(weeks=2)
    flight = add_flight(event)
    add_team(flight, "A")
    add_team(flight, "B")
    page = text(client.get(teams_url(event, flight)))
    assert 'name="seed"' not in page and 'name="pools"' not in page


def test_games_advance_saved_per_flight(client, admin):
    event, flight = tournament(8, n_pools=2)
    prefix = f"f{flight.pk}"
    page = text(client.get(games_url(event)))
    assert "Teams advancing per pool" in page
    client.post(games_url(event), {f"{prefix}-games": "3", f"{prefix}-advance": "2", "nav": "stay"})
    flight.refresh_from_db()
    assert flight.advance_per_pool == 2


def test_games_advance_larger_than_smallest_pool_refused(client, admin):
    event, flight = tournament(10, n_pools=3)
    assert pools.pool_sizes(flight) == [3, 3, 4]
    prefix = f"f{flight.pk}"
    page = text(client.post(
        games_url(event), {f"{prefix}-games": "3", f"{prefix}-advance": "4", "nav": "stay"}
    ))
    assert "Teams advancing per pool can&#x27;t be more than 3, the smallest pool." in page
    flight.refresh_from_db()
    assert flight.advance_per_pool == 4 and flight.games_per_team_by_week == []


def test_games_straight_bracket_shows_size_and_rounds(client, admin):
    event, flight = tournament(6, fmt="bracket")
    page = text(client.get(games_url(event)))
    assert "6 teams · 3 rounds" in page
    assert f'name="f{flight.pk}-games"' not in page and "Teams advancing" not in page
    client.post(games_url(event), {"nav": "stay"})
    flight.refresh_from_db()
    assert flight.games_per_team_by_week == [0]


def test_published_tournament_pool_and_seed_changes_refused(client, admin):
    event, flight = tournament(6)
    event.status = Event.Status.PUBLISHED
    event.save()
    t2 = flight.teams.get(name="T2")
    locked = PUBLISHED_LOCKED.replace("This league", "This tournament").replace("'", "&#x27;")
    response = client.post(
        teams_url(event, flight), {"seed": f"{t2.pk}:up", "flight": flight.pk}, follow=True
    )
    assert locked in text(response)
    response = client.post(
        teams_url(event, flight), {"pools": "2", "action": "pools", "flight": flight.pk},
        follow=True,
    )
    assert locked in text(response)
    assert [t.name for t in pools.seeded_teams(flight)] == ["T1", "T2", "T3", "T4", "T5", "T6"]
    assert Pool.objects.filter(flight=flight).count() == 1
