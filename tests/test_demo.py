import pytest
from django.utils import timezone

from accounts.models import Organization, User
from league.demo import seed_club
from league.models import Event, Invite, Match, Player

pytestmark = pytest.mark.django_db


def test_seed_club_builds_both_events_for_that_org():
    org = Organization.objects.create(name="Grader Club")
    result = seed_club(org)
    assert set(Event.objects.filter(organization=org).values_list("name", flat=True)) == {
        "Spring Tuesday League",
        "March Madness Shootout",
    }
    assert result.league.status == Event.Status.PUBLISHED and result.league.share_token
    assert result.tournament.status == Event.Status.DRAFT
    assert Match.objects.filter(flight__division__event__organization=org).count() == 128 == result.games


def test_seed_club_dates_week_2_today():
    result = seed_club(Organization.objects.create(name="Grader Club"))
    assert result.league.weeks.get(number=2).date == timezone.localdate()


def test_seed_club_creates_no_logins_invites_or_emails():
    org = Organization.objects.create(name="Grader Club")
    seed_club(org)
    assert User.objects.count() == 0 and Invite.objects.count() == 0
    assert not Player.objects.filter(organization=org).exclude(email="").exists()


def test_two_flight_player_is_on_two_intermediate_flights():
    result = seed_club(Organization.objects.create(name="Grader Club"))
    teams = result.two_flight_player.teams.all()
    assert teams.count() == 2 and {t.flight.division.level for t in teams} == {"intermediate"}


def test_two_clubs_get_the_same_player_names():
    a, b = Organization.objects.create(name="A"), Organization.objects.create(name="B")
    seed_club(a)
    seed_club(b)
    assert Event.objects.count() == 4
    names = lambda org: list(Player.objects.filter(organization=org).order_by("pk").values_list("name", flat=True))
    assert names(a) == names(b) and names(a)[0] == "Alex Adams"
