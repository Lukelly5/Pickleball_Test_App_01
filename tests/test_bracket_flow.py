"""Slice 9, Task 13: the spec's walk-throughs (W1–W4), end to end through the views."""

import re

import pytest

from league.models import Event, GameScore, Match
from tests.factories import add_flight, add_team, admin_of, make_event
from tests.test_bracket_generate import tournament, w1
from tests.test_setup_games import grid

pytestmark = pytest.mark.django_db


def text(response) -> str:
    return re.sub(r"\s+", " ", response.content.decode()).replace("&#x27;", "'")


def generate_and_publish(client, event, flight, games=None):
    client.force_login(admin_of(event.organization))
    data = {f"f{flight.pk}-games": str(games)} if games else {}
    response = client.post(f"/events/{event.pk}/setup/games/generate/", data)
    assert response.status_code == 302, text(response)[-2000:]
    response = client.post(f"/events/{event.pk}/preview/publish/", {"confirm": "1"})
    assert response.status_code == 302
    event.refresh_from_db()
    assert event.status == Event.Status.PUBLISHED


def score(client, event, match, winner):
    """Enter 11-5 for `winner` through the score page."""
    match.refresh_from_db()
    a_wins = match.team_a_id == winner.pk
    data = {"g1a": "11", "g1b": "5"} if a_wins else {"g1a": "5", "g1b": "11"}
    response = client.post(f"/events/{event.pk}/matches/{match.pk}/score/", data)
    assert response.status_code == 302, text(response)[-1500:]
    match.refresh_from_db()
    assert match.status == Match.Status.FINAL and match.winner_id == winner.pk


def edit_score_refused(client, event, match, data):
    response = client.post(f"/events/{event.pk}/matches/{match.pk}/score/", data)
    return text(response)


def lower_seed(match):
    return min((match.team_a, match.team_b), key=lambda t: t.seed)


def nodes(flight):
    return {m.bracket_key: m for m in Match.objects.filter(flight=flight, stage="bracket")}


def pool_games(flight):
    return list(Match.objects.filter(flight=flight, stage="pool").order_by("round_no", "court_no"))


def sides(match):
    match.refresh_from_db()
    return (match.team_a and match.team_a.name, match.team_b and match.team_b.name)


def play_w1_pools(client):
    event, flight = w1()
    generate_and_publish(client, event, flight, games=3)
    games = pool_games(flight)
    bracket = nodes(flight)
    assert len(games) == 12 and set(bracket) == {"R1S0", "R1S1", "R2S0", "TP"}
    assert min(m.round_no for m in (bracket["R1S0"], bracket["R1S1"])) > max(m.round_no for m in games)
    for m in games:
        score(client, event, m, lower_seed(m))
    return event, flight, games, bracket


def test_w1_pool_play_to_champion(client):
    event, flight, games, n = play_w1_pools(client)
    assert sides(n["R1S0"]) == ("T1", "T3") and sides(n["R1S1"]) == ("T2", "T4")
    score(client, event, n["R1S0"], n["R1S0"].team_a)
    score(client, event, n["R1S1"], n["R1S1"].team_a)
    assert sides(n["R2S0"]) == ("T1", "T2") and sides(n["TP"]) == ("T3", "T4")
    score(client, event, n["TP"], n["TP"].team_b)
    score(client, event, n["R2S0"], n["R2S0"].team_b)
    page = text(client.get(f"/events/{event.pk}/bracket/"))
    assert "Champion: T2" in page
    standings = text(client.get(f"/events/{event.pk}/standings/"))
    assert f"{flight.name} · Pool A" in standings


def test_w2_straight_bracket_with_byes(client):
    event, flight = tournament(6, fmt="bracket")
    generate_and_publish(client, event, flight)
    n = nodes(flight)
    first = sorted((m for m in n.values() if m.bracket_round == 1), key=lambda m: m.bracket_slot)
    assert [sorted(sides(m)) for m in first] == [["T4", "T5"], ["T3", "T6"]]
    semis = [m for m in n.values() if m.bracket_round == 2]
    assert sorted(sides(m)[0] for m in semis) == ["T1", "T2"]
    final = n["R3S0"]
    assert final.round_no and final.court_no and sides(final) == (None, None)
    page = text(client.get(f"/events/{event.pk}/bracket/"))
    assert "Winner QF2" in page or "Winner QF4" in page
    for m in first:
        score(client, event, m, lower_seed(m))
    assert sorted(sides(m) for m in semis) == [("T1", "T4"), ("T2", "T3")]


def test_w3_corrections(client):
    event, flight, games, n = play_w1_pools(client)
    # Edit pool scores so T4 tops pool A: T1 loses to T4, T5 and T8.
    for m in games:
        m.refresh_from_db()
        names = {m.team_a.name, m.team_b.name}
        if "T1" in names and names & {"T4", "T5", "T8"}:
            other = m.team_b if m.team_a.name == "T1" else m.team_a
            score(client, event, m, other)
    assert sides(n["R1S0"])[0] == "T4"
    score(client, event, n["R1S0"], n["R1S0"].team_a)
    assert sides(n["R2S0"])[0] == "T4"
    pool = games[0]
    pool.refresh_from_db()
    before = list(GameScore.objects.filter(match=pool).values_list("points_a", "points_b"))
    page = edit_score_refused(client, event, pool, {"g1a": "2", "g1b": "11"})
    assert "The bracket has started, so pool scores are locked." in page
    assert list(GameScore.objects.filter(match=pool).values_list("points_a", "points_b")) == before
    response = client.post(f"/events/{event.pk}/matches/{n['R1S0'].pk}/score/clear/", {"confirm": "1"})
    assert response.status_code == 302
    assert sides(n["R2S0"]) == (None, None)


def test_w4_league_untouched(client):
    league = make_event("Tuesday", weeks=2)
    flight = add_flight(league, games=(3, 3))
    for name in ("A", "B", "C", "D"):
        add_team(flight, name)
    client.force_login(admin_of(league.organization))
    response = client.post(f"/events/{league.pk}/setup/games/generate/", grid(flight, plan="custom"))
    assert response.status_code == 302
    client.post(f"/events/{league.pk}/preview/publish/", {"confirm": "1"})
    assert not Match.objects.filter(flight=flight, stage="bracket").exists()
    first = Match.objects.filter(flight=flight).order_by("week__number", "round_no", "court_no").first()
    league.refresh_from_db()
    response = client.post(f"/events/{league.pk}/matches/{first.pk}/score/", {"g1a": "11", "g1b": "5"})
    assert response.status_code == 302
    page = text(client.get(f"/events/{league.pk}/standings/"))
    assert "Pool" not in page and first.team_a.name in page
    assert ">Bracket<" not in text(client.get(f"/events/{league.pk}/schedule/"))
