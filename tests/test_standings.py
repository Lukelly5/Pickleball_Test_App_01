from datetime import date, datetime, timezone

import pytest

from league.models import GameScore, Match, Team, Week
from league.standings import Result, has_scores, standings, team_results
from tests.factories import add_flight, add_team, make_event

pytestmark = pytest.mark.django_db

TODAY = date(2027, 3, 9)  # Week 2
LATER = date(2027, 4, 1)  # after every week
NOW = datetime(2027, 3, 1, tzinfo=timezone.utc)


@pytest.fixture
def league():
    event = make_event(status="published")
    flight = add_flight(event)
    teams = {n: add_team(flight, n) for n in ("Dinkers", "Smashers", "Lobsters", "Kings")}
    return event, flight, teams


def match(event, flight, a, b, week=1, round_no=1):
    week_row = event.weeks.get(number=week)
    return Match.objects.create(
        flight=flight,
        week=week_row,
        round_no=round_no,
        court_no=Match.objects.filter(week=week_row, round_no=round_no).count() + 1,
        team_a=a,
        team_b=b,
    )


def final(m, *games):
    for i, (pa, pb) in enumerate(games, start=1):
        GameScore.objects.create(match=m, game_no=i, points_a=pa, points_b=pb)
    wins_a = sum(1 for pa, pb in games if pa > pb)
    m.winner = m.team_a if wins_a * 2 > len(games) else m.team_b
    m.status = Match.Status.FINAL
    m.save()
    return m


def forfeit(m, team):
    m.forfeited_by = team
    m.winner = m.team_b if team == m.team_a else m.team_a
    m.status = Match.Status.FINAL
    m.save()
    return m


def table(event, flight=None, division="", mine=frozenset(), today=TODAY):
    return standings(event, division, flight.pk if flight else None, mine, today)


def by_name(tables):
    return {r.name: r for t in tables for r in t.rows}


def names(tables, i=0):
    return [r.name for r in tables[i].rows]


def withdraw(team):
    Team.objects.filter(pk=team.pk).update(withdrawn_at=NOW)
    team.refresh_from_db()


def test_totals_and_labels(league):
    event, flight, t = league
    final(match(event, flight, t["Dinkers"], t["Smashers"]), (11, 7), (11, 9))
    rows = by_name(table(event))
    d = rows["Dinkers"]
    assert (d.gp, d.w, d.l, d.pf, d.pa, d.diff) == (1, 1, 0, 22, 16, 6)
    assert d.pct_label == "1.000" and d.diff_label == "+6"
    assert rows["Smashers"].pct_label == ".000" and rows["Smashers"].diff_label == "-6"


def test_fraction_label(league):
    event, flight, t = league
    final(match(event, flight, t["Dinkers"], t["Smashers"], 1), (11, 5))
    final(match(event, flight, t["Dinkers"], t["Lobsters"], 2), (11, 5))
    final(match(event, flight, t["Dinkers"], t["Kings"], 3), (11, 5))
    final(match(event, flight, t["Kings"], t["Dinkers"], 4), (11, 5))
    rows = by_name(table(event, today=LATER))
    assert rows["Dinkers"].pct_label == ".750"
    assert rows["Dinkers"].diff_label == "+12"
    assert rows["Lobsters"].diff_label == "-6"


def test_zero_diff_label(league):
    event, flight, t = league
    final(match(event, flight, t["Dinkers"], t["Smashers"], 1), (11, 5), (5, 11), (11, 5))
    final(match(event, flight, t["Smashers"], t["Dinkers"], 2), (11, 5), (5, 11), (11, 5))
    assert by_name(table(event))["Dinkers"].diff_label == "0"


def test_forfeit_counts_win_not_points(league):
    event, flight, t = league
    forfeit(match(event, flight, t["Dinkers"], t["Smashers"]), t["Smashers"])
    rows = by_name(table(event))
    assert (rows["Dinkers"].w, rows["Dinkers"].pf, rows["Dinkers"].pa) == (1, 0, 0)
    assert (rows["Smashers"].l, rows["Smashers"].gp) == (1, 1)


def test_ignored_statuses(league):
    event, flight, t = league
    match(event, flight, t["Dinkers"], t["Smashers"], 1)  # scheduled
    for status in (Match.Status.CANCELLED, Match.Status.VOID):
        m = match(event, flight, t["Dinkers"], t["Lobsters"], 1)
        m.status = status
        m.winner = t["Dinkers"]
        m.save()
    event.weeks.filter(number=2).update(status=Week.Status.CANCELLED)
    final(match(event, flight, t["Dinkers"], t["Kings"], 2), (11, 5))
    assert all(r.gp == 0 for r in by_name(table(event)).values())


