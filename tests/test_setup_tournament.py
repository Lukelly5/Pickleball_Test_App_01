"""Slice 8: the tournament variant of the setup wizard, with the live fit check."""

import re
from datetime import date

import pytest

from accounts.models import Organization
from league.models import Event, Flight, Match
from league.scheduling import generate_event
from tests.factories import add_flight, add_team, admin_of, make_event

pytestmark = pytest.mark.django_db
BASICS = {
    "type": "tournament", "name": "March Madness", "start_date": "2027-03-14", "courts": "4",
    "window_minutes": "60", "game_minutes": "15", "nav": "next",
}


def text(response) -> str:
    return re.sub(r"\s+", " ", response.content.decode())


@pytest.fixture
def admin(client):
    user = admin_of(Organization.objects.get_or_create(name="Waco Regional")[0])
    client.force_login(user)
    return user


def tournament(teams=8, courts=4, window=60, game=15, flights=1):
    event = make_event(
        "March Madness", weeks=1, courts=courts, type=Event.Type.TOURNAMENT,
        window_minutes=window, game_minutes=game,
    )
    made = []
    for i, fmt in enumerate(["mens", "womens", "mixed"][:flights]):
        flight = add_flight(event, format=fmt, games=())
        flight.games_plan = ""
        flight.save()
        for n in range(teams):
            add_team(flight, f"T{i}{n}")
        made.append(flight)
    from league.setup import refresh_grids
    refresh_grids(event)
    return event, made


def test_create_tournament(client, admin):
    page = text(client.get("/events/new/?type=tournament"))
    assert "Create tournament" in page and "Time window" in page and "Game length" in page
    assert 'name="weeks"' not in page
    response = client.post("/events/new/", BASICS)
    event = Event.objects.get(name="March Madness")
    assert response.url == f"/events/{event.pk}/setup/scoring/"
    assert (event.type, event.window_minutes, event.game_minutes, event.courts) == ("tournament", 60, 15, 4)
    assert [w.date for w in event.weeks.all()] == [date(2027, 3, 14)]


def test_league_create_unchanged(client, admin):
    page = text(client.get("/events/new/"))
    assert "Create league" in page and 'name="weeks"' in page and "Time window" not in page


def test_basics_validation(client, admin):
    response = client.post("/events/new/", {**BASICS, "window_minutes": "5"})
    assert response.status_code == 200 and not Event.objects.exists()


def test_game_length_defaults_to_15(client, admin):
    assert 'value="15"' in text(client.get("/events/new/?type=tournament"))
    client.post("/events/new/", {**BASICS, "game_minutes": ""})
    assert Event.objects.get().game_minutes == 15


def test_type_is_fixed_after_create(client, admin):
    event, _ = tournament()
    client.post(f"/events/{event.pk}/setup/basics/", {**BASICS, "type": "league", "start_date": "2027-04-01"})
    event.refresh_from_db()
    assert event.type == "tournament"
    assert [w.date for w in event.weeks.all()] == [date(2027, 4, 1)]


def test_edit_title_and_settings_wording(client, admin):
    event, _ = tournament()
    assert "Edit tournament · March Madness" in text(client.get(f"/events/{event.pk}/setup/basics/"))


def test_my_events_create_buttons(client, admin):
    make_event()
    page = text(client.get("/events/"))
    assert "Create league" in page and "/events/new/?type=tournament" in page


def test_draft_tournament_links_to_setup(client, admin):
    event, _ = tournament()
    assert f"/events/{event.pk}/setup/" in text(client.get("/events/"))


def test_games_default_is_full_round_robin(client, admin):
    event, (flight,) = tournament(teams=8)
    page = text(client.get(f"/events/{event.pk}/setup/games/"))
    assert "Games per team" in page and "Full round robin: 7" in page
    assert f'name="f{flight.pk}-games"' in page and 'value="7"' in page
    assert "Wk1" not in page


def test_games_custom_value_saved(client, admin):
    event, (flight,) = tournament(teams=8)
    client.post(f"/events/{event.pk}/setup/games/", {f"f{flight.pk}-games": "4", "nav": "stay"})
    flight.refresh_from_db()
    assert (flight.games_plan, flight.games_per_team_by_week) == ("custom", [4])
    client.post(f"/events/{event.pk}/setup/games/", {f"f{flight.pk}-games": "7", "nav": "stay"})
    flight.refresh_from_db()
    assert (flight.games_plan, flight.games_per_team_by_week) == ("once", [7])


