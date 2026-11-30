"""Slice 9, Task 9: filling and advancing the bracket, and corrections after the fact."""

from datetime import date

import pytest
from django.utils import timezone

from league.bracket_fill import fill_flight, pool_play_complete
from league.models import Event, Match
from league.score_edits import ScoreRefused, clear_score, save_forfeit, save_score
from league.scheduling import generate_event
from league.scoring import Format
from tests.factories import admin_of
from tests.test_bracket_generate import tournament, w1

pytestmark = pytest.mark.django_db
TODAY = date(2030, 1, 1)


def publish(event):
    Event.objects.filter(pk=event.pk).update(status=Event.Status.PUBLISHED)
    event.refresh_from_db()
    return admin_of(event.organization)


def raw(event, a_wins: bool):
    rows = [("11", "5") if a_wins else ("5", "11")]
    return rows + [("", "")] * (Format.of(event).best_of - 1)


def play(event, user, match, winner):
    """Score `match` so `winner` (a Team) wins."""
    match.refresh_from_db()
    saved, check = save_score(event, match.pk, user, raw(event, match.team_a_id == winner.pk), TODAY)
    assert saved is not None, check.messages
    return saved


def by_seed(match):
    return min((match.team_a, match.team_b), key=lambda t: t.seed)


def nodes(flight) -> dict[str, Match]:
    return {m.bracket_key: m for m in Match.objects.filter(flight=flight, stage="bracket")}


def pool_games(flight):
    return list(Match.objects.filter(flight=flight, stage="pool").order_by("round_no", "court_no"))


def names(match):
    match.refresh_from_db()
    return (match.team_a.name if match.team_a else None, match.team_b.name if match.team_b else None)


def setup_w1():
    event, flight = w1()
    generate_event(event)
    return event, flight, publish(event)


def finish_pools(event, flight, user, skip_last=False):
    games = pool_games(flight)
    for m in games[:-1] if skip_last else games:
        play(event, user, m, by_seed(m))
    return games


def test_semis_fill_when_last_pool_score_saved():
    event, flight, user = setup_w1()
    games = finish_pools(event, flight, user, skip_last=True)
    n = nodes(flight)
    assert names(n["R1S0"]) == (None, None)
    assert not pool_play_complete(flight)
    play(event, user, games[-1], by_seed(games[-1]))
    assert pool_play_complete(flight)
    # Pool A: seeds 1,4,5,8; pool B: 2,3,6,7. Lower seed always wins.
    assert names(n["R1S0"]) == ("T1", "T3")  # A1 v B2
    assert names(n["R1S1"]) == ("T2", "T4")  # B1 v A2


def test_fill_after_last_pool_forfeit():
    event, flight, user = setup_w1()
    games = finish_pools(event, flight, user, skip_last=True)
    last = games[-1]
    loser = max((last.team_a, last.team_b), key=lambda t: t.seed)
    save_forfeit(event, last.pk, user, loser.pk, today=TODAY)
    assert names(nodes(flight)["R1S0"]) == ("T1", "T3")


def test_final_fills_from_semis_and_tp_from_losers():
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    n = nodes(flight)
    play(event, user, n["R1S0"], n["R1S0"].team_a)  # T1 beats T3
    assert names(n["R2S0"]) == ("T1", None)
    assert names(n["TP"]) == ("T3", None)
    n["R1S1"].refresh_from_db()
    play(event, user, n["R1S1"], n["R1S1"].team_b)  # T4 beats T2
    assert names(n["R2S0"]) == ("T1", "T4")
    assert names(n["TP"]) == ("T3", "T2")


def test_pool_edit_refills_before_bracket_scored():
    event, flight, user = setup_w1()
    games = finish_pools(event, flight, user)
    # Flip T1 v T4's result and T1 v T5's: T4 now tops pool A.
    for m in games:
        m.refresh_from_db()
        if {m.team_a.name, m.team_b.name} in ({"T1", "T4"}, {"T1", "T5"}, {"T1", "T8"}):
            other = m.team_b if m.team_a.name == "T1" else m.team_a
            play(event, user, m, other)
    a1 = names(nodes(flight)["R1S0"])[0]
    assert a1 == "T4"


def test_pool_clear_empties_round_one():
    event, flight, user = setup_w1()
    games = finish_pools(event, flight, user)
    clear_score(event, games[0].pk, user, today=TODAY)
    n = nodes(flight)
    assert names(n["R1S0"]) == (None, None) and names(n["R1S1"]) == (None, None)


def test_pool_edit_refused_after_bracket_scored():
    event, flight, user = setup_w1()
    games = finish_pools(event, flight, user)
    n = nodes(flight)
    play(event, user, n["R1S0"], n["R1S0"].team_a)
    with pytest.raises(ScoreRefused, match=r"^The bracket has started, so pool scores are locked\.$"):
        save_score(event, games[0].pk, user, raw(event, False), TODAY)
    with pytest.raises(ScoreRefused, match="pool scores are locked"):
        clear_score(event, games[0].pk, user, today=TODAY)


