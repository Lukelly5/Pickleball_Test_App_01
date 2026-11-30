"""Slice 9, Task 10: withdrawals in a bracket, and the admin's Start bracket now."""

from datetime import date

import pytest
from django.utils import timezone

from accounts.models import Organization, User
from league.bracket_fill import start_bracket_now
from league.models import Match
from league.score_edits import ScoreRefused
from league.team_edits import withdraw_team
from tests.factories import admin_of
from tests.test_bracket_fill import finish_pools, names, nodes, play, setup_w1

pytestmark = pytest.mark.django_db
TODAY = date(2030, 1, 1)


def test_withdraw_mid_bracket_opponent_advances():
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    n = nodes(flight)
    assert names(n["R1S0"]) == ("T1", "T3")
    t1 = flight.teams.get(name="T1")
    withdraw_team(event, t1.pk, user, timezone.now())
    n["R1S0"].refresh_from_db()
    assert n["R1S0"].status == Match.Status.FINAL and n["R1S0"].forfeited_by_id == t1.pk
    assert n["R1S0"].winner.name == "T3"
    assert names(n["R2S0"]) == ("T3", None)


def test_withdraw_before_reaching_next_match_walks_over_later():
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    n = nodes(flight)
    play(event, user, n["R1S0"], n["R1S0"].team_a)  # T1 into the final, side a
    t1 = flight.teams.get(name="T1")
    withdraw_team(event, t1.pk, user, timezone.now())
    final = Match.objects.get(pk=n["R2S0"].pk)
    assert final.status == Match.Status.SCHEDULED  # no opponent yet, nothing to forfeit
    n["R1S1"].refresh_from_db()
    play(event, user, n["R1S1"], n["R1S1"].team_a)  # T2 arrives
    final.refresh_from_db()
    assert final.status == Match.Status.FINAL
    assert final.forfeited_by_id == t1.pk and final.winner.name == "T2"


def test_start_bracket_now_cancels_and_fills():
    event, flight, user = setup_w1()
    games = finish_pools(event, flight, user, skip_last=True)
    count = start_bracket_now(flight, user, TODAY)
    assert count == 1
    games[-1].refresh_from_db()
    assert games[-1].status == Match.Status.CANCELLED
    assert names(nodes(flight)["R1S0"]) == ("T1", "T3")


def test_start_bracket_now_refused_when_complete():
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    with pytest.raises(ScoreRefused, match="Pool play is already complete."):
        start_bracket_now(flight, user, TODAY)


def test_start_bracket_now_view(client):
    event, flight, user = setup_w1()
    finish_pools(event, flight, user, skip_last=True)
    client.force_login(user)
    url = f"/events/{event.pk}/bracket/start/{flight.pk}/"
    response = client.post(url)
    assert response.status_code == 302 and "confirm=start" in response.url
    assert names(nodes(flight)["R1S0"]) == (None, None)
    response = client.post(url, {"confirm": "1"})
    assert response.status_code == 302
    assert names(nodes(flight)["R1S0"]) == ("T1", "T3")


def test_start_bracket_now_admin_only(client):
    event, flight, user = setup_w1()
    url = f"/events/{event.pk}/bracket/start/{flight.pk}/"
    player = User.objects.create_user("dana@x.com", "pw", organization=event.organization)
    client.force_login(player)
    assert client.post(url, {"confirm": "1"}).status_code == 403
    other = admin_of(Organization.objects.create(name="Elsewhere"), email="b@example.com")
    client.force_login(other)
    assert client.post(url, {"confirm": "1"}).status_code == 404
    assert client.get(url).status_code == 405
    assert not Match.objects.filter(flight=flight, status=Match.Status.CANCELLED).exists()