def test_games_value_out_of_range(client, admin):
    event, (flight,) = tournament(teams=8)
    response = client.post(f"/events/{event.pk}/setup/games/", {f"f{flight.pk}-games": "0", "nav": "stay"})
    flight.refresh_from_db()
    assert response.status_code == 200 and flight.games_per_team_by_week == [7]


def test_round_robin_follows_team_count(client, admin):
    event, (flight,) = tournament(teams=4)
    add_team(flight, "Late")
    from league.setup import refresh_grids
    refresh_grids(event)
    flight.refresh_from_db()
    assert flight.games_per_team_by_week == [5]


def test_fit_check_does_not_fit_t3(client, admin):
    event, (flight,) = tournament(teams=8, courts=4, window=60)
    page = text(client.get(f"/events/{event.pk}/setup/games/"))
    # 28 pool games + semifinals and final (top 4 advance by default)
    assert "31 games need 9 rounds on 4 courts (~2h 15m). Your 60-minute window fits 4 rounds." in page
    assert "lower games per team to 2" in page


def test_fit_check_live_preview_fits(client, admin):
    event, (flight,) = tournament(teams=8, courts=4, window=90)
    page = text(client.post(f"/events/{event.pk}/setup/games/preview/", {f"f{flight.pk}-games": "4"}))
    assert "19 games · 6 rounds on 4 courts · about 1h 30m. Fits your 90-minute window." in page


def test_fit_check_waits_for_ready_flights(client, admin):
    event, (flight,) = tournament(teams=8)
    add_flight(event, format="mixed", games=())
    page = text(client.get(f"/events/{event.pk}/setup/games/"))
    assert "The fit check runs once every flight is ready." in page


def test_fit_check_treats_missing_game_length_as_15(client, admin):
    event, _ = tournament(teams=8, courts=4, window=60)
    Event.objects.filter(pk=event.pk).update(game_minutes=None)
    page = text(client.get(f"/events/{event.pk}/setup/games/"))
    assert "(~2h 15m)" in page


def test_generate_warns_but_does_not_block(client, admin):
    event, (flight,) = tournament(teams=8, courts=4, window=60)
    response = client.post(f"/events/{event.pk}/setup/games/generate/", {f"f{flight.pk}-games": "7"}, follow=True)
    page = text(response)
    assert Match.objects.filter(flight=flight).count() == 31
    assert "Schedule drafted · 31 games · 9 rounds (about 2h 15m)" in page
    assert "Your 60-minute window fits 4 rounds." in page


def test_generate_that_fits_has_no_warning(client, admin):
    event, (flight,) = tournament(teams=8, courts=4, window=150)
    page = text(client.post(f"/events/{event.pk}/setup/games/generate/", {f"f{flight.pk}-games": "7"}, follow=True))
    assert "Schedule drafted · 31 games · 9 rounds (about 2h 15m)" in page
    assert "window fits" not in page


def test_published_tournament_lock_wording(client, admin):
    event, _ = tournament(teams=4)
    generate_event(event)
    Event.objects.filter(pk=event.pk).update(status=Event.Status.PUBLISHED)
    page = text(client.get(f"/events/{event.pk}/setup/basics/"))
    assert "This tournament is published" in page


def test_downstream_pages_drop_week_wording(client, admin):
    event, (flight,) = tournament(teams=4, window=120)
    generate_event(event)
    preview = text(client.get(f"/events/{event.pk}/preview/"))
    assert 'aria-label="Weeks"' not in preview and "Fairness · Week" not in preview
    Event.objects.filter(pk=event.pk).update(status=Event.Status.PUBLISHED)
    schedule = text(client.get(f"/events/{event.pk}/schedule/"))
    assert 'aria-label="Weeks"' not in schedule
    assert "Edit tournament" in text(client.get(f"/events/{event.pk}/settings/"))
    match = Match.objects.filter(flight=flight).first()
    sheet = text(client.get(f"/events/{event.pk}/matches/{match.pk}/score/"))
    assert "Wk 1" not in sheet and f"R{match.round_no} · Court {match.court_no}" in sheet


def test_preview_regenerate_toast_counts_rounds(client, admin):
    event, (flight,) = tournament(teams=4, window=120)
    generate_event(event)
    page = text(client.post(f"/events/{event.pk}/preview/regenerate/", {"confirm": "1"}, follow=True))
    assert "Schedule regenerated · 9 games · 5 rounds" in page  # 6 pool + semis and final
