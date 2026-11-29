"""Single-elimination brackets: shape (seeds, byes, pool spacing) and placement.

A bracket is a set of nodes. Each node is one match; its two sides are filled
from a *source*:

- ``seed:<n>``: the flight's n-th seed (straight bracket);
- ``pool:<letter>:<place>``: the team finishing <place> in that pool;
- ``winner:<key>`` / ``loser:<key>``: the result of another node.

Node keys are ``R<round>S<slot>`` (round 1 is the widest, slots count from 0
top to bottom) and ``TP`` for the third-place match. Byes are not nodes: a
seed with a bye sits directly in its round-2 node.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from scheduler.types import Schedule, ScheduleError


@dataclass(frozen=True)
class Node:
    key: str
    round: int
    slot: int
    source_a: str
    source_b: str
    next: tuple[str, str] | None = None
    loser_next: tuple[str, str] | None = None


@dataclass(frozen=True)
class Bracket:
    flight_id: str
    nodes: tuple[Node, ...]
    rounds: int


THIRD_PLACE = "TP"


def key(round_no: int, slot: int) -> str:
    return f"R{round_no}S{slot}"


def seed_positions(size: int) -> list[int]:
    """Standard bracket order: 8 -> [1, 8, 4, 5, 2, 7, 3, 6]."""
    order = [1, 2]
    while len(order) < size:
        n = len(order) * 2
        order = [x for s in order for x in (s, n + 1 - s)]
    return order[:size]


def pool_entrants(pool_names: Sequence[str], advance: int) -> list[str]:
    """Sources in seed order: place 1 in pool order, place 2 reversed, and so on."""
    result = []
    for place in range(1, advance + 1):
        names = pool_names if place % 2 else list(reversed(pool_names))
        result.extend(f"pool:{p}:{place}" for p in names)
    return result


def _pool_of(source: str | None) -> str | None:
    if source and source.startswith("pool:"):
        return source.split(":")[1]
    return None


def _clash(a: str | None, b: str | None) -> bool:
    pa, pb = _pool_of(a), _pool_of(b)
    return pa is not None and pa == pb


def _spread_pools(line: list[str | None]) -> None:
    """Swap lower seeds between first-round pairs so pool-mates don't meet first.

    `line` holds the entrants in bracket position order; pair k is positions
    2k and 2k+1, and the second of each pair is the lower seed. Partners are
    tried in the same half first, then anywhere.
    """
    pairs = len(line) // 2
    half = max(1, pairs // 2)
    for k in range(pairs):
        if not _clash(line[2 * k], line[2 * k + 1]):
            continue
        same_half = [j for j in range(pairs) if j // half == k // half]
        others = [j for j in range(pairs) if j not in same_half]
        for j in [*same_half, *others]:
            if j == k or line[2 * j + 1] is None or line[2 * k + 1] is None:
                continue
            if not _clash(line[2 * k], line[2 * j + 1]) and not _clash(
                line[2 * j], line[2 * k + 1]
            ):
                line[2 * k + 1], line[2 * j + 1] = line[2 * j + 1], line[2 * k + 1]
                break


def build_bracket(flight_id: str, entrants: Sequence[str], third_place: bool) -> Bracket:
    if len(entrants) < 2:
        raise ScheduleError("A bracket needs at least 2 teams.")
    size = 2
    while size < len(entrants):
        size *= 2
    rounds = size.bit_length() - 1
    line: list[str | None] = [
        entrants[s - 1] if s <= len(entrants) else None for s in seed_positions(size)
    ]
    _spread_pools(line)

    # side sources per (round, slot); None marks a slot with no node (a bye pair)
    sides: dict[tuple[int, int], tuple[str, str]] = {}
    carried: dict[tuple[int, int], str] = {}  # (round, slot) -> source that skips this node
    for k in range(size // 2):
        a, b = line[2 * k], line[2 * k + 1]
        if a is not None and b is not None:
            sides[(1, k)] = (a, b)
        else:
            carried[(1, k)] = a if a is not None else b  # type: ignore[assignment]
    for r in range(2, rounds + 1):
        for s in range(size >> r):
            pair = []
            for feeder in (2 * s, 2 * s + 1):
                if (r - 1, feeder) in sides:
                    pair.append(f"winner:{key(r - 1, feeder)}")
                else:
                    pair.append(carried[(r - 1, feeder)])
            sides[(r, s)] = (pair[0], pair[1])

    nxt: dict[str, tuple[str, str]] = {}
    for (r, s) in sides:
        if r < rounds:
            nxt[key(r, s)] = (key(r + 1, s // 2), "a" if s % 2 == 0 else "b")
    loser_nxt: dict[str, tuple[str, str]] = {}
    tp = None
    semis = [(rounds - 1, 0), (rounds - 1, 1)]
    if third_place and rounds >= 2 and all(sf in sides for sf in semis):
        tp = Node(THIRD_PLACE, rounds, 0, f"loser:{key(*semis[0])}", f"loser:{key(*semis[1])}")
        loser_nxt[key(*semis[0])] = (THIRD_PLACE, "a")
        loser_nxt[key(*semis[1])] = (THIRD_PLACE, "b")

    nodes = [
        Node(key(r, s), r, s, a, b, nxt.get(key(r, s)), loser_nxt.get(key(r, s)))
        for (r, s), (a, b) in sorted(sides.items())
    ]
    if tp is not None:
        nodes.append(tp)
    return Bracket(flight_id, tuple(nodes), rounds)


def round_name(round_no: int, rounds: int) -> str:
    left = rounds - round_no
    if left == 0:
        return "Final"
    if left == 1:
        return "Semifinal"
    if left == 2:
        return "Quarterfinal"
    return f"Round of {2 ** (left + 1)}"


def round_code(round_no: int, rounds: int) -> str:
    left = rounds - round_no
    return {0: "F", 1: "SF", 2: "QF"}.get(left, f"R{2 ** (left + 1)}")


def _feeder_keys(node: Node) -> list[str]:
    return [
        src.split(":", 1)[1]
        for src in (node.source_a, node.source_b)
        if src.startswith(("winner:", "loser:"))
    ]


def place_brackets(
    pool_schedule: Schedule, brackets: Sequence[Bracket], courts: int
) -> dict[tuple[str, str], tuple[int, int]]:
    """(flight id, node key) -> (round_no, court_no) on the one tournament day.

    A flight's bracket starts after that flight's own last pool round; every
    node comes after the nodes that feed it; each takes the earliest round
    with a free court. The third-place match tries the final's round first.
    """
    used: dict[int, set[int]] = {}
    after: dict[str, int] = {}
    for m in pool_schedule.matches:
        used.setdefault(m.round_no, set()).add(m.court_no)
        flight = m.flight_id.split(":")[0]
        after[flight] = max(after.get(flight, 0), m.round_no)

    order = {b.flight_id: i for i, b in enumerate(brackets)}
    queue = sorted(
        ((b, n) for b in brackets for n in b.nodes),
        key=lambda bn: (bn[1].round, order[bn[0].flight_id], bn[1].key == THIRD_PLACE, bn[1].slot),
    )
    placed: dict[tuple[str, str], tuple[int, int]] = {}
    for bracket, node in queue:
        fid = bracket.flight_id
        earliest = 1 + max(
            [after.get(fid, 0)] + [placed[(fid, k)][0] for k in _feeder_keys(node)]
        )
        if node.key == THIRD_PLACE:
            earliest = max(earliest, placed[(fid, key(bracket.rounds, 0))][0])
        r = earliest
        while len(used.get(r, ())) >= courts:
            r += 1
        court = min(c for c in range(1, courts + 1) if c not in used.get(r, ()))
        used.setdefault(r, set()).add(court)
        placed[(fid, node.key)] = (r, court)
    return placed
