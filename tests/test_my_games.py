from datetime import date, timedelta

import pytest
from django.utils import timezone

from accounts.models import Organization, User
from league.models import Event, Match, TeamMember, Week
from league.my_games import my_games_page
from league.scheduling import generate_event
from league.standings import standings
from tests.factories import add_flight, add_team, make_event, score

pytestmark = pytest.mark.django_db

TODAY = date(2027, 3, 10)


def _event(name, start, status=Event.Status.PUBLISHED, teams=("A", "B"), weeks=2):
    """One-flight event whose weeks are dated start, start+7, ..."""
    event = make_event(name=name, weeks=weeks)
    event.start_date = start
    event.save()
    event.set_week_count(weeks)  # re-dates the weeks from the new start
    flight = add_flight(event, games=(1,) * weeks)
    made = [add_team(flight, f"{name[:3]} {t}") for t in teams]
    generate_event(event)
    Event.objects.filter(pk=event.pk).update(status=status)
    return event, flight, made


def _me(team, email="me@example.com"):
    player = team.players.first()
    player.email = email
    player.save()
    return player


def _join(team, player):
    TeamMember.objects.create(team=team, player=player)


def _login(client, org, email="me@example.com", **fields):
    user = User.objects.create_user(email, "pw", organization=org, **fields)
    client.force_login(user)
    return user


def _my_match(flight, week_no, team):
    return Match.objects.filter(flight=flight, week__number=week_no).filter(
        team_a=team
    ).first() or Match.objects.get(flight=flight, week__number=week_no, team_b=team)


def _finalize(match):
    score(match, 11, 4)
    match.status = Match.Status.FINAL
    match.winner = match.team_a
    match.save()


def test_next_up_earliest_upcoming():
    e1, f1, (a1, _) = _event("Alpha League", date(2027, 3, 17))
    e2, f2, (a2, _) = _event("Beta League", date(2027, 3, 12))
    player = _me(a1)
    _join(a2, player)
    next_up, teams = my_games_page(player, e1.organization_id, TODAY)
    match = _my_match(f2, 1, a2)
    opponent = match.team_b if match.team_a_id == a2.pk else match.team_a
    assert (next_up.event_name, next_up.week_no, next_up.day) == ("Beta League", 1, date(2027, 3, 12))
    assert (next_up.round_no, next_up.court_no) == (match.round_no, match.court_no)
    assert next_up.flight_name == f2.name and next_up.opponent == opponent.name
    assert next_up.tonight is False
    assert next_up.url == f"/events/{e2.pk}/schedule/?week=1&flight={f2.pk}"
    assert len(teams) == 2


def test_next_up_tonight(client):
    today = timezone.localdate()
    e, f, (a, _) = _event("Alpha League", today)
    _me(a)
    next_up, _ = my_games_page(a.players.first(), e.organization_id, today)
    assert next_up.tonight is True
    _login(client, e.organization)
    assert "Tonight" in client.get("/me/").content.decode()
    later = today + timedelta(days=3)
    for week in e.weeks.all():
        week.date = later + timedelta(days=7 * (week.number - 1))
        week.save()
    html = client.get("/me/").content.decode()
    assert "Tonight" not in html
    assert later.strftime("%a") in html and f"{later.day} {later.strftime('%b')}" in html


def test_next_up_skips_played_and_cancelled():
    e, f, (a, _) = _event("Alpha League", TODAY, weeks=3)
    player = _me(a)
    w1, w2, w3 = e.weeks.order_by("number")
    w1.date, w1.status = TODAY - timedelta(days=1), Week.Status.CANCELLED
    w2.date, w3.date = TODAY, TODAY + timedelta(days=7)
    for week in (w1, w2, w3):
        week.save()
    _finalize(_my_match(f, 2, a))
    # Cancelled week 1 is earlier; played week 2 is today: neither is playable.
    next_up, _ = my_games_page(player, e.organization_id, TODAY)
    assert next_up.week_no == 3


