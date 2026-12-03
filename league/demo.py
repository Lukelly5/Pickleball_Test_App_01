"""Demo events for a club: the seed_demo command and admin sign-up both build them here."""
from dataclasses import dataclass
from datetime import date, timedelta

from django.utils import timezone

from accounts.models import Organization
from league import pools
from league.models import Division, Event, Flight, Player, Team, TeamMember
from league.scheduling import generate_event

ORG_NAME = "Waco Regional (Demo)"
LEAGUE_NAME = "Spring Tuesday League"
TOURNAMENT_NAME = "March Madness Shootout"

FIRST_NAMES = [
    "Alex", "Blake", "Casey", "Drew", "Emery", "Finn", "Gray", "Harper", "Indy", "Jordan",
    "Kai", "Logan", "Morgan", "Nico", "Owen", "Parker", "Quinn", "Riley", "Sam", "Taylor",
]
LAST_NAMES = [
    "Adams", "Brooks", "Carter", "Diaz", "Ellis", "Foster", "Grant", "Hayes", "Ingram", "Jensen",
    "Keller", "Lopez", "Mercer", "Nolan", "Ortiz", "Patel", "Reed", "Shaw", "Turner", "Vega",
]
TEAM_NAMES = [
    "Dink Dynasty", "Kitchen Crashers", "Net Ninjas", "Paddle Pals",
    "Smash Brothers", "Lob Squad", "Drop Shot Dream", "Baseline Bandits",
]

# (level, men's teams, mixed teams)
LEAGUE_DIVISIONS = [
    (Division.Level.BEGINNER, 4, 4),
    (Division.Level.INTERMEDIATE, 5, 5),
    (Division.Level.ADVANCED, 6, 6),
]


@dataclass(frozen=True)
class DemoEvents:
    league: Event
    tournament: Event
    games: int
    two_flight_player: Player  # Intermediate, on both the Men's and the Mixed flight


class _Builder:
    def __init__(self, org: Organization):
        self.org = org
        self.player_count = 0

    def new_player(self) -> Player:
        i = self.player_count
        self.player_count += 1
        first = FIRST_NAMES[i % len(FIRST_NAMES)]
        last = LAST_NAMES[(i // len(FIRST_NAMES)) % len(LAST_NAMES)]
        return Player.objects.create(organization=self.org, name=f"{first} {last}")

    def flight(self, division, fmt, team_count, games, reuse=()) -> list[Player]:
        """Create a flight of two-player teams; returns every player used."""
        flight = Flight.objects.create(division=division, format=fmt, games_per_team_by_week=games)
        reuse = list(reuse)
        used = []
        for n in range(team_count):
            team = Team.objects.create(flight=flight, name=TEAM_NAMES[n])
            for _ in range(2):
                player = reuse.pop(0) if reuse else self.new_player()
                TeamMember.objects.create(team=team, player=player)
                used.append(player)
        return used


def build_demo_events(org: Organization) -> DemoEvents:
    """The 6-flight league (published, with a share link) and the 8-team pools tournament (draft)."""
    builder = _Builder(org)
    league = Event.objects.create(
        organization=org,
        name=LEAGUE_NAME,
        type=Event.Type.LEAGUE,
        start_date=date(2027, 3, 2),
        courts=6,
        setup_step=5,
    )
    league.set_week_count(4)
    two_flight_player = None
    for level, mens, mixed in LEAGUE_DIVISIONS:
        division = Division.objects.create(event=league, level=level)
        mens_players = builder.flight(division, Flight.Format.MENS, mens, [2, 2, 2, 2])
        # One man also plays Mixed, so the demo shows a player on two flights.
        shared = mens_players[0]
        builder.flight(division, Flight.Format.MIXED, mixed, [2, 2, 2, 2], reuse=[shared])
        if level == Division.Level.INTERMEDIATE:
            two_flight_player = shared

    tournament = Event.objects.create(
        organization=org,
        name=TOURNAMENT_NAME,
        type=Event.Type.TOURNAMENT,
        start_date=date(2027, 3, 13),
        courts=4,
        window_minutes=120,
        game_minutes=15,
        setup_step=5,
        tournament_format=Event.Format.POOLS,
        third_place=True,
    )
    tournament.set_week_count(1)
    division = Division.objects.create(event=tournament, level=Division.Level.INTERMEDIATE)
    # Two pools of 4 (a full round robin each), top 2 advance to semifinals.
    builder.flight(division, Flight.Format.MIXED, 8, [3])
    flight = division.flights.get()
    for seed, team in enumerate(flight.teams.order_by("pk"), start=1):
        team.seed = seed
        team.save(update_fields=["seed"])
    flight.advance_per_pool = 2
    flight.save(update_fields=["advance_per_pool"])
    pools.set_pool_count(flight, 2)

    games = sum(len(generate_event(e).matches) for e in (league, tournament))
    league.status = Event.Status.PUBLISHED
    league.save(update_fields=["status"])
    league.ensure_share_token()
    return DemoEvents(league, tournament, games, two_flight_player)


def redate_league(league: Event) -> None:
    """Date the weeks so Week 2 is today; the league starts a week earlier."""
    today = timezone.localdate()
    for week in league.weeks.all():
        week.date = today + timedelta(days=7 * (week.number - 2))
        week.save(update_fields=["date"])
    league.start_date = today - timedelta(days=7)
    league.save(update_fields=["start_date"])


def seed_club(org: Organization) -> DemoEvents:
    """A new club's own copy of the demo events, with Week 2 of the league tonight."""
    events = build_demo_events(org)
    redate_league(events.league)
    return events
