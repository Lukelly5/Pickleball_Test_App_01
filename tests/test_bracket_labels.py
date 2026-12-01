"""Slice 9, Task 7: source labels for undecided bracket sides on every match screen."""

import re
from datetime import date

import pytest

from league.bracket_labels import side_label, source_label, stage_name
from league.models import Event, Match
from league.my_games import next_up_for
from league.scheduling import generate_event
from tests.factories import admin_of
from tests.test_bracket_generate import tournament, w1

pytestmark = pytest.mark.django_db


def text(response) -> str:
    return re.sub(r"\s+", " ", response.content.decode())


@pytest.mark.parametrize(
    "source, rounds, label",
    [
        ("seed:3", 3, "Seed 3"),
        ("pool:A:1", 2, "Pool A #1"),
        ("winner:R2S1", 3, "Winner SF2"),
        ("loser:R2S0", 3, "Loser SF1"),
        ("winner:R1S3", 3, "Winner QF4"),
        ("", 3, "Bye"),
    ],
)
def test_source_label(source, rounds, label):
    assert source_label(source, rounds) == label


def generated_w1():
    event, flight = w1()
    generate_event(event)
    return event, flight, {m.bracket_key: m for m in Match.objects.filter(flight=flight, stage="bracket")}


def test_side_label_and_stage_name():
    event, flight, bracket = generated_w1()
    assert side_label(bracket["R1S0"], "a") == "Pool A #1"
    assert side_label(bracket["R2S0"], "b") == "Winner SF2"
    assert side_label(bracket["TP"], "a") == "Loser SF1"
    assert stage_name(bracket["R1S0"]) == "Semifinal"
    assert stage_name(bracket["R2S0"]) == "Final"
    assert stage_name(bracket["TP"]) == "Third place"
    pool = Match.objects.filter(flight=flight, stage="pool").first()
    assert stage_name(pool) == "" and side_label(pool, "a") == pool.team_a.name


def published(event):
    Event.objects.filter(pk=event.pk).update(status=Event.Status.PUBLISHED)


def test_schedule_card_shows_source_label_for_empty_side(client):
    event, flight, bracket = generated_w1()
    published(event)
    client.force_login(admin_of(event.organization))
    page = text(client.get(f"/events/{event.pk}/schedule/"))
    assert "Pool A #1" in page and "Semifinal" in page and "Winner SF1" in page
    assert "text-muted-foreground" in page


def test_preview_tile_renders_empty_side(client):
    event, flight, bracket = generated_w1()
    client.force_login(admin_of(event.organization))
    response = client.get(f"/events/{event.pk}/preview/")
    page = text(response)
    assert response.status_code == 200
    assert "Pool B #2" in page and "Winner SF1" in page
    assert f'data-team="t{bracket["R2S0"].pk}a"' in page


def test_my_games_opponent_tbd():
    event, flight = tournament(6, fmt="bracket")
    generate_event(event)
    published(event)
    top = flight.teams.get(seed=1)
    semi = Match.objects.get(flight=flight, team_a=top)
    semi.week.date = date(2030, 1, 1)
    semi.week.save()
    # Seed 1 waits in a semifinal; its earlier matches are none (bye).
    up = next_up_for([top], date(2029, 12, 31))
    assert up.opponent.startswith("TBD (Winner ")
    assert up.opponent == f"TBD ({side_label(semi, 'b')})"


def test_tonight_renders_bracket_matches(client):
    event, flight, bracket = generated_w1()
    published(event)
    week = event.weeks.get()
    client.force_login(admin_of(event.organization))
    response = client.get(f"/events/{event.pk}/schedule/?view=tonight&week={week.number}")
    assert response.status_code == 200
