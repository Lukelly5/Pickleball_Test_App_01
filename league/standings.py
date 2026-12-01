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
    pool: str = ""  # pool name for a pools tournament, else ""


def _counted(event: Event, today: date, flight_ids=None) -> list[Match]:
    """Final pool-play matches in live weeks, minus withdrawal forfeits whose week hasn't
    come. Bracket matches never count."""
    matches = Match.objects.filter(
        flight__division__event=event, status=Match.Status.FINAL, stage=Match.Stage.POOL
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


def _table(
    flight: Flight, teams: list, matches: list[Match], my_team_ids: frozenset[int], pool: str = ""
) -> Table:
    tallies = {t.pk: _Tally(t) for t in teams}
    for m in matches:
        for team_id, mine_side in ((m.team_a_id, True), (m.team_b_id, False)):
            tally = tallies[team_id]
            tally.gp += 1
            tally.w += m.winner_id == team_id
            if m.forfeited_by_id is None:
                for g in m.games.all():
                    tally.pf += g.points_a if mine_side else g.points_b
                    tally.pa += g.points_b if mine_side else g.points_a
    ordered = _order(list(tallies.values()), matches)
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
    after = max((m.week.number for m in matches), default=None)
    return Table(flight.pk, flight.name, flight.division.level, after, rows, pool)


def _pool_tables(
    flight: Flight, matches: list[Match], my_team_ids: frozenset[int]
) -> list[Table]:
    teams = list(flight.teams.all())
    tables = []
    for pool in flight.pools.order_by("name"):
        ids = {t.pk for t in teams if t.pool_id == pool.pk}
        in_pool = [m for m in matches if m.team_a_id in ids and m.team_b_id in ids]
        tables.append(
            _table(flight, [t for t in teams if t.pk in ids], in_pool, my_team_ids, pool.name)
        )
    return tables


def pool_table(
    event: Event, flight: Flight, pool, today: date, my_team_ids: frozenset[int] = frozenset()
) -> Table:
    """One pool's table: the same rows and order as standings(), for that pool only."""
    matches = _counted(event, today, [flight.pk])
    ids = set(flight.teams.filter(pool=pool).values_list("pk", flat=True))
    in_pool = [m for m in matches if m.team_a_id in ids and m.team_b_id in ids]
    teams = [t for t in flight.teams.all() if t.pk in ids]
    return _table(flight, teams, in_pool, my_team_ids, pool.name)


def standings(
    event: Event,
    division: str,
    flight: int | None,
    my_team_ids: frozenset[int],
    today: date,
) -> list[Table]:
    """One table per flight; per pool for a pools tournament; none for a straight bracket."""
    if event.straight_bracket:
        return []
    flights = Flight.objects.filter(division__event=event).select_related("division")
    if flight:
        flights = flights.filter(pk=flight)
    elif division:
        flights = flights.filter(division__level=division)
    flights = list(flights.prefetch_related("teams", "pools").order_by("division__pk", "pk"))

    matches = _counted(event, today, [f.pk for f in flights])
    by_flight: dict[int, list[Match]] = {}
    for m in matches:
        by_flight.setdefault(m.flight_id, []).append(m)

    tables = []
    for f in flights:
        flight_matches = by_flight.get(f.pk, [])
        if event.uses_pools and f.pools.exists():
            tables.extend(_pool_tables(f, flight_matches, my_team_ids))
        else:
            tables.append(_table(f, list(f.teams.all()), flight_matches, my_team_ids))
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
