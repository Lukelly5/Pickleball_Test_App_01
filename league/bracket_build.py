"""Bracket shape per tournament flight, and writing a placed bracket as Match rows.

No locks here: callers (generate_event) hold the Event row lock."""

import scheduler

from league import pools
from league.models import Event, Flight, Match, Week


def _flights(event: Event) -> list[Flight]:
    return list(
        Flight.objects.filter(division__event=event)
        .select_related("division")
        .order_by("division__pk", "pk")
    )


def flight_entrants(event: Event, flight: Flight, advance: int | None = None) -> list[str]:
    """Bracket sources in seed order: pool places, or the flight's seeds."""
    if event.straight_bracket:
        n = len(pools.seeded_teams(flight))
        return [f"seed:{i}" for i in range(1, n + 1)]
    names = [p.name for p in flight.pools.all()] or ["A"]
    return scheduler.pool_entrants(names, advance or pools.advancing(flight))


def event_brackets(
    event: Event, advance: dict[int, int] | None = None
) -> list[scheduler.Bracket]:
    """One bracket per tournament flight; `advance` overrides teams advancing per flight pk."""
    if not event.is_tournament:
        return []
    advance = advance or {}
    return [
        scheduler.build_bracket(
            str(flight.pk),
            flight_entrants(event, flight, advance.get(flight.pk)),
            event.third_place,
        )
        for flight in _flights(event)
    ]


def write_bracket(
    bracket: scheduler.Bracket,
    placements: dict[tuple[str, str], tuple[int, int]],
    flight: Flight,
    week: Week,
) -> dict[str, Match]:
    """Create one bracket match per node, then link each to the matches it feeds."""
    rows = {}
    for node in bracket.nodes:
        round_no, court_no = placements[(bracket.flight_id, node.key)]
        rows[node.key] = Match.objects.create(
            flight=flight,
            week=week,
            round_no=round_no,
            court_no=court_no,
            stage=Match.Stage.BRACKET,
            bracket_round=node.round,
            bracket_slot=node.slot,
            source_a=node.source_a,
            source_b=node.source_b,
        )
    for node in bracket.nodes:
        row = rows[node.key]
        if node.next:
            row.next_match, row.next_side = rows[node.next[0]], node.next[1]
        if node.loser_next:
            row.loser_next_match, row.loser_next_side = rows[node.loser_next[0]], node.loser_next[1]
        if node.next or node.loser_next:
            row.save(
                update_fields=["next_match", "next_side", "loser_next_match", "loser_next_side"]
            )
    return rows


def fill_seeds(flight: Flight, rows: dict[str, Match]) -> None:
    """Put each seeded team on its side. A stand-in for Task 9's fill_flight."""
    seeded = pools.seeded_teams(flight)
    for row in rows.values():
        changed = []
        for side in ("a", "b"):
            source = getattr(row, f"source_{side}")
            if source.startswith("seed:"):
                n = int(source.split(":")[1])
                if n <= len(seeded):
                    setattr(row, f"team_{side}", seeded[n - 1])
                    changed.append(f"team_{side}")
        if changed:
            row.save(update_fields=changed)
