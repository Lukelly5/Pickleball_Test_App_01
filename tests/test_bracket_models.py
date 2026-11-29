import pytest
from django.db import IntegrityError, transaction

from league.models import Event, Match, Pool
from tests.factories import add_flight, add_pool, add_team, make_event, make_tournament


def _flight_and_teams():
    event = make_tournament()
    flight = add_flight(event, games=(3,))
    return event, flight, add_team(flight, "Dinkers"), add_team(flight, "Smashers")


@pytest.mark.django_db
def test_bracket_match_may_have_no_teams():
    event, flight, _, _ = _flight_and_teams()
    match = Match.objects.create(
        flight=flight, week=event.weeks.get(), round_no=5, court_no=1,
        stage=Match.Stage.BRACKET, bracket_round=1, bracket_slot=0,
    )
    assert match.team_a is None and match.team_b is None
    assert match.is_bracket and not match.has_teams


@pytest.mark.django_db
def test_pool_match_needs_both_teams():
    event, flight, a, _ = _flight_and_teams()
    with pytest.raises(IntegrityError), transaction.atomic():
        Match.objects.create(
            flight=flight, week=event.weeks.get(), round_no=1, court_no=1,
            stage=Match.Stage.POOL, team_a=a, team_b=None,
        )


@pytest.mark.django_db
def test_league_defaults():
    event = make_event()
    flight = add_flight(event)
    a, b = add_team(flight, "A"), add_team(flight, "B")
    match = Match.objects.create(
        flight=flight, week=event.weeks.first(), round_no=1, court_no=1, team_a=a, team_b=b
    )
    assert event.tournament_format == ""
    assert event.third_place is False
    assert flight.advance_per_pool == 4
    assert match.stage == Match.Stage.POOL and match.has_teams and not match.is_bracket


@pytest.mark.django_db
def test_tournament_factory():
    event = make_tournament(fmt="bracket", third_place=True)
    assert event.type == Event.Type.TOURNAMENT
    assert event.tournament_format == Event.Format.BRACKET
    assert event.third_place is True
    assert event.weeks.count() == 1


@pytest.mark.django_db
def test_deleting_matches_with_next_links():
    event, flight, _, _ = _flight_and_teams()
    week = event.weeks.get()
    final = Match.objects.create(
        flight=flight, week=week, round_no=6, court_no=1, stage="bracket",
        bracket_round=2, bracket_slot=0,
    )
    Match.objects.create(
        flight=flight, week=week, round_no=5, court_no=1, stage="bracket",
        bracket_round=1, bracket_slot=0, next_match=final, next_side="a",
    )
    Match.objects.filter(flight=flight).delete()
    assert not Match.objects.exists()


@pytest.mark.django_db
def test_pool_name_unique_per_flight():
    _, flight, _, _ = _flight_and_teams()
    add_pool(flight, "A", 0)
    with pytest.raises(IntegrityError), transaction.atomic():
        Pool.objects.create(flight=flight, name="A", order=1)


@pytest.mark.django_db
def test_team_pool_and_seed():
    _, flight, a, _ = _flight_and_teams()
    pool = add_pool(flight, "A", 0)
    a.pool, a.seed = pool, 1
    a.save()
    assert list(pool.teams.all()) == [a]
    assert list(flight.pools.all()) == [pool]
