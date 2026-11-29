import pytest

from scheduler import Match, Schedule, ScheduleError, Team
from scheduler.bracket import (
    build_bracket,
    place_brackets,
    pool_entrants,
    round_code,
    round_name,
    seed_positions,
)


def _seeds(n):
    return [f"seed:{i}" for i in range(1, n + 1)]


def _nodes(bracket):
    return {n.key: n for n in bracket.nodes}


def _pool_schedule(flight_id: str, last_round: int, courts: int) -> Schedule:
    """Fill rounds 1..last_round on every court with dummy pool games."""
    matches = []
    for r in range(1, last_round + 1):
        for c in range(1, courts + 1):
            a = Team(f"{flight_id}-{r}-{c}a", "A", ())
            b = Team(f"{flight_id}-{r}-{c}b", "B", ())
            matches.append(Match(f"{flight_id}:A", 1, r, c, a, b))
    return Schedule(tuple(matches), courts)


def test_seed_positions_8():
    assert seed_positions(8) == [1, 8, 4, 5, 2, 7, 3, 6]


def test_seed_positions_4():
    assert seed_positions(4) == [1, 4, 2, 3]


def test_eight_team_bracket():
    b = build_bracket("1", _seeds(8), False)
    nodes = _nodes(b)
    assert len(b.nodes) == 7 and b.rounds == 3
    assert (nodes["R1S0"].source_a, nodes["R1S0"].source_b) == ("seed:1", "seed:8")
    assert (nodes["R1S1"].source_a, nodes["R1S1"].source_b) == ("seed:4", "seed:5")
    assert (nodes["R2S0"].source_a, nodes["R2S0"].source_b) == ("winner:R1S0", "winner:R1S1")
    assert nodes["R1S0"].next == ("R2S0", "a")
    assert nodes["R1S1"].next == ("R2S0", "b")
    assert nodes["R3S0"].next is None


def test_six_teams_byes():
    nodes = _nodes(build_bracket("1", _seeds(6), False))
    first = sorted((n.source_a, n.source_b) for n in nodes.values() if n.round == 1)
    assert first == [("seed:3", "seed:6"), ("seed:4", "seed:5")]
    assert set(k for k, n in nodes.items() if n.round == 1) == {"R1S1", "R1S3"}
    assert (nodes["R2S0"].source_a, nodes["R2S0"].source_b) == ("seed:1", "winner:R1S1")
    assert (nodes["R2S1"].source_a, nodes["R2S1"].source_b) == ("seed:2", "winner:R1S3")
    assert len(nodes) == 5


def test_two_teams_is_just_a_final():
    b = build_bracket("1", _seeds(2), True)
    assert [n.key for n in b.nodes] == ["R1S0"] and b.rounds == 1


def test_third_place_node():
    nodes = _nodes(build_bracket("1", _seeds(4), True))
    tp = nodes["TP"]
    assert {tp.source_a, tp.source_b} == {"loser:R1S0", "loser:R1S1"}
    assert tp.round == nodes["R2S0"].round
    assert nodes["R1S0"].loser_next == ("TP", "a")
    assert nodes["R1S1"].loser_next == ("TP", "b")
    assert nodes["R2S0"].loser_next is None


def test_pool_entrants_snake():
    assert pool_entrants(["A", "B"], 2) == ["pool:A:1", "pool:B:1", "pool:B:2", "pool:A:2"]
    assert pool_entrants(["A", "B", "C"], 1) == ["pool:A:1", "pool:B:1", "pool:C:1"]


def _pool(source):
    return source.split(":")[1] if source.startswith("pool:") else None


@pytest.mark.parametrize("pools,advance", [(["A", "B"], 2), (["A", "B", "C"], 2), (["A", "B"], 4), (["A", "B", "C", "D"], 2)])
def test_same_pool_avoided(pools, advance):
    b = build_bracket("1", pool_entrants(pools, advance), False)
    for n in b.nodes:
        if n.round == 1:
            assert _pool(n.source_a) != _pool(n.source_b), n


def test_two_pools_top_two_cross():
    nodes = _nodes(build_bracket("1", pool_entrants(["A", "B"], 2), False))
    pairs = {frozenset((n.source_a, n.source_b)) for n in nodes.values() if n.round == 1}
    assert pairs == {frozenset(("pool:A:1", "pool:B:2")), frozenset(("pool:B:1", "pool:A:2"))}


def test_every_entrant_appears_once():
    entrants = pool_entrants(["A", "B", "C"], 4)  # 12 -> 16 bracket, 4 byes
    b = build_bracket("1", entrants, False)
    sources = [s for n in b.nodes for s in (n.source_a, n.source_b) if not s.startswith(("winner:", "loser:"))]
    assert sorted(sources) == sorted(entrants)


def test_round_names():
    assert round_name(3, 3) == "Final"
    assert round_name(2, 3) == "Semifinal"
    assert round_name(1, 3) == "Quarterfinal"
    assert round_name(1, 4) == "Round of 16"
    assert round_name(1, 5) == "Round of 32"
    assert [round_code(r, 4) for r in (4, 3, 2, 1)] == ["F", "SF", "QF", "R16"]


def _assert_no_slot_clash(schedule, placed):
    taken = {(m.round_no, m.court_no) for m in schedule.matches}
    for slot in placed.values():
        assert slot not in taken
        taken.add(slot)


def test_placement_after_pools_and_feeders():
    schedule = _pool_schedule("1", 6, 4)
    b = build_bracket("1", _seeds(8), True)
    placed = place_brackets(schedule, [b], 4)
    assert len(placed) == 8
    nodes = _nodes(b)
    for key, node in nodes.items():
        r = placed[("1", key)][0]
        assert r >= 7
        for src in (node.source_a, node.source_b):
            if src.startswith(("winner:", "loser:")):
                assert r > placed[("1", src.split(":")[1])][0]
    _assert_no_slot_clash(schedule, placed)


def test_placement_per_flight():
    one = _pool_schedule("1", 3, 2)
    two = _pool_schedule("2", 8, 2)
    # Flight 2's pool games use courts 3-4 so the two flights share 4 courts.
    shifted = tuple(
        Match(m.flight_id, 1, m.round_no, m.court_no + 2, m.team_a, m.team_b) for m in two.matches
    )
    schedule = Schedule(one.matches + shifted, 4)
    placed = place_brackets(schedule, [build_bracket("1", _seeds(4), False)], 4)
    assert placed[("1", "R1S0")][0] == 4
    assert placed[("1", "R1S1")][0] == 4
    _assert_no_slot_clash(schedule, placed)


def test_third_place_shares_final_round_when_court_free():
    schedule = Schedule((), 2)
    b = build_bracket("1", _seeds(4), True)
    placed = place_brackets(schedule, [b], 2)
    assert placed[("1", "TP")][0] == placed[("1", "R2S0")][0] == 2


def test_third_place_waits_when_one_court():
    placed = place_brackets(Schedule((), 1), [build_bracket("1", _seeds(4), True)], 1)
    assert placed[("1", "TP")][0] == 4 and placed[("1", "R2S0")][0] == 3


def test_straight_bracket_starts_round_one():
    placed = place_brackets(Schedule((), 2), [build_bracket("1", _seeds(6), False)], 2)
    assert placed[("1", "R1S1")] == (1, 1) and placed[("1", "R1S3")] == (1, 2)


def test_needs_two_entrants():
    with pytest.raises(ScheduleError):
        build_bracket("1", ["seed:1"], False)