def test_next_up_skips_withdrawn_draft_completed(client):
    ew, fw, (aw, _) = _event("Wd League", TODAY)
    ed, fd, (ad, _) = _event("Dr League", TODAY, status=Event.Status.DRAFT)
    ec, fc, (ac, _) = _event("Co League", TODAY, status=Event.Status.COMPLETED)
    player = _me(aw)
    _join(ad, player)
    _join(ac, player)
    aw.withdrawn_at = timezone.now()
    aw.save()
    next_up, _ = my_games_page(player, ew.organization_id, TODAY)
    assert next_up is None
    _login(client, ew.organization)
    assert "No games scheduled." in client.get("/me/").content.decode()


def test_records_match_standings():
    e, f, (a, *_rest) = _event("Alpha League", TODAY, teams=("A", "B", "C", "D"), weeks=3)
    player = _me(a)
    for match in Match.objects.filter(flight=f, week__number__lte=2):
        _finalize(match)
    _, teams = my_games_page(player, e.organization_id, TODAY)
    row = next(r for r in standings(e, "", None, frozenset(), TODAY)[0].rows if r.team_id == a.pk)
    assert row.w + row.l > 0
    assert teams[0].record == f"{row.w}–{row.l}"


def test_team_order_and_flags(client):
    old, fo, (ao, _) = _event("Old League", date(2026, 9, 1), status=Event.Status.COMPLETED)
    cur1, f1, (a1, _) = _event("Cur One", date(2027, 1, 5))
    cur2, f2, (a2, _) = _event("Cur Two", date(2027, 3, 2))
    player = _me(a1)
    _join(a2, player)
    _join(ao, player)
    a2.withdrawn_at = timezone.now()
    a2.save()
    _, teams = my_games_page(player, cur1.organization_id, TODAY)
    assert [t.event_name for t in teams] == ["Cur Two", "Cur One", "Old League"]
    assert [t.completed for t in teams] == [False, False, True]
    assert [t.withdrawn for t in teams] == [True, False, False]
    assert teams[0].schedule_url == f"/events/{cur2.pk}/schedule/?flight={f2.pk}"
    assert teams[0].standings_url == f"/events/{cur2.pk}/standings/?flight={f2.pk}"
    _login(client, cur1.organization)
    html = client.get("/me/").content.decode()
    assert html.count('data-status="withdrawn"') == 1
    assert f"/events/{cur2.pk}/standings/?flight={f2.pk}" in html


def test_drafts_hidden_and_other_org_hidden():
    draft, fd, (ad, _) = _event("Dr League", TODAY, status=Event.Status.DRAFT)
    other_org = Organization.objects.create(name="Other")
    other = make_event(name="Elsewhere", weeks=1)
    Event.objects.filter(pk=other.pk).update(organization=other_org, status=Event.Status.PUBLISHED)
    other.refresh_from_db()
    fo = add_flight(other, games=(1,))
    ao = add_team(fo, "Zed A")
    add_team(fo, "Zed B")
    player = _me(ad)
    _join(ao, player)
    next_up, teams = my_games_page(player, draft.organization_id, TODAY)
    assert next_up is None and teams == []


def test_empty_state(client):
    org = Organization.objects.create(name="Waco Regional")
    _login(client, org)
    html = client.get("/me/").content.decode()
    assert "You're not on any teams yet." in html
    assert "Next up" not in html and "No games scheduled." not in html
    assert my_games_page(None, org.pk, TODAY) == (None, [])


def test_admin_player_sees_page(client):
    e, f, (a, _) = _event("Alpha League", timezone.localdate() + timedelta(days=2))
    _me(a, "boss@example.com")
    _login(client, e.organization, "boss@example.com", is_admin=True)
    response = client.get("/me/")
    assert response.status_code == 200
    assert "Alp A" in response.content.decode()
