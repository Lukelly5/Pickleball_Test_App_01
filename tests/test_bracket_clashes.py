"""Slice 9, Task 12: players on teams in two flights, double-booked in one round."""

import re

import pytest

from accounts.models import User
from league import pools
from league.bracket_clashes import actual_clashes, possible_clashes
from league.models import Event, Match
from league.scheduling import generate_event
from tests.factories import add_flight, add_player, add_team, admin_of, make_tournament

pytestmark = pytest.mark.django_db


def text(response) -> str:
    return re.sub(r"\s+", " ", response.content.decode()).replace("&#x27;", "'")


def two_flights(shared: bool):
    """Two 4-team flights, one pool each, top 2 advance (a final only)."""
    event = make_tournament(courts=4)
    org = event.organization
    pat = add_player(org, "Pat Lee")
    flights = []
    for fmt in ("mens", "mixed"):
        flight = add_flight(event, format=fmt, games=(3,))
        flight.advance_per_pool = 2
        flight.save()
        for i in range(1, 5):
            players = None
            if shared and i == 1:
                players = (pat, add_player(org, f"{fmt} partner"))
            team = add_team(flight, f"{fmt[0].upper()}{i}", players=players)
            team.seed = i
            team.save()
        pools.set_pool_count(flight, 1)
        flights.append(flight)
    generate_event(event)
    return event, flights


def finals(flights):
    """Both flights' finals, the earlier moved into the later one's round (a free court),
    so both come after all pool play."""
    a, b = [Match.objects.get(flight=f, stage="bracket") for f in flights]
    early, late = sorted((a, b), key=lambda m: m.round_no)
    if early.round_no != late.round_no:
        used = set(Match.objects.filter(week=late.week, round_no=late.round_no).values_list("court_no", flat=True))
        early.round_no, early.court_no = late.round_no, min(set(range(1, 9)) - used)
        early.save()
    return a, b


def test_possible_clash_listed_for_shared_player():
    event, flights = two_flights(shared=True)
    a, b = finals(flights)
    lines = possible_clashes(event)
    assert (
        f"Pat Lee could be in two games in Round {a.round_no} "
        f"({flights[0].name} and {flights[1].name})."
    ) in lines
    assert len([line for line in lines if line.startswith("Pat Lee")]) == 1


def test_no_possible_clash_without_shared_players():
    event, flights = two_flights(shared=False)
    assert possible_clashes(event) == []
    assert actual_clashes(event) == []


def test_actual_clash_after_fill():
    event, flights = two_flights(shared=True)
    a, b = finals(flights)
    pat_teams = [f.teams.get(seed=1) for f in flights]
    for match, team, other in ((a, pat_teams[0], flights[0].teams.get(seed=2)), (b, pat_teams[1], flights[1].teams.get(seed=2))):
        match.team_a, match.team_b = team, other
        match.save()
    assert actual_clashes(event) == [f"Pat Lee is in two games in Round {a.round_no}. Move one."]
    assert not any(line.startswith("Pat Lee") for line in possible_clashes(event))


def _clashing_published():
    event, flights = two_flights(shared=True)
    a, b = finals(flights)
    for match, f in ((a, flights[0]), (b, flights[1])):
        match.team_a, match.team_b = f.teams.get(seed=1), f.teams.get(seed=2)
        match.save()
    Event.objects.filter(pk=event.pk).update(status=Event.Status.PUBLISHED)
    return event, flights, a.round_no


def test_clash_shown_to_admin_not_player(client):
    event, flights, rnd = _clashing_published()
    line = f"Pat Lee is in two games in Round {rnd}. Move one."
    client.force_login(admin_of(event.organization))
    assert line in text(client.get(f"/events/{event.pk}/schedule/"))
    assert line in text(client.get(f"/events/{event.pk}/bracket/"))
    player = User.objects.create_user("p@x.com", "pw", organization=event.organization)
    client.force_login(player)
    assert line not in text(client.get(f"/events/{event.pk}/schedule/"))
    assert line not in text(client.get(f"/events/{event.pk}/bracket/"))


def test_possible_clash_shown_on_preview(client):
    event, flights = two_flights(shared=True)
    client.force_login(admin_of(event.organization))
    page = text(client.get(f"/events/{event.pk}/preview/"))
    assert "Pat Lee could be in two games in Round" in page
