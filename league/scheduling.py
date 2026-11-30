"""Bridge between the Django models and the pure-Python `scheduler` package."""

from collections import Counter
from dataclasses import replace

import scheduler
from django.db import transaction
from django.db.models import Prefetch

from league import pools
from league.bracket_build import event_brackets, fill_seeds, write_bracket
from league.models import Event, Flight, Match, Team, TeamMember, Week
from league.setup import active_teams, ensure_pools


def _player_keys(event: Event) -> dict[int, str]:
    """Map Player pk -> scheduler player key. Names shared by different
    players in the event become "<name> (#<pk>)"."""
    players = {
        m.player_id: m.player.name
        for m in TeamMember.objects.filter(team__flight__division__event=event).select_related(
            "player"
        )
    }
    counts = Counter(players.values())
    return {
        pk: name if counts[name] == 1 else f"{name} (#{pk})" for pk, name in players.items()
    }


def _flight_rows(event: Event, include_withdrawn: bool = False) -> list[Flight]:
    members = Prefetch(
        "members", queryset=TeamMember.objects.order_by("pk").select_related("player")
    )
    teams = Team.objects.order_by("pk").select_related("pool").prefetch_related(members)
    if not include_withdrawn:
        teams = teams.filter(withdrawn_at__isnull=True)
    return list(
        Flight.objects.filter(division__event=event)
        .select_related("division")
        .prefetch_related(Prefetch("teams", queryset=teams), "pools")
        .order_by("division__pk", "pk")
    )


def _team(team: Team, keys: dict[int, str]) -> scheduler.Team:
    return scheduler.Team(
        id=str(team.pk),
        name=team.name,
        players=tuple(keys[m.player_id] for m in team.members.all()),
    )


def whole_flights(event: Event, include_withdrawn: bool = False) -> list[scheduler.Flight]:
    """One scheduler flight per flight, with every team, whatever the format."""
    keys = _player_keys(event)
    return [
        scheduler.Flight(
            id=str(flight.pk),
            name=flight.name,
            teams=tuple(_team(t, keys) for t in flight.teams.all()),
            games_per_team_by_week=tuple(flight.games_per_team_by_week),
        )
        for flight in _flight_rows(event, include_withdrawn)
    ]


def _round_robin(n: int) -> int:
    """Games per team in a full round robin of n teams (one week)."""
    if n < 2:
        return 0
    try:
        return scheduler.round_robin_preset(n, 1, 1)[0]
    except scheduler.ScheduleError:
        return 0


def event_flights(
    event: Event,
    include_withdrawn: bool = False,
    games: dict[int, list[int]] | None = None,
) -> list[scheduler.Flight]:
    """The flights the scheduler pairs up: whatever plays round-robin games.

    A league gives one per flight. A pool-play tournament gives one per pool (id
    "<flight pk>:<pool>"), each playing at most its own full round robin, so a small pool
    never repeats an opponent. A straight bracket gives none. `games` overrides a flight's
    games per team by week, by flight pk."""
    if event.straight_bracket:
        return []
    games = games or {}
    if not event.is_tournament:
        return [
            replace(f, games_per_team_by_week=tuple(games[int(f.id)]))
            if int(f.id) in games
            else f
            for f in whole_flights(event, include_withdrawn)
        ]
    keys = _player_keys(event)
    result = []
    for flight in _flight_rows(event, include_withdrawn):
        names = [p.name for p in flight.pools.all()] or ["A"]
        by_pool: dict[str, list[Team]] = {name: [] for name in names}
        for team in flight.teams.all():
            name = team.pool.name if team.pool and team.pool.name in by_pool else names[0]
            by_pool[name].append(team)
        planned = list(games.get(flight.pk, flight.games_per_team_by_week))
        for name, teams in by_pool.items():
            rr = _round_robin(sum(1 for t in teams if t.withdrawn_at is None))
            result.append(
                scheduler.Flight(
                    id=f"{flight.pk}:{name}",
                    name=f"{flight.name} · Pool {name}",
                    teams=tuple(_team(t, keys) for t in teams),
                    games_per_team_by_week=tuple(min(g, rr) for g in planned),
                )
            )
    return result


def _weeks(n: int) -> str:
    return f"{n} week" if n == 1 else f"{n} weeks"


def _check_tournament(event: Event, flights: list[Flight]) -> None:
    for flight in flights:
        if active_teams(flight).count() < 2:
            raise scheduler.ScheduleError(
                f"Add at least 2 teams to {flight.name} before generating."
            )
        if event.uses_pools and (problem := pools.pool_problem(flight)):
            raise scheduler.ScheduleError(problem)


