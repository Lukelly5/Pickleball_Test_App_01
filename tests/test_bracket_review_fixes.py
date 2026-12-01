"""Fixes from the whole-branch review of slice 9."""

from datetime import date

import pytest
from django.utils import timezone

from league.bracket_clashes import actual_clashes
from league.models import Flight, Match, Team
from league.score_edits import save_score
from league.standings import standings
from league.team_edits import withdraw_team
from tests.test_bracket_fill import finish_pools, names, nodes, play, raw, setup_w1

pytestmark = pytest.mark.django_db
TODAY = date(2030, 1, 1)


def test_semi_correctable_after_withdrawn_team_auto_forfeits_final():
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    n = nodes(flight)
    play(event, user, n["R1S0"], n["R1S0"].team_a)  # T1 to the final
    withdraw_team(event, flight.teams.get(name="T1").pk, user, timezone.now())
    play(event, user, n["R1S1"], n["R1S1"].team_a)  # T2 arrives; T1 auto-forfeits the final
    final = Match.objects.get(pk=n["R2S0"].pk)
    assert final.status == Match.Status.FINAL and final.winner.name == "T2"
    # SF2 was wrong: T4 really won. The correction must go through.
    save_score(event, n["R1S1"].pk, user, raw(event, False), TODAY)
    final.refresh_from_db()
    assert final.winner.name == "T4" and final.forfeited_by.name == "T1"


def test_pool_scores_still_correctable_after_round_one_withdrawal():
    event, flight, user = setup_w1()
    games = finish_pools(event, flight, user)
    withdraw_team(event, flight.teams.get(name="T3").pk, user, timezone.now())
    n = nodes(flight)
    n["R1S0"].refresh_from_db()
    assert n["R1S0"].forfeited_by.name == "T3"
    m = games[0]
    m.refresh_from_db()
    loser = max((m.team_a, m.team_b), key=lambda t: t.seed)
    play(event, user, m, loser)  # not refused: no bracket game has really been played


def test_third_place_with_both_teams_withdrawn_is_void():
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    n = nodes(flight)
    withdraw_team(event, flight.teams.get(name="T1").pk, user, timezone.now())
    withdraw_team(event, flight.teams.get(name="T2").pk, user, timezone.now())
    tp = Match.objects.get(pk=n["TP"].pk)
    assert names(tp) == ("T1", "T2")
    assert tp.status == Match.Status.VOID


def test_legacy_tournament_without_pools_keeps_its_table():
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    Team.objects.filter(flight=flight).update(pool=None)
    Flight.objects.get(pk=flight.pk).pools.all().delete()
    tables = standings(event, "", None, frozenset(), TODAY)
    assert len(tables) == 1 and len(tables[0].rows) == 8 and tables[0].pool == ""


def test_clash_warning_gone_once_both_games_played():
    from tests.test_bracket_clashes import _clashing_published
    event, flights, rnd = _clashing_published()
    assert actual_clashes(event)
    Match.objects.filter(flight__in=flights, round_no=rnd, stage="bracket").update(status=Match.Status.FINAL)
    assert actual_clashes(event) == []


def test_my_games_hides_record_for_straight_bracket():
    from league.my_games import my_games_page
    from tests.test_bracket_generate import tournament
    from league.scheduling import generate_event
    from league.models import Event
    event, flight = tournament(6, fmt="bracket")
    generate_event(event)
    Event.objects.filter(pk=event.pk).update(status=Event.Status.PUBLISHED)
    player = flight.teams.get(seed=1).members.first().player
    _, teams = my_games_page(player, event.organization_id, TODAY)
    card = next(t for t in teams if t.event_name == event.name)
    assert card.record == ""
