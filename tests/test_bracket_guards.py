"""Slice 9, Task 8: pool standings, unfilled-match scoring and bracket edit guards."""

import re
from datetime import date

import pytest

from league.models import Event, GameScore, Match
from league.schedule_edits import EditRefused, move_game, swap_teams
from league.score_edits import UNFILLED
from league.scheduling import generate_event
from league.standings import standings
from tests.factories import admin_of, score
from tests.test_bracket_generate import tournament, w1

pytestmark = pytest.mark.django_db
TODAY = date(2030, 1, 1)


def text(response) -> str:
    return re.sub(r"\s+", " ", response.content.decode())


def nodes(flight) -> dict[str, Match]:
    return {m.bracket_key: m for m in Match.objects.filter(flight=flight, stage="bracket")}


def win(match, a=11, b=5):
    """Record a final result for side a."""
    score(match, a, b)
    match.status, match.winner_id = Match.Status.FINAL, match.team_a_id
    match.save()


def generated_w1():
    event, flight = w1()
    generate_event(event)
    Event.objects.filter(pk=event.pk).update(status=Event.Status.PUBLISHED)
    event.refresh_from_db()
    return event, flight


def test_pool_tables_one_per_pool():
    event, flight = generated_w1()
    tables = standings(event, "", None, frozenset(), TODAY)
    assert [(t.flight_name, t.pool) for t in tables] == [(flight.name, "A"), (flight.name, "B")]
    for t in tables:
        assert len(t.rows) == 4
        assert {r.team_id for r in t.rows} == set(flight.teams.filter(pool__name=t.pool).values_list("pk", flat=True))


def test_pool_table_heading_rendered(client):
    event, flight = generated_w1()
    win(Match.objects.filter(flight=flight, stage="pool").first())
    client.force_login(admin_of(event.organization))
    page = text(client.get(f"/events/{event.pk}/standings/")).replace("&#x27;", "'")
    assert f"{flight.name} · Pool A" in page and f"{flight.name} · Pool B" in page


def test_bracket_results_not_in_standings():
    event, flight = generated_w1()
    semi = nodes(flight)["R1S0"]
    a, b = flight.teams.filter(pool__name="A")[:2]
    semi.team_a, semi.team_b = a, b
    semi.save()
    win(semi)
    tables = standings(event, "", None, frozenset(), TODAY)
    assert all(r.gp == 0 for t in tables for r in t.rows)


def test_straight_bracket_has_no_table(client):
    event, flight = tournament(6, fmt="bracket")
    generate_event(event)
    Event.objects.filter(pk=event.pk).update(status=Event.Status.PUBLISHED)
    assert standings(event, "", None, frozenset(), TODAY) == []
    client.force_login(admin_of(event.organization))
    page = text(client.get(f"/events/{event.pk}/standings/"))
    assert f"/events/{event.pk}/bracket/" in page


def test_score_unfilled_match_refused(client):
    event, flight = generated_w1()
    final = nodes(flight)["R2S0"]
    client.force_login(admin_of(event.organization))
    response = client.post(f"/events/{event.pk}/matches/{final.pk}/score/", {"g1a": "11", "g1b": "5"}, follow=True)
    assert UNFILLED.replace("'", "&#x27;") in response.content.decode() or UNFILLED in response.content.decode()
    assert not GameScore.objects.filter(match=final).exists()
    final.refresh_from_db()
    assert final.status == Match.Status.SCHEDULED


def test_score_button_hidden_for_unfilled(client):
    event, flight = generated_w1()
    final = nodes(flight)["R2S0"]
    pool = Match.objects.filter(flight=flight, stage="pool").first()
    client.force_login(admin_of(event.organization))
    page = text(client.get(f"/events/{event.pk}/schedule/"))
    assert f"/matches/{final.pk}/score/" not in page
    assert f"/matches/{pool.pk}/score/" in page


def five_team_bracket():
    """Straight bracket on 2 courts: R1 C1 4v5, R1 C2 2v3, R2 C1 1 v winner, R3 C1 final."""
    event, flight = tournament(5, fmt="bracket", courts=2)
    generate_event(event)
    return event, flight, nodes(flight)


