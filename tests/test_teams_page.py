from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from accounts.models import Organization, User
from league.models import Event, GameScore, Invite, Match, Player, Team
from accounts.people import account_statuses
from tests.factories import add_flight, add_player, add_team, admin_of, make_event

pytestmark = pytest.mark.django_db

@pytest.fixture
def league():
    event = make_event(weeks=4, courts=3, status=Event.Status.PUBLISHED)
    f1 = add_flight(event, level="intermediate", games=(2, 2, 2, 2))
    kings = add_team(f1, "Kings")
    smash = add_team(f1, "Smashers")
    dink = add_team(f1, "Dinkers")
    m = Match.objects.create(
        flight=f1, week=event.weeks.get(number=1), round_no=1, court_no=1, team_a=kings, team_b=smash
    )
    GameScore.objects.create(match=m, game_no=1, points_a=11, points_b=7)
    GameScore.objects.create(match=m, game_no=2, points_a=11, points_b=9)
    m.winner, m.status = kings, Match.Status.FINAL
    m.save()
    for n, (a, b) in enumerate(((kings, dink), (dink, smash)), start=2):
        Match.objects.create(
            flight=f1, week=event.weeks.get(number=n), round_no=1, court_no=1, team_a=a, team_b=b
        )
    event.ensure_share_token()
    return event


@pytest.fixture
def client(league):
    c = Client()
    c.force_login(admin_of(league.organization))
    return c


def url(event, query=""):
    return f"/events/{event.pk}/teams/{query}"


def kings(event):
    return Team.objects.get(flight__division__event=event, name="Kings")


def wurl(team):
    return f"/events/{team.flight.division.event_id}/teams/{team.pk}/withdraw/"


def test_account_status():
    event = make_event()
    org = event.organization
    now = timezone.now()
    user = User.objects.create_user("u@example.com", "pw", organization=org)
    linked = Player.objects.create(organization=org, name="L", user=user)
    other = add_player(org, "O", "o@example.com")
    assert account_statuses([linked, other], now) == {linked.pk: "active", other.pk: "not_invited"}
    Invite.objects.create(organization=org, email="o@example.com", role="player")
    assert account_statuses([linked, other], now)[other.pk] == "invited"


def _status(html, player_name):
    items = [x.split("</li>")[0] for x in html.split("<li")[1:]]
    line = [x for x in items if player_name in x][0]
    return line.split('data-status="')[1].split('"')[0]


def test_open_invite_rules_via_page(client, league):
    now = timezone.now()
    org = league.organization
    kp = [m.player for m in kings(league).members.order_by("pk")]
    sp = [m.player for m in Team.objects.get(name="Smashers").members.order_by("pk")]
    for player, kwargs in (
        (kp[0], {"expires_at": now + timedelta(days=3)}),
        (kp[1], {"expires_at": now + timedelta(days=3), "accepted_at": now}),
        (sp[0], {"expires_at": now - timedelta(days=1)}),
    ):
        Invite.objects.create(
            organization=org, email=f"{player.pk}@x.com", role="player", player=player, **kwargs
        )
    html = client.get(url(league)).content.decode()
    assert _status(html, kp[0].name) == "invited"
    assert _status(html, kp[1].name) == "not_invited"
    assert _status(html, sp[0].name) == "not_invited"


def test_admin_sees_badges_and_actions(client, league):
    user = User.objects.create_user("k@example.com", "pw", organization=league.organization)
    team = kings(league)
    p1, p2 = [m.player for m in team.members.all()]
    Player.objects.filter(pk=p1.pk).update(user=user)
    Invite.objects.create(
        organization=league.organization, email="b@x.com", role="player", player=p2,
        expires_at=timezone.now() + timedelta(days=3),
    )
    html = client.get(url(league)).content.decode()
    assert "Active" in html and "Invited" in html and "Not invited" in html
    assert f'href="/events/{league.pk}/setup/teams/"' in html
    assert f'action="{wurl(team)}' in html


def test_player_sees_no_badges_or_actions(league):
    user = User.objects.create_user("p@example.com", "pw", organization=league.organization)
    c = Client()
    c.force_login(user)
    html = c.get(url(league)).content.decode()
    assert "Kings" in html
    for text in ("Not invited", "Invited", ">Edit<", "Withdraw", "/withdraw/"):
        assert text not in html


def test_share_page_plain(league):
    r = Client().get(f"/s/{league.share_token}/teams/")
    html = r.content.decode()
    assert r.status_code == 200 and r["X-Robots-Tag"] == "noindex"
    assert "Kings" in html
    assert "Not invited" not in html and "Withdraw" not in html and "<form method=\"post\"" not in html
    assert "data-nav" not in html


def test_record_and_results(client, league):
    html = client.get(url(league)).content.decode()
    assert "1–0" in html and "Wk1" in html
    assert "11–7, 11–9" in html and "vs Smashers" in html
    assert "No results yet." in html  # Dinkers have none
    assert "Results" in html


def test_forfeit_result_shows_f(client, league):
    m = Match.objects.get(week__number=2)
    m.forfeited_by, m.winner, m.status = m.team_b, m.team_a, Match.Status.FINAL
    m.save()
    html = client.get(url(league)).content.decode()
    assert "Wk2" in html
    assert "<span data-forfeit>F</span>" in html
    assert html.count("data-forfeit") == 2  # both teams list the forfeit


def test_team_without_players(client, league):
    from league.models import TeamMember

    TeamMember.objects.filter(team=kings(league)).delete()
    html = client.get(url(league)).content.decode()
    assert "No players named" in html


