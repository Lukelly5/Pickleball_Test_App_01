"""Seed order and pool assignment for tournament flights. No views, no HTTP, no locks:
callers that write hold `league.setup.editing(event)`."""

from typing import Literal

from django.db import transaction
from django.db.models import Count, Q

from league.models import Flight, Pool, Team

POOL_NAMES = "ABCDEFGH"


def seeded_teams(flight: Flight) -> list[Team]:
    """Active teams in seed order; unnumbered (0) seeds fall back to the order added."""
    teams = list(flight.teams.filter(withdrawn_at__isnull=True).select_related("pool"))
    return sorted(teams, key=lambda t: (t.seed == 0, t.seed, t.pk))


def _renumber(teams: list[Team]) -> None:
    for i, team in enumerate(teams, start=1):
        if team.seed != i:
            team.seed = i
            team.save(update_fields=["seed"])


def move_seed(team: Team, direction: Literal["up", "down"]) -> None:
    with transaction.atomic():
        teams = seeded_teams(team.flight)
        _renumber(teams)
        i = next(n for n, t in enumerate(teams) if t.pk == team.pk)
        j = i - 1 if direction == "up" else i + 1
        if not 0 <= j < len(teams):
            return
        teams[i], teams[j] = teams[j], teams[i]
        _renumber(teams)


def next_seed(flight: Flight) -> int:
    return 1 + max((t.seed for t in flight.teams.all()), default=0)


def snake_assign(n_teams: int, n_pools: int) -> list[int]:
    """Pool index per seed position: A, B, C, C, B, A, A, B, ..."""
    result = []
    for i in range(n_teams):
        row, col = divmod(i, n_pools)
        result.append(col if row % 2 == 0 else n_pools - 1 - col)
    return result


def set_pool_count(flight: Flight, n: int) -> None:
    with transaction.atomic():
        wanted = list(POOL_NAMES[:n])
        Pool.objects.filter(flight=flight).exclude(name__in=wanted).delete()
        pools = []
        for order, name in enumerate(wanted):
            pool, _ = Pool.objects.update_or_create(
                flight=flight, name=name, defaults={"order": order}
            )
            pools.append(pool)
        teams = seeded_teams(flight)
        for team, index in zip(teams, snake_assign(len(teams), n)):
            if team.pool_id != pools[index].pk:
                team.pool = pools[index]
                team.save(update_fields=["pool"])


def move_team(team: Team, pool: Pool) -> None:
    team.pool = pool
    team.save(update_fields=["pool"])


def pool_for_new_team(flight: Flight) -> Pool | None:
    """The pool with the fewest active teams (the first such), or None without pools."""
    return (
        flight.pools.annotate(n=Count("teams", filter=Q(teams__withdrawn_at__isnull=True)))
        .order_by("n", "order", "pk")
        .first()
    )


def pool_sizes(flight: Flight) -> list[int]:
    return [
        p.n
        for p in flight.pools.annotate(
            n=Count("teams", filter=Q(teams__withdrawn_at__isnull=True))
        ).order_by("order", "pk")
    ]


def advancing(flight: Flight) -> int:
    """Teams advancing from each pool: the flight's setting, capped at the smallest pool."""
    smallest = min((n for n in pool_sizes(flight) if n >= 2), default=None)
    return flight.advance_per_pool if smallest is None else min(flight.advance_per_pool, smallest)


def pool_problem(flight: Flight) -> str | None:
    if any(n < 2 for n in pool_sizes(flight)):
        return f"{flight.name} needs at least 2 teams in every pool."
    return None