def test_gp_zero_last_and_dash(league):
    event, flight, t = league
    final(match(event, flight, t["Dinkers"], t["Smashers"]), (5, 11))
    rows = table(event)[0].rows
    assert rows[0].name == "Smashers"
    assert [r.name for r in rows[2:]] == ["Kings", "Lobsters"]
    assert rows[2].pct_label == "—" and rows[3].gp == 0


def test_order_pct_then_diff(league):
    event, flight, t = league
    # Dinkers 2-1 with diff +2; Smashers 1-1 with diff +9. Pct outranks diff.
    final(match(event, flight, t["Dinkers"], t["Lobsters"], 1), (11, 9))
    final(match(event, flight, t["Dinkers"], t["Kings"], 1), (11, 9))
    final(match(event, flight, t["Lobsters"], t["Dinkers"], 2), (11, 9))
    final(match(event, flight, t["Smashers"], t["Kings"], 2), (11, 0))
    final(match(event, flight, t["Kings"], t["Smashers"], 3), (11, 9))
    rows = by_name(table(event, today=LATER))
    assert (rows["Dinkers"].w, rows["Dinkers"].l, rows["Dinkers"].diff) == (2, 1, 2)
    assert (rows["Smashers"].w, rows["Smashers"].l, rows["Smashers"].diff) == (1, 1, 9)
    assert names(table(event, today=LATER))[:2] == ["Dinkers", "Smashers"]


def test_equal_pct_higher_diff_first(league):
    event, flight, t = league
    final(match(event, flight, t["Dinkers"], t["Lobsters"]), (11, 9))
    final(match(event, flight, t["Smashers"], t["Kings"], 1, 2), (11, 2))
    assert names(table(event))[:2] == ["Smashers", "Dinkers"]


def test_head_to_head_breaks_tie(league):
    event, flight, t = league
    # Dinkers and Smashers are both 1-1 with diff 0; Smashers beat Dinkers.
    final(match(event, flight, t["Dinkers"], t["Smashers"], 1), (9, 11))
    final(match(event, flight, t["Dinkers"], t["Lobsters"], 2), (11, 9))
    final(match(event, flight, t["Smashers"], t["Kings"], 2, 2), (9, 11))
    rows = by_name(table(event, today=LATER))
    assert (rows["Dinkers"].w, rows["Dinkers"].diff) == (1, 0)
    assert (rows["Smashers"].w, rows["Smashers"].diff) == (1, 0)
    order = names(table(event, today=LATER))
    assert order.index("Smashers") < order.index("Dinkers")  # names alone would flip this


def test_head_to_head_skipped_when_a_team_never_met(league):
    event, flight, t = league
    aces = add_team(flight, "Aces")
    # Smashers, Dinkers and Kings are all 1-1 with diff 0. Smashers beat Dinkers, but
    # Kings met neither, so the run orders by name; head-to-head would put Smashers first.
    final(match(event, flight, t["Smashers"], t["Dinkers"]), (11, 9))
    final(match(event, flight, t["Lobsters"], t["Smashers"]), (11, 9))
    final(match(event, flight, t["Dinkers"], aces), (11, 9))
    final(match(event, flight, t["Kings"], aces), (11, 9))
    final(match(event, flight, aces, t["Kings"]), (11, 9))
    rows = by_name(table(event))
    assert all((rows[n].w, rows[n].l, rows[n].diff) == (1, 1, 0) for n in ("Smashers", "Dinkers", "Kings"))
    assert names(table(event)) == ["Lobsters", "Dinkers", "Kings", "Smashers", "Aces"]


def test_head_to_head_orders_run_when_every_team_met(league):
    event, flight, t = league
    kings, aces = t["Kings"], add_team(flight, "Aces")
    s, d, lo = t["Smashers"], t["Dinkers"], t["Lobsters"]
    # Smashers, Dinkers, Lobsters are all 2-2 with diff 0 and all played each other:
    # Smashers beat both, Dinkers beat Lobsters. Name order would be D, L, S.
    final(match(event, flight, s, d), (11, 9))
    final(match(event, flight, s, lo), (11, 9))
    final(match(event, flight, d, lo), (11, 9))
    final(match(event, flight, kings, s), (11, 9))
    final(match(event, flight, aces, s), (11, 9))
    final(match(event, flight, lo, kings), (11, 9))
    final(match(event, flight, lo, aces), (11, 9))
    final(match(event, flight, d, kings), (11, 9))
    final(match(event, flight, aces, d), (11, 9))
    rows = by_name(table(event))
    assert all((rows[n].w, rows[n].l, rows[n].diff) == (2, 2, 0) for n in ("Smashers", "Dinkers", "Lobsters"))
    assert names(table(event)) == ["Aces", "Smashers", "Dinkers", "Lobsters", "Kings"]


def test_name_last_tiebreak(league):
    event, flight, t = league
    assert names(table(event)) == ["Dinkers", "Kings", "Lobsters", "Smashers"]


def test_name_tiebreak_ignores_case(league):
    event, flight, t = league
    add_team(flight, "aces")
    assert names(table(event)) == ["aces", "Dinkers", "Kings", "Lobsters", "Smashers"]


