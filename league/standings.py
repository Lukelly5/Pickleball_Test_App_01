"""Standings: win percentage, point differential and head-to-head, per flight."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from itertools import groupby

from django.db.models import Q

from league.models import Event, Flight, Match, Week


@dataclass(frozen=True)
class Row:
    rank: int
    team_id: int
    name: str
    gp: int
    w: int
    l: int  # noqa: E741
    pf: int
    pa: int
    diff: int
    withdrawn: bool
    mine: bool

    @property
    def pct_label(self) -> str:
        if self.gp == 0:
            return "—"
        pct = f"{self.w / self.gp:.3f}"
        return pct if pct.startswith("1") else pct[1:]

    @property
    def diff_label(self) -> str:
        return f"+{self.diff}" if self.diff > 0 else str(self.diff)


@dataclass(frozen=True)
class Result:
    week_no: int
    opponent: str
    won: bool
    forfeit: bool
    games: tuple[tuple[int, int], ...]  # (for, against) from this team's side


@dataclass(frozen=True)
class Table:
    flight_id: int
    flight_name: str
    level: str
    after_week: int | None
    rows: tuple[Row, ...]


def _counted(event: Event, today: date, flight_ids=None) -> list[Match]:
    """Final matches in live weeks, minus withdrawal forfeits whose week hasn't come."""
    matches = Match.objects.filter(
        flight__division__event=event, status=Match.Status.FINAL
    ).exclude(week__status=Week.Status.CANCELLED)
    if flight_ids is not None:
        matches = matches.filter(flight_id__in=flight_ids)
    matches = matches.exclude(
        Q(forfeited_by__withdrawn_at__isnull=False) & Q(week__date__gt=today)
    )
    return list(
        matches.select_related("week", "team_a", "team_b", "forfeited_by")
        .prefetch_related("games")
        .order_by("week__number", "round_no", "pk")
    )


def has_scores(event: Event, today: date) -> bool:
    return bool(_counted(event, today))


@dataclass
class _Tally:
    team: object
    gp: int = 0
    w: int = 0
    pf: int = 0
    pa: int = 0

    @property
    def l(self) -> int:  # noqa: E741
        return self.gp - self.w

    @property
    def diff(self) -> int:
        return self.pf - self.pa


def _order(tallies: list[_Tally], matches: list[Match]) -> list[_Tally]:
    def key(t: _Tally):
        return (t.gp == 0, -Fraction(t.w, t.gp) if t.gp else 0, -t.diff)

    ordered: list[_Tally] = []
    for group in (
        [t for t in tallies if t.team.withdrawn_at is None],
        [t for t in tallies if t.team.withdrawn_at is not None],
    ):
        group.sort(key=key)
        for _, run in groupby(group, key=key):
            run = list(run)
            ordered.extend(_break_tie(run, matches) if len(run) > 1 else run)
    return ordered


def _break_tie(run: list[_Tally], matches: list[Match]) -> list[_Tally]:
    ids = {t.team.pk for t in run}
    h2h = {pk: [0, 0] for pk in ids}  # [games played, wins] among the run
    for m in matches:
        if m.team_a_id in ids and m.team_b_id in ids:
            for pk in (m.team_a_id, m.team_b_id):
                h2h[pk][0] += 1
            if m.winner_id in h2h:  # a final with no winner can only come from the Django admin
                h2h[m.winner_id][1] += 1
    if all(gp for gp, _ in h2h.values()):
        return sorted(
            run, key=lambda t: (-Fraction(h2h[t.team.pk][1], h2h[t.team.pk][0]), t.team.name.lower())
        )
    return sorted(run, key=lambda t: t.team.name.lower())


def standings(
    event: Event,
    division: str,
    flight: int | None,
    my_team_ids: frozenset[int],
    today: date,
) -> list[Table]:
    flights = Flight.objects.filter(division__event=event).select_related("division")
    if flight:
        flights = flights.filter(pk=flight)
    elif division:
        flights = flights.filter(division__level=division)
    flights = list(flights.prefetch_related("teams").order_by("division__pk", "pk"))

    matches = _counted(event, today, [f.pk for f in flights])
    by_flight: dict[int, list[Match]] = {}
    for m in matches:
        by_flight.setdefault(m.flight_id, []).append(m)

    tables = []
    for f in flights:
        flight_matches = by_flight.get(f.pk, [])
        tallies = {t.pk: _Tally(t) for t in f.teams.all()}
        for m in flight_matches:
            for team_id, mine_side in ((m.team_a_id, True), (m.team_b_id, False)):
                tally = tallies[team_id]
                tally.gp += 1
                tally.w += m.winner_id == team_id
                if m.forfeited_by_id is None:
                    for g in m.games.all():
                        tally.pf += g.points_a if mine_side else g.points_b
                        tally.pa += g.points_b if mine_side else g.points_a
        ordered = _order(list(tallies.values()), flight_matches)
        rows = tuple(
            Row(
                rank,
                t.team.pk,
                t.team.name,
                t.gp,
                t.w,
                t.l,
                t.pf,
                t.pa,
                t.diff,
                t.team.withdrawn_at is not None,
                t.team.pk in my_team_ids,
            )
            for rank, t in enumerate(ordered, start=1)
        )
        after = max((m.week.number for m in flight_matches), default=None)
        tables.append(Table(f.pk, f.name, f.division.level, after, rows))
    return tables


def team_results(event: Event, team_ids: Iterable[int], today: date) -> dict[int, list[Result]]:
    results: dict[int, list[Result]] = {pk: [] for pk in team_ids}
    for m in _counted(event, today):
        forfeit = m.forfeited_by_id is not None
        games = sorted(m.games.all(), key=lambda g: g.game_no)
        for team, other, mine_side in ((m.team_a, m.team_b, True), (m.team_b, m.team_a, False)):
            if team.pk not in results:
                continue
            pairs = ()
            if not forfeit:
                pairs = tuple(
                    (g.points_a, g.points_b) if mine_side else (g.points_b, g.points_a)
                    for g in games
                )
            results[team.pk].append(
                Result(m.week.number, other.name, m.winner_id == team.pk, forfeit, pairs)
            )
    return results
