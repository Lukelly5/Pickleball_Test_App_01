"""Slice 9, Task 11: the Bracket tab."""

import re

import pytest

from league.bracket_page import CARD_H, PAD, build_bracket_page
from league.models import Event
from league.scheduling import generate_event
from tests.factories import add_flight, add_team, admin_of, make_event
from tests.test_bracket_fill import finish_pools, nodes, play, setup_w1
from tests.test_bracket_generate import tournament, w1

pytestmark = pytest.mark.django_db


def text(response) -> str:
    return re.sub(r"\s+", " ", response.content.decode()).replace("&#x27;", "'")


def test_tab_only_for_tournaments(client):
    league = make_event("Tuesday", weeks=1)
    flight = add_flight(league, games=(1,))
    add_team(flight, "A")
    add_team(flight, "B")
    generate_event(league)
    Event.objects.filter(pk=league.pk).update(status=Event.Status.PUBLISHED)
    client.force_login(admin_of(league.organization))
    page = text(client.get(f"/events/{league.pk}/schedule/"))
    assert ">Bracket<" not in page
    assert client.get(f"/events/{league.pk}/bracket/").status_code == 404


def test_tournament_tab_order(client):
    event, flight, user = setup_w1()
    client.force_login(user)
    page = text(client.get(f"/events/{event.pk}/schedule/"))
    order = [page.index(f">{t}<") for t in ("Schedule", "Bracket", "Standings", "Teams")]
    assert order == sorted(order)


def test_w1_bracket_columns(client):
    event, flight, user = setup_w1()
    client.force_login(user)
    page = text(client.get(f"/events/{event.pk}/bracket/"))
    assert "Semifinal" in page and "Final" in page and "Third place" in page
    assert "Pool A #1" in page and "Loser SF1" in page


def test_card_centered_between_feeders():
    event, flight = tournament(8, fmt="bracket")
    generate_event(event)
    page = build_bracket_page(event, flight, frozenset(), admin=False)
    cards = {c.match_id: c for col in page.columns for c in col.cards}
    n = nodes(flight)
    top = {k: cards[m.pk].top for k, m in n.items()}
    assert top["R2S0"] == (top["R1S0"] + top["R1S1"]) // 2
    assert top["R3S0"] == (top["R2S0"] + top["R2S1"]) // 2
    assert top["R1S1"] - top["R1S0"] > CARD_H
    assert [c.name for c in page.columns] == ["Quarterfinal", "Semifinal", "Final"]
    assert len(page.connectors) == 3


def test_bye_seed_card_uses_absent_slot_centre():
    event, flight = tournament(6, fmt="bracket")
    generate_event(event)
    page = build_bracket_page(event, flight, frozenset(), admin=False)
    cards = {c.match_id: c for col in page.columns for c in col.cards}
    n = nodes(flight)
    # R1S0 is a bye (absent); R2S0 sits midway between slot 0 and R1S1.
    assert "R1S0" not in n
    assert cards[n["R2S0"].pk].top == (PAD + cards[n["R1S1"].pk].top) // 2


def test_scores_and_winner_marker_rendered(client):
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    n = nodes(flight)
    play(event, user, n["R1S0"], n["R1S0"].team_a)
    client.force_login(user)
    page = text(client.get(f"/events/{event.pk}/bracket/"))
    assert "11-5" in page and "data-winner" in page and "Final" in page
    card = build_bracket_page(event, flight, frozenset(), admin=True)
    semi = next(c for col in card.columns for c in col.cards if c.match_id == n["R1S0"].pk)
    assert semi.chip == "Final"
    assert [r.winner for r in semi.rows] == [True, False] and semi.rows[1].dim


def test_champion_line_after_final(client):
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    n = nodes(flight)
    play(event, user, n["R1S0"], n["R1S0"].team_a)
    n["R1S1"].refresh_from_db()
    play(event, user, n["R1S1"], n["R1S1"].team_a)
    n["R2S0"].refresh_from_db()
    play(event, user, n["R2S0"], n["R2S0"].team_a)
    client.force_login(user)
    assert "Champion: T1" in text(client.get(f"/events/{event.pk}/bracket/"))


def test_share_link_bracket_no_login(client):
    event, flight, user = setup_w1()
    event.refresh_from_db()
    response = client.get(f"/s/{event.share_token or _token(event)}/bracket/")
    assert response.status_code == 200 and "Semifinal" in text(response)


def _token(event):
    from league.models import new_token
    token = new_token()
    Event.objects.filter(pk=event.pk).update(share_token=token)
    return token


def test_empty_before_generate(client):
    event, flight = w1()
    Event.objects.filter(pk=event.pk).update(status=Event.Status.PUBLISHED)
    client.force_login(admin_of(event.organization))
    page = text(client.get(f"/events/{event.pk}/bracket/"))
    assert "The bracket appears once the schedule is generated." in page


def test_start_button_admin_only_during_pool_play(client):
    event, flight, user = setup_w1()
    client.force_login(user)
    url = f"/events/{event.pk}/bracket/start/{flight.pk}/"
    assert url in text(client.get(f"/events/{event.pk}/bracket/"))
    assert build_bracket_page(event, flight, frozenset(), admin=False).can_start is False
    finish_pools(event, flight, user)
    assert url not in text(client.get(f"/events/{event.pk}/bracket/"))


def test_start_confirm_copy(client):
    event, flight, user = setup_w1()
    client.force_login(user)
    response = client.post(f"/events/{event.pk}/bracket/start/{flight.pk}/", follow=True)
    page = text(response)
    assert f"Start the {flight.name} bracket now? Unplayed pool games will be cancelled." in page
    assert 'name="confirm" value="1"' in page


def test_player_sees_own_team_highlighted(client):
    from accounts.models import User
    from league.models import Player
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    t1 = flight.teams.get(name="T1")
    member = User.objects.create_user("t1@x.com", "pw", organization=event.organization)
    player = Player.objects.filter(teams=t1).first()
    player.user = member
    player.save()
    client.force_login(member)
    page = text(client.get(f"/events/{event.pk}/bracket/"))
    assert "data-you" in page


def test_draft_hidden_from_players(client):
    from accounts.models import User
    event, flight = w1()
    generate_event(event)
    member = User.objects.create_user("p@x.com", "pw", organization=event.organization)
    client.force_login(member)
    assert client.get(f"/events/{event.pk}/bracket/").status_code == 404
