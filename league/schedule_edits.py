"""Database edits to a generated schedule: swap, move, publish, regenerate.

Each write runs in one transaction behind the Event row lock. The pure
`scheduler` engine decides whether an edit is legal; this module maps match
rows to engine slots and writes only the rows that changed.
"""

import scheduler
from django.db import transaction
from django.db.models import Q

from league.bracket_labels import stage_name
from league.models import Event, Match, new_token
from league.scheduling import generate_event, load_schedule
from league.setup_preview import plan_views

GONE = "That game is no longer on the schedule. Refresh and try again."
UNFILLED = "This match's teams aren't decided yet."
_LIVE = (Match.Status.SCHEDULED, Match.Status.FINAL)


class EditRefused(Exception):
    """str(exc) is the user-facing message."""


def scored_match_ids(event: Event) -> set[int]:
    """Matches that are final, forfeited, or have any game score."""
    return event.scored_match_ids()


def _locked_matches(event: Event, ids) -> tuple[Event, dict[int, Match]]:
    """Lock the event, then fetch and vet the matches. Must run in a transaction."""
    locked = Event.objects.select_for_update().get(pk=event.pk)
    wanted = set(ids)
    found = {
        m.pk: m
        for m in Match.objects.filter(
            pk__in=wanted, flight__division__event=locked
        ).select_related("week", "team_a", "team_b")
    }
    if wanted - found.keys():
        raise EditRefused(GONE)
    scored = scored_match_ids(locked)
    for pk in ids:
        m = found[pk]
        if m.pk in scored:
            raise EditRefused("Can't change a game that already has a score.")
        if any(t is not None and t.withdrawn_at for t in (m.team_a, m.team_b)):
            raise EditRefused("Can't change a game with a withdrawn team.")
        if m.week.status == m.week.Status.CANCELLED:
            raise EditRefused(f"Week {m.week.number} is cancelled, so its games can't change.")
    return locked, found


def _feeder_rounds(m: Match) -> list[int]:
    """Rounds of the games whose results fill this bracket match: the bracket matches
    that feed it, plus all of the flight's pool play when a side comes from a pool."""
    feeders = Match.objects.filter(
        Q(next_match=m) | Q(loser_next_match=m), status__in=_LIVE
    ).values_list("round_no", flat=True)
    rounds = list(feeders)
    if any(s.startswith("pool:") for s in (m.source_a, m.source_b)):
        rounds += Match.objects.filter(
            flight_id=m.flight_id, stage=Match.Stage.POOL, status__in=_LIVE
        ).values_list("round_no", flat=True)
    return rounds


def _check_order(m: Match, round_no: int) -> None:
    """Refuse a move that would put a game out of bracket order."""
    if round_no == m.round_no:
        return
    if not m.is_bracket:
        first = (
            Match.objects.filter(flight_id=m.flight_id, stage=Match.Stage.BRACKET, status__in=_LIVE)
            .filter(Q(source_a__startswith="pool:") | Q(source_b__startswith="pool:"))
            .order_by("round_no")
            .first()
        )
        if first is not None and round_no >= first.round_no:
            raise EditRefused(f"Can't move: pool games must come before the {stage_name(first)}.")
        return
    name = stage_name(m)
    if round_no <= max(_feeder_rounds(m), default=0):
        raise EditRefused(f"Can't move: {name} must come after the games that feed it.")
    for later in (m.next_match, m.loser_next_match):
        if later is not None and later.status in _LIVE and round_no >= later.round_no:
            raise EditRefused(f"Can't move: {name} must come before the {stage_name(later)}.")


def _is_entry(m: Match, side: str) -> bool:
    """A first-round bracket slot: its team comes from a seed or a pool place."""
    return getattr(m, f"source_{side}").startswith(("seed:", "pool:"))


def _check_team_swap(event: Event, ma: Match, side_a: str, mb: Match, side_b: str) -> None:
    if not (ma.is_bracket or mb.is_bracket):
        return
    if ma.is_bracket != mb.is_bracket:
        raise EditRefused("Can't swap a bracket team with a pool game.")
    if getattr(ma, f"team_{side_a}_id") is None or getattr(mb, f"team_{side_b}_id") is None:
        raise EditRefused(UNFILLED)
    if not (_is_entry(ma, side_a) and _is_entry(mb, side_b)):
        raise EditRefused("Only first-round bracket teams can be swapped.")
    scored = scored_match_ids(event)
    if Match.objects.filter(
        flight_id__in={ma.flight_id, mb.flight_id}, stage=Match.Stage.BRACKET, pk__in=scored
    ).exists():
        raise EditRefused("The bracket has started, so its teams can't change.")


