import re

import pytest
from django.core.management import call_command
from django.utils import timezone

from league.models import Event, Match, Team
from league.standings import standings

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def debug_on(settings):
    settings.DEBUG = True  # seed_demo refuses to run with DEBUG off


def score_links(html):
    """(match pk, score URL) for every card with a score link, in page order."""
    return [(int(pk), url) for url, pk in re.findall(r'href="(/events/\d+/matches/(\d+)/score/)"', html)]


def rows(event):
    """{team id: Row} across every flight, computed for today."""
    return {
        r.team_id: r
        for table in standings(event, "", None, frozenset(), timezone.localdate())
        for r in table.rows
    }


def test_standings_walkthrough(client):
    call_command("seed_demo", "--tonight")
    league = Event.objects.get(name="Spring Tuesday League")
    base = f"/events/{league.pk}"

    # Admin: nothing scored yet.
    assert client.login(username="admin@example.com", password="pickleball")
    assert "Standings appear after the first score is entered." in client.get(f"{base}/standings/").content.decode()

    # Score two Week 2 matches, in different flights, through the score URLs.
    links = score_links(client.get(f"{base}/schedule/?week=2").content.decode())
    scored, flights_used = [], set()
    for pk, url in links:
        match = Match.objects.get(pk=pk)
        if match.flight_id in flights_used:
            continue
        r = client.post(url, {"g1a": "11", "g1b": "5", "g2a": "11", "g2b": "7"})
        assert r.status_code == 302
        scored.append(Match.objects.get(pk=pk))
        flights_used.add(match.flight_id)
        if len(scored) == 2:
            break
    assert len(scored) == 2 and all(m.status == "final" for m in scored)

    html = client.get(f"{base}/standings/").content.decode()
    assert "after Week 2" in html
    assert "Standings appear after" not in html
    table_rows = rows(league)
    for m in scored:
        flight_tables = [t for t in standings(league, "", None, frozenset(), timezone.localdate()) if t.flight_id == m.flight_id]
        assert flight_tables[0].rows[0].team_id == m.winner_id
        assert table_rows[m.winner_id].w == 1 and table_rows[m.winner_id].pf == 11

    # Withdraw a team with an unscored Week 2 match and a Week 3 match.
    scored_ids = {m.pk for m in scored}
    pick = None
    for m2 in Match.objects.filter(week__number=2).exclude(pk__in=scored_ids).order_by("pk"):
        for team_id, opp_id in ((m2.team_a_id, m2.team_b_id), (m2.team_b_id, m2.team_a_id)):
            m3 = (
                Match.objects.filter(week__number=3, flight_id=m2.flight_id)
                .filter(team_a_id=team_id)
                .first()
                or Match.objects.filter(week__number=3, flight_id=m2.flight_id, team_b_id=team_id).first()
            )
            opp3 = m3 and (m3.team_b_id if m3.team_a_id == team_id else m3.team_a_id)
            in_scored = {s.team_a_id for s in scored} | {s.team_b_id for s in scored}
            wk2_opps = {
                (x.team_b_id if x.team_a_id == team_id else x.team_a_id)
                for x in Match.objects.filter(week__number__lte=2, flight_id=m2.flight_id).exclude(pk__in=scored_ids)
                if team_id in (x.team_a_id, x.team_b_id)
            }
            if m3 and opp_id not in in_scored and opp3 not in wk2_opps:  # Week 3 opponent has no earlier forfeit
                pick = (m2, m3, team_id, opp_id)
                break
        if pick:
            break
    assert pick, "demo seed has no suitable team"
    m2, m3, team_id, opp2_id = pick
    opp3_id = m3.team_b_id if m3.team_a_id == team_id else m3.team_a_id
    before = rows(league)
    teams_url = f"{base}/teams/"
    wurl = f"{teams_url}{team_id}/withdraw/"

    name = Team.objects.get(pk=team_id).name
    remaining = Match.objects.filter(status="scheduled").filter(team_a_id=team_id).count() + Match.objects.filter(
        status="scheduled", team_b_id=team_id
    ).count()
    assert remaining >= 2

    assert "Withdraw" in client.get(teams_url).content.decode()
    r = client.post(wurl)
    box = r.content.decode().replace("&#x27;", "'")
    assert r.status_code == 200
    assert f"Mark {name} withdrawn? Their {remaining} remaining games become forfeit wins for their opponents." in box
    assert Team.objects.get(pk=team_id).withdrawn_at is None

    r = client.post(wurl, {"confirm": "1"}, follow=True)
    page = r.content.decode()
    assert f"{name} withdrawn · {remaining} games forfeited" in page
    assert Team.objects.get(pk=team_id).withdrawn_at is not None

    after = rows(league)
    flight_rows = next(t for t in standings(league, "", None, frozenset(), timezone.localdate()) if t.flight_id == m2.flight_id).rows
    assert flight_rows[-1].team_id == team_id and flight_rows[-1].withdrawn
    standings_html = client.get(f"{base}/standings/").content.decode()
    assert "Withdrawn" in standings_html
    assert after[opp2_id].w == before[opp2_id].w + 1 and after[opp2_id].pf == before[opp2_id].pf
    assert after[opp3_id].gp == before[opp3_id].gp  # Week 3 is still in the future

    week3 = client.get(f"{base}/schedule/?week=3").content.decode()
    card = week3.split(f'data-card="{m3.pk}"')[1].split("</article>")[0]
    assert "Forfeit" in card

    # Player: /me/standings/ sends the two-flight league to its standings page.
    client.logout()
    assert client.login(username="player@example.com", password="pickleball")
    r = client.get("/me/standings/")
    assert r.status_code == 302 and r["Location"] == f"{base}/standings/"
    page = client.get(r["Location"]).content.decode()
    assert "You" in page and "data-you" in page

    # Share link: public, no badges.
    client.logout()
    league.refresh_from_db()
    token = league.share_token
    assert token
    for tab in ("standings", "teams"):
        r = client.get(f"/s/{token}/{tab}/")
        assert r.status_code == 200
        body = r.content.decode()
        assert "data-you" not in body
        assert "Invited" not in body and "Not invited" not in body