def _check_ready(event: Event) -> None:
    flights = list(
        Flight.objects.filter(division__event=event)
        .select_related("division")
        .order_by("division__pk", "pk")
    )
    if not flights:
        raise scheduler.ScheduleError("Add at least one flight before generating.")
    if event.has_scores():
        raise scheduler.ScheduleError(
            "Scores have been entered, so the schedule can't be regenerated. "
            "Move individual games instead."
        )
    for team in Team.objects.filter(
        flight__division__event=event, withdrawn_at__isnull=True
    ).order_by("flight__division__pk", "flight__pk", "pk"):
        if problem := team.roster_problem():
            raise scheduler.ScheduleError(problem)
    if event.is_tournament:
        _check_tournament(event, flights)
    for flight in flights:
        games = flight.games_per_team_by_week
        if not isinstance(games, list) or not all(
            type(g) is int and g >= 0 for g in games
        ):
            raise scheduler.ScheduleError(f"{flight.name} has an invalid games-per-team list.")
    numbers = sorted(event.weeks.values_list("number", flat=True))
    weeks = len(numbers)
    for flight in flights:
        if len(flight.games_per_team_by_week) != weeks:
            raise scheduler.ScheduleError(
                f"{flight.name} has games for {_weeks(len(flight.games_per_team_by_week))} "
                f"but the event has {_weeks(weeks)}."
            )
    if numbers != list(range(1, weeks + 1)):
        raise scheduler.ScheduleError(
            f"{event.name}'s weeks must be numbered 1 to {weeks} with none missing."
        )


def _placeholder(key: str, side: str) -> scheduler.Team:
    """An undecided bracket side: no players, so it never clashes with anyone."""
    return scheduler.Team(id=f"tbd:{key}:{side}", name="TBD", players=())


def _bracket_matches(
    event: Event,
    brackets: list[scheduler.Bracket],
    placements: dict[tuple[str, str], tuple[int, int]],
    week: Week,
) -> list[scheduler.Match]:
    keys = _player_keys(event)
    result = []
    for bracket in brackets:
        flight = Flight.objects.get(pk=int(bracket.flight_id))
        rows = write_bracket(bracket, placements, flight, week)
        if event.straight_bracket:
            fill_seeds(flight, rows)  # Task 9's fill_flight replaces this.
        for key, row in rows.items():
            sides = [
                _placeholder(key, s) if team is None else _team(team, keys)
                for s, team in (("a", row.team_a), ("b", row.team_b))
            ]
            result.append(
                scheduler.Match(
                    flight_id=bracket.flight_id,
                    week=week.number,
                    round_no=row.round_no,
                    court_no=row.court_no,
                    team_a=sides[0],
                    team_b=sides[1],
                )
            )
    return result


def generate_event(event: Event) -> scheduler.Schedule:
    """Write the whole schedule: round-robin (pool) games, then each tournament flight's
    bracket, every match with a round and court. Returns it, undecided sides as "TBD"."""
    original = event
    with transaction.atomic():
        event = Event.objects.select_for_update().get(pk=event.pk)
        _check_ready(event)
        ensure_pools(event)
        schedule = scheduler.generate(event_flights(event), event.courts)
        brackets = event_brackets(event)
        placements = scheduler.place_brackets(schedule, brackets, event.courts)
        weeks = {w.number: w for w in Week.objects.filter(event=event)}
        Match.objects.filter(flight__division__event=event).delete()
        Match.objects.bulk_create(
            Match(
                flight_id=int(m.flight_id.split(":")[0]),
                week=weeks[m.week],
                round_no=m.round_no,
                court_no=m.court_no,
                team_a_id=int(m.team_a.id),
                team_b_id=int(m.team_b.id),
            )
            for m in schedule.matches
        )
        bracket = _bracket_matches(event, brackets, placements, weeks[1]) if brackets else []
        Event.objects.filter(pk=event.pk).update(schedule_stale=False)
    original.schedule_stale = False
    return scheduler.Schedule(schedule.matches + tuple(bracket), event.courts)


def load_schedule(
    event: Event, pool_only: bool = False
) -> tuple[scheduler.Schedule, list[scheduler.Flight]]:
    """The live schedule for swaps, moves and fairness, with whole flights.

    A bracket side not decided yet is a "TBD" team with no players, so it never clashes.
    `pool_only` leaves bracket matches out (fairness measures pool play only)."""
    flights = whole_flights(event, include_withdrawn=True)
    teams = {t.id: t for f in flights for t in f.teams}
    rows = Match.objects.filter(
        flight__division__event=event,
        status__in=[Match.Status.SCHEDULED, Match.Status.FINAL],
    ).select_related("week")
    if pool_only:
        rows = rows.filter(stage=Match.Stage.POOL)

    def side(row: Match, s: str) -> scheduler.Team:
        team_id = getattr(row, f"team_{s}_id")
        return _placeholder(str(row.pk), s) if team_id is None else teams[str(team_id)]

    matches = tuple(
        scheduler.Match(
            flight_id=str(row.flight_id),
            week=row.week.number,
            round_no=row.round_no,
            court_no=row.court_no,
            team_a=side(row, "a"),
            team_b=side(row, "b"),
        )
        for row in rows
    )
    return scheduler.Schedule(matches, event.courts), flights
