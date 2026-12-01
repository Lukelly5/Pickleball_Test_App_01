"""P11 My Games: the player's next game and one record card per team."""

from dataclasses import dataclass
from datetime import date

from django.db.models import Q
from django.urls import reverse

from .bracket_labels import side_label
from .models import Event, Match, Player, Team, Week
from .standings import standings


@dataclass(frozen=True)
class NextUp:
    event_name: str
    week_no: int
    day: date
    tonight: bool
    round_no: int
    court_no: int
    flight_name: str
    opponent: str
    url: str
    tournament: bool = False


@dataclass(frozen=True)
class MyTeam:
    name: str
    event_name: str
    flight_name: str
    record: str  # "W–L"
    withdrawn: bool
    completed: bool
    schedule_url: str
    standings_url: str


def next_up_for(teams: list[Team], today: date) -> NextUp | None:
    mine = {t.pk for t in teams if t.withdrawn_at is None}
    match = (
        Match.objects.filter(
            Q(team_a_id__in=mine) | Q(team_b_id__in=mine),
            status=Match.Status.SCHEDULED,
            forfeited_by=None,
            week__status=Week.Status.SCHEDULED,
            week__date__gte=today,
            flight__division__event__status=Event.Status.PUBLISHED,
        )
        .select_related("week", "team_a", "team_b", "flight__division__event")
        .order_by("week__date", "round_no", "court_no")
        .first()
        if mine
        else None
    )
    if match is None:
        return None
    event = match.flight.division.event
    other = "b" if match.team_a_id in mine else "a"
    opponent = match.team_b if other == "b" else match.team_a
    return NextUp(
        event_name=event.name,
        week_no=match.week.number,
        day=match.week.date,
        tonight=match.week.date == today,
        round_no=match.round_no,
        court_no=match.court_no,
        flight_name=match.flight.name,
        opponent=opponent.name if opponent else f"TBD ({side_label(match, other)})",
        url=f"{reverse('event_schedule', args=[event.pk])}?week={match.week.number}&flight={match.flight_id}",
        tournament=event.is_tournament,
    )


def my_games_page(
    player: Player | None, org_id: int | None, today: date
) -> tuple[NextUp | None, list[MyTeam]]:
    if player is None or org_id is None:
        return None, []
    teams = list(
        Team.objects.filter(
            members__player=player,
            flight__division__event__organization_id=org_id,
            flight__division__event__status__in=[Event.Status.PUBLISHED, Event.Status.COMPLETED],
        )
        .select_related("flight__division__event")
        .order_by("name")
    )
    teams.sort(
        key=lambda t: (
            t.flight.division.event.status == Event.Status.COMPLETED,
            -t.flight.division.event.start_date.toordinal(),
        )
    )
    records: dict[int, str] = {}
    for event in {t.flight.division.event.pk: t.flight.division.event for t in teams}.values():
        for table in standings(event, "", None, frozenset(), today):
            for row in table.rows:
                records[row.team_id] = f"{row.w}–{row.l}"
    my_teams = []
    for team in teams:
        event = team.flight.division.event
        query = f"?flight={team.flight_id}"
        my_teams.append(
            MyTeam(
                name=team.name,
                event_name=event.name,
                flight_name=team.flight.name,
                # A straight bracket has no standings, so no win–loss record to show.
                record="" if event.straight_bracket else records.get(team.pk, "0–0"),
                withdrawn=team.withdrawn_at is not None,
                completed=event.status == Event.Status.COMPLETED,
                schedule_url=reverse("event_schedule", args=[event.pk]) + query,
                standings_url=reverse("event_standings", args=[event.pk]) + query,
            )
        )
    return (next_up_for(teams, today) if teams else None), my_teams