def _slot(m: Match) -> scheduler.swap.Slot:
    return (m.week.number, m.round_no, m.court_no)


def _run(fn, *args):
    """Run an engine edit; a missing slot or conflict becomes a refusal."""
    try:
        return fn(*args)
    except scheduler.SwapConflict as exc:
        raise EditRefused(str(exc)) from exc
    except KeyError as exc:  # row isn't SCHEDULED/FINAL, so the engine can't see it
        raise EditRefused(GONE) from exc


def swap_games(event: Event, match_a: int, match_b: int) -> None:
    with transaction.atomic():
        locked, found = _locked_matches(event, [match_a, match_b])
        a, b = found[match_a], found[match_b]
        _check_order(a, b.round_no)
        _check_order(b, a.round_no)
        schedule, _ = load_schedule(locked)
        _run(scheduler.swap_games, schedule, _slot(a), _slot(b))
        if a.pk == b.pk:
            return
        a_round, a_court = a.round_no, a.court_no
        # Park A on a court no row uses so the unique slot constraint never trips.
        a.court_no = 1 + max(
            Match.objects.filter(week=a.week).values_list("court_no", flat=True)
        )
        a.save(update_fields=["court_no", "updated_at"])
        b_round, b_court = b.round_no, b.court_no
        b.round_no, b.court_no = a_round, a_court
        b.save(update_fields=["round_no", "court_no", "updated_at"])
        a.round_no, a.court_no = b_round, b_court
        a.save(update_fields=["round_no", "court_no", "updated_at"])


def swap_teams(event: Event, a: tuple[int, str], b: tuple[int, str]) -> None:
    (id_a, side_a), (id_b, side_b) = a, b
    with transaction.atomic():
        locked, found = _locked_matches(event, [id_a, id_b])
        ma, mb = found[id_a], found[id_b]
        _check_team_swap(locked, ma, side_a, mb, side_b)
        schedule, _ = load_schedule(locked)
        _run(scheduler.swap_teams, schedule, (_slot(ma), side_a), (_slot(mb), side_b))
        if (id_a, side_a) == (id_b, side_b):
            return
        field_a, field_b = f"team_{side_a}_id", f"team_{side_b}_id"
        team_a, team_b = getattr(ma, field_a), getattr(mb, field_b)
        setattr(ma, field_a, team_b)
        setattr(mb, field_b, team_a)
        for m in {ma.pk: ma, mb.pk: mb}.values():
            m.save(update_fields=["team_a", "team_b", "updated_at"])


def move_game(event: Event, match_id: int, round_no: int, court_no: int) -> None:
    with transaction.atomic():
        locked, found = _locked_matches(event, [match_id])
        m = found[match_id]
        target = (m.week.number, round_no, court_no)
        schedule, _ = load_schedule(locked)
        if court_no < 1:
            n = locked.courts
            there = "there is only 1 court" if n == 1 else f"there are only {n} courts"
            raise EditRefused(f"Can't move: {there}.")
        if round_no < 1:
            top = max((g.round_no for g in schedule.week(m.week.number)), default=1)
            raise EditRefused(f"Can't move: Week {m.week.number} only has Rounds 1–{top}.")
        if (m.round_no, m.court_no) != (round_no, court_no) and Match.objects.filter(
            week=m.week, round_no=round_no, court_no=court_no
        ).exists():
            # Includes cancelled/void rows the engine can't see.
            raise EditRefused(
                f"Can't move: Court {court_no} in Round {round_no} already has a game."
            )
        _check_order(m, round_no)
        _run(scheduler.move_game, schedule, _slot(m), target)
        if (m.round_no, m.court_no) == (round_no, court_no):
            return
        m.round_no, m.court_no = round_no, court_no
        m.save(update_fields=["round_no", "court_no", "updated_at"])


def publish(event: Event) -> None:
    with transaction.atomic():
        locked = Event.objects.select_for_update().get(pk=event.pk)
        if locked.status != Event.Status.DRAFT:
            return
        if locked.schedule_stale:
            raise EditRefused("Regenerate first: inputs changed since this schedule was made.")
        if not Match.objects.filter(flight__division__event=locked).exists():
            raise EditRefused("Generate a schedule before publishing.")
        token = locked.share_token or new_token()
        Event.objects.filter(pk=locked.pk).update(status=Event.Status.PUBLISHED, share_token=token)
    event.status = Event.Status.PUBLISHED
    event.share_token = token


def regenerate(event: Event) -> scheduler.Schedule:
    views, _ = plan_views(event)
    for v in views:
        if v.blocker:
            raise scheduler.ScheduleError(v.blocker)
    return generate_event(event)
