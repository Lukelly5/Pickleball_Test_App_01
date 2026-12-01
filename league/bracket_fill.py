"""Putting teams into bracket matches: the first fill, advancing winners, and undoing
both when a score changes.

Every function expects the caller to hold the Event row lock (score_edits does).

A *walkover* is a bracket match one side of which can never be filled (a pool ran short
of teams, or the other feeder had nobody). It is final with the present team as winner,
no games and no forfeiting team.
"""

from datetime import date

from django.db import transaction
from django.utils import timezone

from league import pools
from league.models import Event, Flight, Match
from league.score_errors import ScoreRefused

ENTRY = ("seed:", "pool:")
POOLS_LOCKED = "The bracket has started, so pool scores are locked."
_GONE = (Match.Status.CANCELLED, Match.Status.VOID)


# --- state -------------------------------------------------------------------


def _bracket(flight: Flight) -> list[Match]:
    """The flight's bracket matches, earliest bracket round first."""
    return list(
        Match.objects.filter(flight=flight, stage=Match.Stage.BRACKET)
        .select_related("team_a", "team_b")
        .order_by("bracket_round", "bracket_slot", "pk")
    )


def is_walkover(match: Match) -> bool:
    return (
        match.is_bracket
        and match.status == Match.Status.FINAL
        and match.forfeited_by_id is None
        and not match.games.exists()
    )


def is_automatic(match: Match) -> bool:
    """A bracket result nobody played: a walkover, or a forfeit by a team that has since
    withdrawn. These can be undone and worked out again when an earlier result changes."""
    if is_walkover(match):
        return True
    return (
        match.is_bracket
        and match.status == Match.Status.FINAL
        and match.forfeited_by_id is not None
        and match.forfeited_by.withdrawn_at is not None
    )


def _started(flight: Flight) -> bool:
    """A bracket match in the flight has a real result (automatic ones don't count)."""
    scored = flight.division.event.scored_match_ids()
    return any(m.pk in scored and not is_automatic(m) for m in _bracket(flight))


def pool_play_complete(flight: Flight) -> bool:
    """Every pool match is final; cancelled and void ones don't count."""
    return not (
        Match.objects.filter(flight=flight, stage=Match.Stage.POOL)
        .exclude(status__in=_GONE)
        .exclude(status=Match.Status.FINAL)
        .exists()
    )


# --- resolving entry sources --------------------------------------------------


def _resolve(flight: Flight, today: date) -> dict[str, int | None]:
    """Each seed:/pool: source to a team id, skipping withdrawn teams; None if none left."""
    from league.standings import pool_table  # standings imports models only; avoids a cycle

    event: Event = flight.division.event
    result: dict[str, int | None] = {}
    if event.straight_bracket:
        seeded = [t.pk for t in pools.seeded_teams(flight)]
        for m in _bracket(flight):
            for src in (m.source_a, m.source_b):
                if src.startswith("seed:"):
                    n = int(src.split(":")[1])
                    result[src] = seeded[n - 1] if n <= len(seeded) else None
        return result
    for pool in flight.pools.all():
        table = pool_table(event, flight, pool, today)
        ranked = [r.team_id for r in table.rows if not r.withdrawn]
        for place in range(1, flight.advance_per_pool + 1):
            result[f"pool:{pool.name}:{place}"] = ranked[place - 1] if place <= len(ranked) else None
    return result


def _set(match: Match, side: str, team_id: int | None) -> None:
    if getattr(match, f"team_{side}_id") != team_id:
        setattr(match, f"team_{side}_id", team_id)
        match.save(update_fields=[f"team_{side}", "updated_at"])


def _reset(match: Match) -> None:
    """Back to an unplayed match with no teams."""
    match.games.all().delete()
    status = Match.Status.CANCELLED if match.status == Match.Status.CANCELLED else Match.Status.SCHEDULED
    Match.objects.filter(pk=match.pk).update(
        team_a=None, team_b=None, winner=None, forfeited_by=None, status=status
    )
    match.refresh_from_db()


def fill_flight(flight: Flight, today: date | None = None) -> None:
    """Put the bracket's first teams in from pool standings or seeds, or take them out
    while pool play is unfinished. Idempotent; does nothing once the bracket has started."""
    today = today or timezone.localdate()
    if _started(flight):
        return
    matches = _bracket(flight)
    for m in matches:
        _reset(m)
    event = flight.division.event
    if event.uses_pools and not pool_play_complete(flight):
        return
    resolved = _resolve(flight, today)
    for m in matches:
        for side in ("a", "b"):
            src = getattr(m, f"source_{side}")
            if src.startswith(ENTRY):
                _set(m, side, resolved.get(src))
    for m in _bracket(flight):
        _settle(m)


# --- dead sides and walkovers ---------------------------------------------------


def _feeder(match: Match, side: str) -> Match | None:
    src = getattr(match, f"source_{side}")
    if src.startswith("winner:"):
        return Match.objects.filter(next_match=match, next_side=side).first()
    if src.startswith("loser:"):
        return Match.objects.filter(loser_next_match=match, loser_next_side=side).first()
    return None


