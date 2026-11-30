"""Slice 9, Task 6: generating pool play and the whole bracket up front."""

from collections import Counter

import pytest

from league import pools
from league.models import Match
from league.scheduling import generate_event, load_schedule
from league.setup_preview import fit_view, plan_views
from tests.factories import add_flight, add_team, make_event, make_tournament

pytestmark = pytest.mark.django_db


def tournament(n, fmt="pools", n_pools=1, games=3, advance=4, third_place=False, courts=4):
    event = make_tournament(fmt=fmt, third_place=third_place, courts=courts)
    flight = add_flight(event, games=(games,) if fmt == "pools" else (0,))
    flight.advance_per_pool = advance
    flight.save()
    for i in range(1, n + 1):
        team = add_team(flight, f"T{i}")
        team.seed = i
        team.save()
    if fmt == "pools":
        pools.set_pool_count(flight, n_pools)
    return event, flight


def w1():
    return tournament(8, n_pools=2, games=3, advance=2, third_place=True)


def test_w1_generate():
    event, flight = w1()
    generate_event(event)
    pool = list(Match.objects.filter(flight=flight, stage="pool"))
    bracket = {m.bracket_key: m for m in Match.objects.filter(flight=flight, stage="bracket")}
    assert len(pool) == 12
    assert Counter(m.team_a.pool.name for m in pool) == {"A": 6, "B": 6}
    assert all(m.team_a.pool_id == m.team_b.pool_id for m in pool)
    assert set(bracket) == {"R1S0", "R1S1", "R2S0", "TP"}
    every = pool + list(bracket.values())
    assert all(m.week.number == 1 and m.round_no and m.court_no for m in every)
    last_pool = max(m.round_no for m in pool)
    semis = [bracket["R1S0"], bracket["R1S1"]]
    assert all(sf.round_no > last_pool for sf in semis)
    assert all(bracket[k].round_no > max(sf.round_no for sf in semis) for k in ("R2S0", "TP"))
    assert {(sf.source_a, sf.source_b) for sf in semis} == {
        ("pool:A:1", "pool:B:2"), ("pool:B:1", "pool:A:2"),
    }
    assert all(m.team_a_id is None and m.team_b_id is None for m in bracket.values())
    assert (bracket["R1S0"].next_match, bracket["R1S0"].next_side) == (bracket["R2S0"], "a")
    assert (bracket["R1S1"].next_match, bracket["R1S1"].next_side) == (bracket["R2S0"], "b")
    assert (bracket["R1S0"].loser_next_match, bracket["R1S0"].loser_next_side) == (bracket["TP"], "a")
    assert bracket["R2S0"].next_match is None
    final = bracket["R2S0"]
    assert (final.bracket_round, final.bracket_slot) == (2, 0)


def test_w2_generate_straight_byes():
    event, flight = tournament(6, fmt="bracket")
    seeds = {t.seed: t for t in flight.teams.all()}
    generate_event(event)
    rows = {m.bracket_key: m for m in Match.objects.filter(flight=flight)}
    assert all(m.stage == "bracket" for m in rows.values())
    first = [m for m in rows.values() if m.bracket_round == 1]
    assert {frozenset((m.team_a_id, m.team_b_id)) for m in first} == {
        frozenset((seeds[4].pk, seeds[5].pk)), frozenset((seeds[3].pk, seeds[6].pk)),
    }
    semis = [m for m in rows.values() if m.bracket_round == 2]
    assert {m.team_a_id for m in semis} == {seeds[1].pk, seeds[2].pk}
    assert all(m.team_b_id is None for m in semis)
    final = rows["R3S0"]
    assert final.round_no and final.court_no and final.team_a_id is None and final.team_b_id is None


def test_uneven_pools_no_repeat_opponents():
    event, flight = tournament(10, n_pools=3, games=3, advance=2)
    assert sorted(pools.pool_sizes(flight)) == [3, 3, 4]
    generate_event(event)
    pairs = Counter(
        frozenset((m.team_a_id, m.team_b_id))
        for m in Match.objects.filter(flight=flight, stage="pool")
    )
    assert pairs and max(pairs.values()) == 1
    assert len(pairs) == 3 + 3 + 6


def test_regenerate_replaces_bracket():
    event, flight = w1()
    generate_event(event)
    first = Match.objects.filter(flight=flight).count()
    generate_event(event)
    rows = list(Match.objects.filter(flight=flight))
    ids = {m.pk for m in rows}
    assert len(rows) == first
    assert all(m.next_match_id in ids for m in rows if m.next_match_id)
    assert all(m.loser_next_match_id in ids for m in rows if m.loser_next_match_id)


def test_fit_view_includes_bracket():
    event, _ = w1()
    views, error = plan_views(event)
    assert error is None
    fit = fit_view(event, views)
    assert fit.message.startswith("16 games")


def test_fit_view_straight_bracket_only():
    event, _ = tournament(6, fmt="bracket")
    views, error = plan_views(event)
    assert error is None
    assert fit_view(event, views).message.startswith("5 games")


def test_generate_refuses_pool_with_one_team():
    event, flight = tournament(3, n_pools=2)
    import scheduler

    with pytest.raises(scheduler.ScheduleError, match="needs at least 2 teams in every pool"):
        generate_event(event)


def test_generate_refuses_straight_bracket_of_one():
    event, flight = tournament(1, fmt="bracket")
    import scheduler

    with pytest.raises(scheduler.ScheduleError, match="Add at least 2 teams to"):
        generate_event(event)


def test_load_schedule_gives_empty_sides_placeholders():
    event, _ = w1()
    generate_event(event)
    schedule, flights = load_schedule(event)
    assert len(schedule.matches) == 16
    tbd = [m for m in schedule.matches if m.team_a.id.startswith("tbd:")]
    assert len(tbd) == 4 and all(m.team_a.players == () for m in tbd)
    assert [f.id for f in flights] == [str(event.divisions.get().flights.get().pk)]


def test_league_generate_unchanged():
    event = make_event(weeks=2)
    flight = add_flight(event, games=(2, 2))
    for name in "ABCD":
        add_team(flight, name)
    generate_event(event)
    rows = Match.objects.filter(flight=flight)
    assert rows.exists() and all(m.stage == "pool" for m in rows)
