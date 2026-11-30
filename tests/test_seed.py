import pytest
from django.core.management import call_command
from django.db.models import Count

from django.core.management.base import CommandError

from accounts.models import Organization, User
from league.models import Event, Flight, Match, Player
from tests.factories import make_event

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def debug_on(settings):
    settings.DEBUG = True  # the test runner turns it off


def test_seed_creates_demo():
    call_command("seed_demo")
    assert Event.objects.count() == 2 and Flight.objects.count() == 7 and Match.objects.count() == 128
    assert User.objects.get(email="admin@example.com").check_password("pickleball")
    assert Organization.objects.get().name == "Waco Regional (Demo)"
    league = Event.objects.get(name="Spring Tuesday League")
    league_counts = [f.teams.count() for f in Flight.objects.filter(division__event=league).order_by("division__pk", "pk")]
    assert league_counts == [4, 4, 5, 5, 6, 6]
    tournament = Event.objects.get(name="March Madness Shootout")
    assert [f.teams.count() for f in Flight.objects.filter(division__event=tournament)] == [8]
    # Pools of 4 (6 games each), top 2 advance: semis, final and third place.
    assert (tournament.tournament_format, tournament.third_place) == ("pools", True)
    flight = Flight.objects.get(division__event=tournament)
    assert flight.advance_per_pool == 2
    assert sorted(p.teams.count() for p in flight.pools.all()) == [4, 4]
    assert Match.objects.filter(flight=flight, stage="pool").count() == 12
    assert Match.objects.filter(flight=flight, stage="bracket").count() == 4


def test_seed_league_has_a_player_on_two_flights_each_division():
    call_command("seed_demo")
    league = Event.objects.get(name="Spring Tuesday League")
    for division in league.divisions.all():
        assert Player.objects.filter(teams__flight__division=division).annotate(n=Count("teams")).filter(n=2).exists()


def test_seed_twice_does_not_duplicate(capsys):
    call_command("seed_demo")
    call_command("seed_demo")
    assert "Demo data already exists. Use --reset to rebuild it." in capsys.readouterr().out
    assert Match.objects.count() == 128


def test_seed_reset_rebuilds():
    call_command("seed_demo")
    call_command("seed_demo", "--reset")
    assert Event.objects.count() == 2 and Match.objects.count() == 128 and User.objects.count() == 2


def test_seed_does_not_touch_a_real_organization():
    real = make_event(name="Real Event")
    assert real.organization.name == "Waco Regional"
    call_command("seed_demo", "--reset")
    assert Organization.objects.filter(name="Waco Regional").exists()
    assert Event.objects.filter(name="Real Event").exists()
    call_command("seed_demo", "--reset")
    assert Event.objects.filter(name="Real Event").exists()


def test_seed_refuses_without_debug(settings, capsys):
    settings.DEBUG = False
    with pytest.raises(CommandError):
        call_command("seed_demo")
    assert "seed_demo only runs with DEBUG on. Use --force to run it anyway." in capsys.readouterr().err
    assert Event.objects.count() == 0


def test_seed_force_runs_without_debug(settings):
    settings.DEBUG = False
    call_command("seed_demo", "--force")
    assert Event.objects.count() == 2


def test_seed_adopts_existing_admin_user():
    User.objects.create_user("admin@example.com", "old")
    call_command("seed_demo")
    user = User.objects.get(email="admin@example.com")
    assert user.check_password("pickleball")
    assert user.is_admin and user.is_staff and user.is_superuser
    assert user.organization.name == "Waco Regional (Demo)"


def test_seed_creates_player_login_on_two_flights():
    call_command("seed_demo")
    user = User.objects.get(email="player@example.com")
    assert not user.is_admin and user.check_password("pickleball")
    assert user.player.teams.count() == 2
    assert user.organization.name == "Waco Regional (Demo)"


def test_seed_league_published_tournament_draft():
    call_command("seed_demo")
    assert Event.objects.get(name="Spring Tuesday League").status == "published"
    assert Event.objects.get(name="March Madness Shootout").status == "draft"


def test_seed_reset_removes_player_login_first():
    call_command("seed_demo")
    call_command("seed_demo", "--reset")
    assert User.objects.filter(email="player@example.com").count() == 1


def test_seed_league_has_share_token():
    call_command("seed_demo")
    assert Event.objects.get(name="Spring Tuesday League").share_token
    assert Event.objects.get(name="March Madness Shootout").share_token is None


def _league_dates():
    league = Event.objects.get(name="Spring Tuesday League")
    return league, [w.date for w in league.weeks.order_by("number")]


def test_seed_tonight_dates_week_2_today():
    from datetime import timedelta
    from django.utils import timezone

    call_command("seed_demo", "--tonight")
    today = timezone.localdate()
    league, dates = _league_dates()
    assert dates == [today - timedelta(days=7), today, today + timedelta(days=7), today + timedelta(days=14)]
    assert league.start_date == today - timedelta(days=7)


def test_seed_tonight_on_existing_demo(capsys):
    from django.utils import timezone

    call_command("seed_demo")
    matches = Match.objects.count()
    capsys.readouterr()
    call_command("seed_demo", "--tonight")
    out = capsys.readouterr().out
    league, dates = _league_dates()
    assert dates[1] == timezone.localdate()
    assert "Demo league re-dated: Week 2 is tonight." in out and "already exists" not in out
    assert Organization.objects.count() == 1
    assert league.status == Event.Status.PUBLISHED and Match.objects.count() == matches


def test_seed_without_tonight_unchanged():
    from datetime import date

    call_command("seed_demo")
    assert _league_dates()[1][0] == date(2027, 3, 2)


def test_seed_tonight_without_demo_league_errors():
    call_command("seed_demo")
    Event.objects.filter(name="Spring Tuesday League").delete()
    with pytest.raises(CommandError, match="seed_demo --reset"):
        call_command("seed_demo", "--tonight")


def test_seed_has_each_account_status():
    from django.utils import timezone

    from accounts.people import account_statuses

    call_command("seed_demo")
    players = list(Player.objects.filter(organization__name="Waco Regional (Demo)"))
    statuses = account_statuses(players, timezone.now())
    assert {"active", "invited", "not_invited"} <= set(statuses.values())
    not_invited = [p for p in players if statuses[p.pk] == "not_invited"]
    assert any(p.email for p in not_invited)