def test_withdraw_confirm_box(client, league):
    team = kings(league)
    r = client.post(wurl(team), {"division": "intermediate"})
    html = r.content.decode()
    assert r.status_code == 200 and 'role="alert"' in html
    assert "Mark Kings withdrawn?" in html
    assert "Their 1 remaining game becomes a forfeit win for their opponents." in html
    assert "Games already played stay as they are." in html
    assert 'name="division" value="intermediate"' in html
    team.refresh_from_db()
    assert team.withdrawn_at is None


def test_withdraw_lands_on_the_confirm_box(client, league):
    # The page reloads from the top, so the form posts to the card's anchor;
    # otherwise the box is off-screen on a phone.
    team = kings(league)
    html = client.get(url(league)).content.decode()
    assert f'action="{wurl(team)}#team-{team.pk}"' in html
    html = client.post(wurl(team)).content.decode()
    assert f'id="team-{team.pk}"' in html and 'role="alert"' in html


def test_withdraw_ask_refused_when_already_withdrawn(client, league):
    team = kings(league)
    client.post(wurl(team), {"confirm": "1"})
    r = client.post(wurl(team), follow=True)
    html = r.content.decode()
    assert "Kings is already withdrawn." in html and "Mark Kings withdrawn?" not in html


def test_withdraw_ask_refused_when_not_published(client, league):
    Event.objects.filter(pk=league.pk).update(status=Event.Status.COMPLETED)
    team = kings(league)
    html = client.post(wurl(team), follow=True).content.decode()
    assert "This league isn&#x27;t published." in html and "Mark Kings withdrawn?" not in html
    team.refresh_from_db()
    assert team.withdrawn_at is None


def test_withdraw_confirm_copy_zero_and_one(client, league):
    team = kings(league)
    html = client.post(wurl(team)).content.decode()
    assert "1 remaining game becomes a forfeit win for their opponents." in html
    Match.objects.filter(status=Match.Status.SCHEDULED).delete()
    html = client.post(wurl(team)).content.decode()
    assert "They have no games left to play." in html


def test_withdraw_confirm_copy_plural(client, league):
    team = kings(league)
    Match.objects.filter(week__number=3).update(team_a=team)
    Match.objects.filter(week__number=3).update(team_b=Team.objects.get(name="Smashers"))
    html = client.post(wurl(team)).content.decode()
    assert "Their 2 remaining games become forfeit wins for their opponents." in html


def test_withdraw_confirmed(client, league):
    team = kings(league)
    r = client.post(wurl(team), {"confirm": "1", "division": "intermediate"})
    assert r.status_code == 302 and r["Location"] == url(league, "?division=intermediate")
    html = client.get(r["Location"]).content.decode()
    assert "Kings withdrawn · 1 game forfeited" in html
    assert "Withdrawn" in html
    assert f'action="{wurl(team)}' not in html


def test_withdraw_twice(client, league):
    team = kings(league)
    client.post(wurl(team), {"confirm": "1"})
    forfeits = Match.objects.filter(forfeited_by=team).count()
    r = client.post(wurl(team), {"confirm": "1"}, follow=True)
    assert "Kings is already withdrawn." in r.content.decode()
    assert Match.objects.filter(forfeited_by=team).count() == forfeits


def test_withdraw_player_403(league):
    user = User.objects.create_user("p@example.com", "pw", organization=league.organization)
    c = Client()
    c.force_login(user)
    team = kings(league)
    assert c.post(wurl(team), {"confirm": "1"}).status_code == 403
    team.refresh_from_db()
    assert team.withdrawn_at is None


def test_withdraw_other_event_404(client, league):
    other_event = make_event(name="Other", status=Event.Status.PUBLISHED)
    foreign = add_team(add_flight(other_event), "Foreign")
    assert client.post(f"/events/{league.pk}/teams/{foreign.pk}/withdraw/", {"confirm": "1"}).status_code == 404
    org2 = Organization.objects.create(name="Org Two")
    ev2 = make_event(name="Third", status=Event.Status.PUBLISHED)
    Event.objects.filter(pk=ev2.pk).update(organization=org2)
    ev2.refresh_from_db()
    t2 = add_team(add_flight(ev2), "Elsewhere")
    assert client.post(f"/events/{league.pk}/teams/{t2.pk}/withdraw/", {"confirm": "1"}).status_code == 404
    assert client.post(f"/events/{ev2.pk}/teams/{t2.pk}/withdraw/", {"confirm": "1"}).status_code == 404
    foreign.refresh_from_db()
    t2.refresh_from_db()
    assert foreign.withdrawn_at is None and t2.withdrawn_at is None


def test_withdraw_get_405(client, league):
    assert client.get(wurl(kings(league))).status_code == 405


def test_unpublished_withdraw_refused(client, league):
    Event.objects.filter(pk=league.pk).update(status=Event.Status.COMPLETED)
    team = kings(league)
    r = client.post(wurl(team), {"confirm": "1"}, follow=True)
    assert "This league isn&#x27;t published." in r.content.decode()
    team.refresh_from_db()
    assert team.withdrawn_at is None


def test_withdrawn_shows_on_standings_and_schedule(client, league):
    client.post(wurl(kings(league)), {"confirm": "1"})
    html = client.get(f"/events/{league.pk}/standings/").content.decode()
    assert "Withdrawn" in html
    last_row = html.split("<tbody>")[1].split("</tr>")[-2]
    assert "Kings" in last_row
    sched = client.get(f"/events/{league.pk}/schedule/?week=2").content.decode()
    assert "Withdrawn" in sched


def test_htmx_partial(client, league):
    r = client.get(url(league), HTTP_HX_REQUEST="true")
    assert "<html" not in r.content.decode() and "HX-Request" in r["Vary"]