def _dead(match: Match, side: str) -> bool:
    """This side can never get a team."""
    if getattr(match, f"team_{side}_id") is not None:
        return False
    src = getattr(match, f"source_{side}")
    if src.startswith(ENTRY):
        return True  # entry sides are all set at fill time; still empty means nobody
    feeder = _feeder(match, side)
    if feeder is None or feeder.status == Match.Status.VOID:
        return True
    return src.startswith("loser:") and is_walkover(feeder)


def walkover(match: Match, present_side: str) -> None:
    """The present team wins without playing, then advances."""
    match.games.all().delete()
    match.status = Match.Status.FINAL
    match.winner_id = getattr(match, f"team_{present_side}_id")
    match.forfeited_by_id = None
    match.save(update_fields=["status", "winner", "forfeited_by", "updated_at"])
    _advance(match)


def _forfeit_withdrawn(match: Match) -> bool:
    """Both teams are in and exactly one has withdrawn: it forfeits, the other advances."""
    if not match.has_teams:
        return False
    out = [t for t in (match.team_a, match.team_b) if t.withdrawn_at is not None]
    if len(out) == 2:  # nobody left to play it
        match.status = Match.Status.VOID
        match.save(update_fields=["status", "updated_at"])
        _advance(match)
        return True
    if len(out) != 1:
        return False
    match.games.all().delete()
    match.forfeited_by_id = out[0].pk
    match.winner_id = match.team_b_id if out[0].pk == match.team_a_id else match.team_a_id
    match.status = Match.Status.FINAL
    match.save(update_fields=["forfeited_by", "winner", "status", "updated_at"])
    _advance(match)
    return True


def _settle(match: Match) -> None:
    """Turn a match with a side that can never fill into a walkover (or void it if both),
    and forfeit a withdrawn team once its opponent arrives."""
    match.refresh_from_db()
    if match.status != Match.Status.SCHEDULED:
        return
    if _forfeit_withdrawn(match):
        return
    dead = {s: _dead(match, s) for s in ("a", "b")}
    if dead["a"] and dead["b"]:
        match.status = Match.Status.VOID
        match.save(update_fields=["status", "updated_at"])
        _advance(match)
    elif dead["a"] and match.team_b_id is not None:
        walkover(match, "b")
    elif dead["b"] and match.team_a_id is not None:
        walkover(match, "a")


def _unwind(match: Match) -> None:
    """Undo an automatic result (walkover, withdrawal forfeit or void) so it can be worked
    out again."""
    if match.status == Match.Status.VOID or is_automatic(match):
        match.status = Match.Status.SCHEDULED
        match.winner_id = None
        match.forfeited_by_id = None
        match.save(update_fields=["status", "winner", "forfeited_by", "updated_at"])
        _advance(match)


# --- advancing -------------------------------------------------------------------


def _advance(match: Match) -> None:
    """Carry this match's winner and loser (or nobody) into the matches it feeds."""
    winner = loser = None
    if match.status == Match.Status.FINAL and match.winner_id:
        winner = match.winner_id
        others = {match.team_a_id, match.team_b_id} - {winner}
        loser = next(iter(others), None)
    for later, side, team in (
        (match.next_match, match.next_side, winner),
        (match.loser_next_match, match.loser_next_side, loser),
    ):
        if later is None:
            continue
        later.refresh_from_db()
        if getattr(later, f"team_{side}_id") == team and later.status == Match.Status.SCHEDULED:
            _settle(later)
            continue
        _unwind(later)
        later.refresh_from_db()
        _set(later, side, team)
        _settle(later)


def after_change(match: Match, today: date | None = None) -> None:
    """Called after a score, forfeit or clear, in the same transaction."""
    match.refresh_from_db()
    if not match.is_bracket:
        fill_flight(match.flight, today)
    else:
        _advance(match)


# --- guards before a change ---------------------------------------------------------


def before_pool_change(match: Match) -> None:
    if not match.is_bracket and _started(match.flight):
        raise ScoreRefused(POOLS_LOCKED)


def before_bracket_change(match: Match, new_winner_id: int | None) -> None:
    """Refuse a new (or cleared) winner once the match it feeds has a real result."""
    if not match.is_bracket:
        return
    current = match.winner_id if match.status == Match.Status.FINAL else None
    if current == new_winner_id:
        return
    scored = match.flight.division.event.scored_match_ids()
    for later, side in (
        (match.next_match, match.next_side),
        (match.loser_next_match, match.loser_next_side),
    ):
        if later is not None and later.pk in scored and not is_automatic(later):
            team = getattr(later, f"team_{side}")
            name = team.name if team else "A team"
            raise ScoreRefused(f"{name} has already played the next round. Clear that score first.")


# --- start bracket now ----------------------------------------------------------------


def start_bracket_now(flight: Flight, user, today: date | None = None) -> int:
    """Cancel the flight's unplayed pool games and seed the bracket from the standings as
    they are. Returns how many games were cancelled. Locks the Event row."""
    with transaction.atomic():
        Event.objects.select_for_update().get(pk=flight.division.event_id)
        flight = Flight.objects.select_related("division__event").get(pk=flight.pk)
        if not flight.division.event.uses_pools or pool_play_complete(flight):
            raise ScoreRefused("Pool play is already complete.")
        unplayed = Match.objects.filter(
            flight=flight, stage=Match.Stage.POOL, status=Match.Status.SCHEDULED
        )
        count = unplayed.update(status=Match.Status.CANCELLED, last_edited_by=user)
        fill_flight(flight, today)
        return count