def test_bracket_winner_change_swaps_next_slot():
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    n = nodes(flight)
    play(event, user, n["R1S0"], n["R1S0"].team_a)
    assert names(n["R2S0"])[0] == "T1" and names(n["TP"])[0] == "T3"
    play(event, user, n["R1S0"], n["R1S0"].team_b)
    assert names(n["R2S0"])[0] == "T3" and names(n["TP"])[0] == "T1"


def test_bracket_change_refused_when_next_scored():
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    n = nodes(flight)
    play(event, user, n["R1S0"], n["R1S0"].team_a)  # T1
    play(event, user, n["R1S1"], n["R1S1"].team_a)  # T2
    n["R2S0"].refresh_from_db()
    play(event, user, n["R2S0"], n["R2S0"].team_a)
    with pytest.raises(ScoreRefused, match=r"^T1 has already played the next round\. Clear that score first\.$"):
        save_score(event, n["R1S0"].pk, user, raw(event, False), TODAY)
    with pytest.raises(ScoreRefused, match="already played the next round"):
        clear_score(event, n["R1S0"].pk, user, today=TODAY)


def test_bracket_clear_empties_next_slot():
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    n = nodes(flight)
    play(event, user, n["R1S0"], n["R1S0"].team_a)
    clear_score(event, n["R1S0"].pk, user, today=TODAY)
    assert names(n["R2S0"]) == (None, None) and names(n["TP"]) == (None, None)
    assert names(n["R1S0"]) == ("T1", "T3")


def test_withdrawn_pool_team_skipped_next_ranked_advances():
    event, flight, user = setup_w1()
    finish_pools(event, flight, user)
    t1 = flight.teams.get(name="T1")
    t1.withdrawn_at = timezone.now()
    t1.save()
    fill_flight(flight, TODAY)
    # Pool A without T1: T4, T5 → A1 = T4, A2 = T5.
    assert names(nodes(flight)["R1S0"]) == ("T4", "T3")
    assert names(nodes(flight)["R1S1"]) == ("T2", "T5")


def test_short_pool_walkover():
    event, flight = tournament(4, n_pools=2, games=1, advance=2)
    generate_event(event)
    user = publish(event)
    # Pools of 2: A = seeds 1, 4; B = seeds 2, 3. Seed 4 withdraws.
    t4 = flight.teams.get(seed=4)
    t4.withdrawn_at = timezone.now()
    t4.save()
    games = pool_games(flight)
    Match.objects.filter(pk__in=[m.pk for m in games if t4.pk in (m.team_a_id, m.team_b_id)]).update(
        status=Match.Status.CANCELLED
    )
    for m in games:
        if t4.pk not in (m.team_a_id, m.team_b_id):
            play(event, user, m, by_seed(m))
    n = nodes(flight)
    # R1S0: A1 (T1) v B2 (T3); R1S1: B1 (T2) v A2 (nobody) → T2 walks over.
    assert names(n["R1S0"]) == ("T1", "T3")
    n["R1S1"].refresh_from_db()
    assert n["R1S1"].status == Match.Status.FINAL and n["R1S1"].winner.name == "T2"
    assert n["R1S1"].forfeited_by_id is None and not n["R1S1"].games.exists()
    assert names(n["R2S0"]) == (None, "T2")


def test_straight_bracket_bye_seeds_placed_at_generate():
    event, flight = tournament(6, fmt="bracket")
    generate_event(event)
    n = nodes(flight)
    semis = [m for m in n.values() if m.bracket_round == 2]
    assert sorted(names(m)[0] for m in semis) == ["T1", "T2"]
    assert all(names(m)[1] is None for m in semis)
    user = publish(event)
    first = [m for m in n.values() if m.bracket_round == 1]
    for m in first:
        play(event, user, m, by_seed(m))
    assert sorted(names(m) for m in semis) == [("T1", "T4"), ("T2", "T3")]


def test_walkover_card_shows_chip_and_bye(client):
    import re
    event, flight = tournament(4, n_pools=2, games=1, advance=2)
    generate_event(event)
    user = publish(event)
    t4 = flight.teams.get(seed=4)
    t4.withdrawn_at = timezone.now()
    t4.save()
    games = pool_games(flight)
    Match.objects.filter(pk__in=[m.pk for m in games if t4.pk in (m.team_a_id, m.team_b_id)]).update(
        status=Match.Status.CANCELLED
    )
    for m in games:
        if t4.pk not in (m.team_a_id, m.team_b_id):
            play(event, user, m, by_seed(m))
    client.force_login(user)
    page = re.sub(r"\s+", " ", client.get(f"/events/{event.pk}/schedule/").content.decode())
    card = page[page.index(f'data-card="{nodes(flight)["R1S1"].pk}"'):]
    card = card[: card.index("</article>")]
    assert "Walkover" in card and "Bye" in card and "T2" in card