def test_final_without_winner_does_not_crash(league):
    # Only the Django admin can save a final with no winner; Standings must still render.
    event, flight, t = league
    m = match(event, flight, t["Dinkers"], t["Smashers"])
    m.status = Match.Status.FINAL
    m.save()
    assert set(names(table(event, today=LATER))) == {"Dinkers", "Smashers", "Lobsters", "Kings"}


def test_withdrawn_last(league):
    event, flight, t = league
    final(match(event, flight, t["Kings"], t["Smashers"]), (11, 0))
    withdraw(t["Kings"])
    rows = table(event)[0].rows
    assert rows[-1].name == "Kings" and rows[-1].withdrawn
    assert [r.rank for r in rows] == [1, 2, 3, 4]
    assert not rows[0].withdrawn


def _withdraw_with_forfeits(event, flight, t):
    withdraw(t["Kings"])
    forfeit(match(event, flight, t["Kings"], t["Dinkers"], 2), t["Kings"])
    forfeit(match(event, flight, t["Kings"], t["Smashers"], 3), t["Kings"])


def test_withdrawal_forfeit_waits_for_its_week(league):
    event, flight, t = league
    _withdraw_with_forfeits(event, flight, t)
    tables = table(event)
    rows = by_name(tables)
    assert rows["Dinkers"].w == 1 and rows["Smashers"].w == 0
    assert tables[0].after_week == 2


def test_withdrawal_forfeit_undated_week_counts(league):
    event, flight, t = league
    _withdraw_with_forfeits(event, flight, t)
    event.weeks.filter(number=3).update(date=None)
    assert by_name(table(event))["Smashers"].w == 1


def test_hand_forfeit_future_week_counts(league):
    event, flight, t = league
    forfeit(match(event, flight, t["Dinkers"], t["Smashers"], 3), t["Smashers"])
    tables = table(event)
    assert by_name(tables)["Dinkers"].w == 1
    assert tables[0].after_week == 3


def test_after_week_and_none(league):
    event, flight, t = league
    assert table(event)[0].after_week is None
    final(match(event, flight, t["Dinkers"], t["Smashers"], 1), (11, 5))
    assert table(event)[0].after_week == 1


def test_mine_flag(league):
    event, flight, t = league
    rows = by_name(table(event, mine=frozenset({t["Dinkers"].pk})))
    assert [n for n, r in rows.items() if r.mine] == ["Dinkers"]


def test_filters(league):
    event, flight, t = league
    other = add_flight(event, level="intermediate", format="womens")
    add_team(other, "Aces")
    adv = add_flight(event, level="advanced")
    add_team(adv, "Zeds")
    tables = table(event)
    assert [x.flight_id for x in tables] == [flight.pk, other.pk, adv.pk]
    assert tables[0].flight_name == flight.name and tables[0].level == "intermediate"
    assert [x.flight_id for x in table(event, division="advanced")] == [adv.pk]
    assert [x.flight_id for x in table(event, flight=other)] == [other.pk]


def test_has_scores(league):
    event, flight, t = league
    assert not has_scores(event, TODAY)
    withdraw(t["Kings"])
    forfeit(match(event, flight, t["Kings"], t["Dinkers"], 3), t["Kings"])
    assert not has_scores(event, TODAY)
    final(match(event, flight, t["Dinkers"], t["Smashers"], 1), (11, 5))
    assert has_scores(event, TODAY)


def test_team_results(league):
    event, flight, t = league
    final(match(event, flight, t["Dinkers"], t["Smashers"]), (11, 7), (11, 9))
    forfeit(match(event, flight, t["Dinkers"], t["Kings"], 2), t["Kings"])
    res = team_results(event, [t["Dinkers"].pk, t["Smashers"].pk, t["Lobsters"].pk], TODAY)
    assert res[t["Dinkers"].pk][0] == Result(1, "Smashers", True, False, ((11, 7), (11, 9)))
    assert res[t["Dinkers"].pk][1] == Result(2, "Kings", True, True, ())
    assert res[t["Smashers"].pk][0].games == ((7, 11), (9, 11))
    assert res[t["Smashers"].pk][0].won is False
    assert res[t["Lobsters"].pk] == []
    kings = team_results(event, [t["Kings"].pk], TODAY)[t["Kings"].pk]
    assert kings == [Result(2, "Dinkers", False, True, ())]


def test_query_count(django_assert_max_num_queries):
    event = make_event(status="published")
    for level in ("beginner", "intermediate"):
        for fmt in ("mens", "womens"):
            f = add_flight(event, level=level, format=fmt)
            ts = [add_team(f, f"{level}{fmt}{i}") for i in range(4)]
            final(match(event, f, ts[0], ts[1]), (11, 5))
    with django_assert_max_num_queries(6):
        standings(event, "", None, frozenset(), TODAY)
