"""Players on teams in two flights who are (or could be) in two games in one round.

The scheduler keeps known teams apart, but a bracket side is undecided until pool play
ends, so any team in that flight might land there. Read-only; no lock needed."""

from collections import defaultdict

from league.models import Event, Match, Team, TeamMember

_LIVE = (Match.Status.SCHEDULED, Match.Status.FINAL)


def _players_by_team(event: Event) -> dict[int, set[int]]:
    result: dict[int, set[int]] = defaultdict(set)
    for team_id, player_id in TeamMember.objects.filter(
        team__flight__division__event=event
    ).values_list("team_id", "player_id"):
        result[team_id].add(player_id)
    return result


def _appearances(event: Event):
    """(week, round) -> player -> [(match, definite)] for every live match."""
    players = _players_by_team(event)
    active = defaultdict(list)  # flight -> active team ids
    for pk, flight_id in Team.objects.filter(
        flight__division__event=event, withdrawn_at__isnull=True
    ).values_list("pk", "flight_id"):
        active[flight_id].append(pk)
    found: dict[tuple[int, int], dict[int, list]] = defaultdict(lambda: defaultdict(list))
    matches = (
        Match.objects.filter(flight__division__event=event, status__in=_LIVE)
        .select_related("flight", "week")
        .order_by("round_no", "court_no")
    )
    for m in matches:
        slot = found[(m.week.number, m.round_no)]
        definite = {m.team_a_id, m.team_b_id} - {None}
        for team_id in definite:
            for p in players[team_id]:
                slot[p].append((m, True))
        if len(definite) < 2:
            for team_id in set(active[m.flight_id]) - definite:
                for p in players[team_id]:
                    slot[p].append((m, False))
    return found


def _names(ids) -> dict[int, str]:
    from league.models import Player

    return dict(Player.objects.filter(pk__in=ids).values_list("pk", "name"))


def possible_clashes(event: Event) -> list[str]:
    """`<Player> could be in two games in Round <n> (<Flight A> and <Flight B>).`"""
    lines = []
    for (_, round_no), by_player in _appearances(event).items():
        for player, hits in by_player.items():
            flights = {m.flight_id for m, _ in hits}
            if len(flights) < 2 or all(definite for _, definite in hits):
                continue
            by_flight = {m.flight_id: m.flight.name for m, _ in hits}
            first, second = sorted(by_flight)[:2]  # flights in the order they were added
            lines.append((round_no, player, by_flight[first], by_flight[second]))
    who = _names({p for _, p, _, _ in lines})
    return [
        f"{who[p]} could be in two games in Round {r} ({a} and {b})."
        for r, p, a, b in sorted(lines, key=lambda x: (x[0], who[x[1]]))
    ]


def actual_clashes(event: Event) -> list[str]:
    """`<Player> is in two games in Round <n>. Move one.` Only while one of the games is
    still to be played, since a played game can't be moved."""
    lines = []
    for (_, round_no), by_player in _appearances(event).items():
        for player, hits in by_player.items():
            definite = {m.pk: m for m, d in hits if d and m.has_teams}
            unplayed = any(m.status == Match.Status.SCHEDULED for m in definite.values())
            if len(definite) >= 2 and unplayed:
                lines.append((round_no, player))
    who = _names({p for _, p in lines})
    return [
        f"{who[p]} is in two games in Round {r}. Move one."
        for r, p in sorted(lines, key=lambda x: (x[0], who[x[1]]))
    ]
