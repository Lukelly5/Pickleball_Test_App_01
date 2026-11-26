from datetime import date, datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.db.models.query import QuerySet
from django.utils import timezone

from accounts.models import Organization, User
from league.models import Event, Match, Team, Week
from league.schedule_edits import GONE
from league.score_edits import can_score
from league.scheduling import generate_event
from league.team_edits import TeamEditRefused, remaining_games, withdraw_team
from tests.factories import add_flight, add_team, admin_of, make_event, score

pytestmark = pytest.mark.django_db

TODAY = date(2027, 3, 9)
NOW = timezone.make_aware(datetime(2027, 3, 9, 20))
NOT_PUBLISHED = "This league isn't published."


@pytest.fixture
def league():
    event = make_event(weeks=4, courts=3, status=Event.Status.PUBLISHED, match_format="best_of_3")
    flight = add_flight(event)
    for name in ("Dinkers", "Smashers", "Lobsters", "Kings"):
        add_team(flight, name)
    generate_event(event)
    return event


@pytest.fixture
def admin(league):
    return admin_of(league.organization)


@pytest.fixture
def kings(league):
    return Team.objects.get(flight__division__event=league, name="Kings")


def kings_matches(kings):
    return Match.objects.filter(Q(team_a=kings) | Q(team_b=kings)).select_related("week")


def test_withdraw_forfeits_remaining(league, admin, kings):
    n_remaining = remaining_games(kings)
    n = withdraw_team(league, kings.pk, admin, NOW)
    assert n == n_remaining > 0
    kings.refresh_from_db()
    assert kings.withdrawn_at == NOW
    for m in kings_matches(kings):
        opponent = m.team_b_id if m.team_a_id == kings.pk else m.team_a_id
        assert m.status == "final"
        assert m.forfeited_by_id == kings.pk
        assert m.winner_id == opponent
        assert m.last_edited_by == admin
        assert not m.games.exists()


def test_played_results_stand(league, admin, kings):
    played = kings_matches(kings).first()
    score(played, 11, 5)
    played.winner = kings
    played.status = Match.Status.FINAL
    played.save()
    n = withdraw_team(league, kings.pk, admin, NOW)
    assert n == kings_matches(kings).count() - 1
    played.refresh_from_db()
    assert played.winner_id == kings.pk
    assert played.forfeited_by_id is None
    assert played.last_edited_by is None
    assert played.games.count() == 1


def test_cancelled_week_untouched(league, admin, kings):
    Week.objects.filter(event=league, number=4).update(status=Week.Status.CANCELLED)
    withdraw_team(league, kings.pk, admin, NOW)
    in_week_4 = kings_matches(kings).filter(week__number=4)
    assert in_week_4.exists()
    assert all(m.status == "scheduled" and m.forfeited_by_id is None for m in in_week_4)


def test_cancelled_and_void_matches_untouched(league, admin, kings):
    first, second = list(kings_matches(kings))[:2]
    Match.objects.filter(pk=first.pk).update(status=Match.Status.CANCELLED)
    Match.objects.filter(pk=second.pk).update(status=Match.Status.VOID)
    withdraw_team(league, kings.pk, admin, NOW)
    for m in (first, second):
        m.refresh_from_db()
        assert m.forfeited_by_id is None
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.status, second.status) == ("cancelled", "void")


def test_refused_for_player(league, kings):
    user = User.objects.create_user("p@example.com", "pw", organization=league.organization)
    with pytest.raises(PermissionDenied):
        withdraw_team(league, kings.pk, user, NOW)


def test_refused_other_org_admin(league, kings):
    other = Organization.objects.create(name="Elsewhere")
    with pytest.raises(PermissionDenied):
        withdraw_team(league, kings.pk, admin_of(other, "x@example.com"), NOW)
    kings.refresh_from_db()
    assert kings.withdrawn_at is None


@pytest.mark.parametrize("status", [Event.Status.DRAFT, Event.Status.COMPLETED])
def test_refused_unpublished(league, admin, kings, status):
    Event.objects.filter(pk=league.pk).update(status=status)
    league.refresh_from_db()
    with pytest.raises(TeamEditRefused) as exc:
        withdraw_team(league, kings.pk, admin, NOW)
    assert str(exc.value) == NOT_PUBLISHED


def test_refused_twice(league, admin, kings):
    withdraw_team(league, kings.pk, admin, NOW)
    with pytest.raises(TeamEditRefused) as exc:
        withdraw_team(league, kings.pk, admin, NOW)
    assert str(exc.value) == "Kings is already withdrawn."
    assert kings_matches(kings).filter(forfeited_by=kings).count() == kings_matches(kings).count()


def test_team_gone(league, admin):
    other = make_event(name="Other", status=Event.Status.PUBLISHED)
    stranger = add_team(add_flight(other), "Strangers")
    with pytest.raises(TeamEditRefused) as exc:
        withdraw_team(league, stranger.pk, admin, NOW)
    assert str(exc.value) == GONE


def test_player_cannot_score_after(league, admin, kings):
    league.player_score_entry = True
    league.save()
    user = User.objects.create_user("p@example.com", "pw", organization=league.organization)
    player = kings.members.first().player
    player.user = user
    player.save()
    withdraw_team(league, kings.pk, admin, NOW)
    m = kings_matches(kings).first()
    assert can_score(user, m, TODAY) is False


def test_takes_event_lock(league, admin, kings, monkeypatch):
    locked = []
    original = QuerySet.select_for_update

    def spy(self, *args, **kwargs):
        locked.append(self.model)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(QuerySet, "select_for_update", spy)
    withdraw_team(league, kings.pk, admin, NOW)
    assert Event in locked