def test_move_final_before_semifinal_refused():
    event, flight, n = five_team_bracket()
    assert (n["R3S0"].round_no, n["R2S0"].round_no) == (3, 2)
    with pytest.raises(EditRefused, match="Can't move: Final must come after the games that feed it."):
        move_game(event, n["R3S0"].pk, 2, 2)


def test_move_semifinal_before_its_feeder_refused():
    event, flight, n = five_team_bracket()
    move_game(event, n["R2S1"].pk, 2, 2)  # frees R1 C2
    with pytest.raises(EditRefused, match="Can't move: Semifinal must come after the games that feed it."):
        move_game(event, n["R2S0"].pk, 1, 2)


def test_move_semifinal_after_final_refused():
    event, flight, n = five_team_bracket()
    with pytest.raises(EditRefused, match="Can't move: Semifinal must come before the Final."):
        move_game(event, n["R2S1"].pk, 3, 2)


def test_move_semifinal_later_within_window_allowed():
    event, flight, n = five_team_bracket()
    assert (n["R2S1"].round_no, n["R2S1"].court_no) == (1, 2)
    move_game(event, n["R2S1"].pk, 2, 2)
    n["R2S1"].refresh_from_db()
    assert (n["R2S1"].round_no, n["R2S1"].court_no) == (2, 2)


def test_move_semifinal_before_pool_play_refused():
    event, flight = w1()
    event.courts = 5
    event.save()
    generate_event(event)
    semi = nodes(flight)["R1S0"]
    with pytest.raises(EditRefused, match="Can't move: Semifinal must come after the games that feed it."):
        move_game(event, semi.pk, 1, 5)


def test_swap_round_one_bracket_teams_allowed():
    event, flight = tournament(8, fmt="bracket", courts=2)
    generate_event(event)
    n = nodes(flight)
    eight, seven = n["R1S0"].team_b_id, n["R1S2"].team_b_id
    swap_teams(event, (n["R1S0"].pk, "b"), (n["R1S2"].pk, "b"))
    n = nodes(flight)
    assert (n["R1S0"].team_b_id, n["R1S2"].team_b_id) == (seven, eight)


def test_swap_round_one_refused_once_bracket_started():
    event, flight = tournament(8, fmt="bracket", courts=2)
    generate_event(event)
    n = nodes(flight)
    win(n["R1S1"])
    with pytest.raises(EditRefused, match="The bracket has started"):
        swap_teams(event, (n["R1S0"].pk, "b"), (n["R1S2"].pk, "b"))


def test_swap_bracket_with_pool_refused():
    event, flight = w1()
    generate_event(event)
    semi = nodes(flight)["R1S0"]
    pool = Match.objects.filter(flight=flight, stage="pool").last()
    semi.team_a, semi.team_b = pool.team_a, pool.team_b
    semi.save()
    with pytest.raises(EditRefused, match="Can't swap a bracket team with a pool game."):
        swap_teams(event, (semi.pk, "a"), (pool.pk, "a"))


def test_swap_with_undecided_side_refused():
    event, flight, n = five_team_bracket()
    with pytest.raises(EditRefused, match="aren't decided yet"):
        swap_teams(event, (n["R2S0"].pk, "b"), (n["R2S1"].pk, "a"))


def test_move_pool_game_after_semifinal_refused():
    event, flight = w1()
    event.courts = 5
    event.save()
    generate_event(event)
    semi = nodes(flight)["R1S0"]
    pool = Match.objects.filter(flight=flight, stage="pool").first()
    with pytest.raises(EditRefused, match="Can't move: pool games must come before the Semifinal."):
        move_game(event, pool.pk, semi.round_no, 5)


def test_preview_unfilled_bracket_tile_can_be_picked_but_not_its_sides(client):
    event, flight = w1()
    generate_event(event)
    final = nodes(flight)["R2S0"]
    client.force_login(admin_of(event.organization))
    page = text(client.get(f"/events/{event.pk}/preview/"))
    assert f"pick=g{final.pk}\"" in page or f"pick=g{final.pk}&" in page
    assert f"pick=t{final.pk}a" not in page
