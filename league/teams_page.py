"""Teams tab: each flight's teams with players, account status, record and results."""

from dataclasses import dataclass
from datetime import date, datetime

from accounts.people import account_statuses
from league.models import Event, Flight
from league.standings import Result, standings, team_results


@dataclass(frozen=True)
class PlayerLine:
    name: str
    account: str  # "active" | "invited" | "not_invited"


@dataclass(frozen=True)
class TeamCard:
    team_id: int
    name: str
    withdrawn: bool
    record: str  # "3–1"
    players: tuple[PlayerLine, ...]
    results: tuple[Result, ...]


@dataclass(frozen=True)
class FlightTeams:
    flight_id: int
    flight_name: str
    level: str
    teams: tuple[TeamCard, ...]


def teams_page(
    event: Event, division: str, flight: int | None, today: date, now: datetime
) -> list[FlightTeams]:
    flights = Flight.objects.filter(division__event=event).select_related("division")
    if flight:
        flights = flights.filter(pk=flight)
    elif division:
        flights = flights.filter(division__level=division)
    flights = list(
        flights.prefetch_related("teams__members__player").order_by("division__pk", "pk")
    )

    records = {
        row.team_id: f"{row.w}–{row.l}"
        for table in standings(event, division, flight, frozenset(), today)
        for row in table.rows
    }
    team_ids = [t.pk for f in flights for t in f.teams.all()]
    results = team_results(event, team_ids, today)
    statuses = account_statuses(
        {m.player_id: m.player for f in flights for t in f.teams.all() for m in t.members.all()}.values(),
        now,
    )

    pages = []
    for f in flights:
        teams = sorted(f.teams.all(), key=lambda t: (t.withdrawn_at is not None, t.name.lower()))
        cards = tuple(
            TeamCard(
                team_id=t.pk,
                name=t.name,
                withdrawn=t.withdrawn_at is not None,
                record=records.get(t.pk, "0–0"),
                players=tuple(
                    PlayerLine(m.player.name, statuses[m.player_id])
                    for m in t.members.all()
                ),
                results=tuple(results.get(t.pk, ())),
            )
            for t in teams
        )
        pages.append(FlightTeams(f.pk, f.name, f.division.level, cards))
    return pages
