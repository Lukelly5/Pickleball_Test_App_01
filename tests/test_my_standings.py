import pytest

from accounts.models import User
from league.models import Event
from tests.factories import add_flight, add_team, admin_of, make_event

pytestmark = pytest.mark.django_db

EMPTY = "not on any teams yet."


def published(name="Spring Tuesday League"):
    return make_event(name=name, status=Event.Status.PUBLISHED)


def player_user(org, players):
    user = User.objects.create_user("p@example.com", "pw", organization=org)
    players[0].user = user
    players[0].save()
    return user


def join(client, event_flights):
    """event_flights: list of flights; one team per flight with a shared linked player."""
    org = event_flights[0].event.organization
    first = add_team(event_flights[0], "T0")
    user = player_user(org, [first.members.first().player])
    player = first.members.first().player
    for i, flight in enumerate(event_flights[1:], 1):
        add_team(flight, f"T{i}", players=[player])
    client.force_login(user)
    return user


def test_none(client):
    event = published()
    user = User.objects.create_user("n@example.com", "pw", organization=event.organization)
    client.force_login(user)
    response = client.get("/me/standings/")
    assert response.status_code == 200
    assert EMPTY in response.content.decode()


def test_admin_without_player(client):
    event = published()
    client.force_login(admin_of(event.organization))
    response = client.get("/me/standings/")
    assert response.status_code == 200
    assert EMPTY in response.content.decode()


def test_one_event_one_team(client):
    event = published()
    flight = add_flight(event)
    join(client, [flight])
    response = client.get("/me/standings/")
    assert response.status_code == 302
    assert response["Location"] == f"/events/{event.pk}/standings/?flight={flight.pk}"


def test_one_event_two_teams(client):
    event = published()
    join(client, [add_flight(event, format="mens"), add_flight(event, format="mixed")])
    response = client.get("/me/standings/")
    assert response.status_code == 302
    assert response["Location"] == f"/events/{event.pk}/standings/"


def test_several_events_list(client):
    first, second = published("Alpha League"), published("Beta League")
    join(client, [add_flight(first), add_flight(second, format="womens")])
    response = client.get("/me/standings/")
    assert response.status_code == 200
    html = response.content.decode()
    assert "Alpha League" in html and "Beta League" in html
    assert f'href="/events/{first.pk}/standings/"' in html
    assert f'href="/events/{second.pk}/standings/"' in html
    assert html.index("Alpha League") < html.index("Beta League")


def test_draft_events_excluded(client):
    event = make_event()  # draft
    join(client, [add_flight(event)])
    assert EMPTY in client.get("/me/standings/").content.decode()


def test_completed_events_count(client):
    event = make_event(status=Event.Status.COMPLETED)
    join(client, [add_flight(event)])
    assert client.get("/me/standings/").status_code == 302


def test_nav_shows_standings_tab(client):
    event = published()
    join(client, [add_flight(event)])
    html = client.get("/me/").content.decode()
    assert 'href="/me/standings/"' in html


def test_login_required(client):
    response = client.get("/me/standings/")
    assert response.status_code == 302
    assert response["Location"].startswith("/login/")
