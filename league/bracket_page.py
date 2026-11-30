"""Page data for the Bracket tab: one column per bracket round, each card centred
between the two slots that feed it, plus the connectors, third place and champion."""

from dataclasses import dataclass

import scheduler

from league.bracket_clashes import actual_clashes
from league.bracket_fill import is_walkover, pool_play_complete
from league.bracket_labels import side_label
from league.models import Event, Flight, Match

CARD_W, CARD_H, GAP_X, GAP_Y, PAD = 250, 124, 40, 20, 12
STEM = 20  # connector box width, and the stem into the next card


@dataclass(frozen=True)
class BracketRow:
    seed: int | None
    name: str
    tbd: bool
    mine: bool
    winner: bool
    dim: bool
    scores: str  # "11-7 · 9-11" from this side, or ""


@dataclass(frozen=True)
class BracketCard:
    match_id: int
    header: str  # "Round 9 · Court 2"
    chip: str  # "Final" | "Forfeit" | "Walkover" | "Up next" | ""
    rows: tuple[BracketRow, BracketRow]
    top: int  # px within the stage
    left: int = 0


@dataclass(frozen=True)
class BracketColumn:
    name: str
    left: int
    cards: list[BracketCard]


@dataclass(frozen=True)
class Connector:
    left: int
    top: int
    height: int


@dataclass(frozen=True)
class BracketPage:
    columns: list[BracketColumn]
    connectors: list[Connector]
    third_place: BracketCard | None
    champion: str  # "" until the final is done
    width: int
    height: int
    clashes: list[str]  # admin only (Task 12)
    can_start: bool  # admin, pools flight, pool play incomplete


def _centre(round_no: int, slot: int) -> int:
    """Vertical centre of a slot: round 1 stacks; later rounds sit midway between feeders.
    Slots that are byes (no match) keep their place, so a bye-fed side still lines up."""
    if round_no == 1:
        return PAD + slot * (CARD_H + GAP_Y) + CARD_H // 2
    return (_centre(round_no - 1, 2 * slot) + _centre(round_no - 1, 2 * slot + 1)) // 2


def _left(round_no: int) -> int:
    return PAD + (round_no - 1) * (CARD_W + GAP_X)


def _chip(match: Match) -> str:
    if match.status == Match.Status.FINAL:
        if match.forfeited_by_id:
            return "Forfeit"
        return "Walkover" if is_walkover(match) else "Final"
    if match.status == Match.Status.SCHEDULED and match.has_teams:
        return "Up next"
    return ""


def _card(match: Match, rounds: int, my_team_ids: frozenset[int], straight: bool, top: int, left: int) -> BracketCard:
    games = sorted(match.games.all(), key=lambda g: g.game_no)
    decided = match.status == Match.Status.FINAL and match.winner_id is not None
    rows = []
    for side in ("a", "b"):
        team = match.team_a if side == "a" else match.team_b
        mine_side = side == "a"
        scores = " · ".join(
            f"{g.points_a}-{g.points_b}" if mine_side else f"{g.points_b}-{g.points_a}" for g in games
        )
        won = team is not None and team.pk == match.winner_id
        rows.append(
            BracketRow(
                seed=team.seed if (straight and team is not None and team.seed) else None,
                name=side_label(match, side, rounds),
                tbd=team is None,
                mine=team is not None and team.pk in my_team_ids,
                winner=won,
                dim=decided and not won,
                scores=scores,
            )
        )
    return BracketCard(
        match.pk, f"Round {match.round_no} · Court {match.court_no}", _chip(match), tuple(rows), top, left
    )


def build_bracket_page(
    event: Event, flight: Flight, my_team_ids: frozenset[int], admin: bool
) -> BracketPage:
    matches = list(
        Match.objects.filter(flight=flight, stage=Match.Stage.BRACKET)
        .select_related("team_a", "team_b", "winner")
        .prefetch_related("games")
    )
    rounds = max((m.bracket_round for m in matches), default=0)
    straight = event.straight_bracket
    tp = next((m for m in matches if m.bracket_key == "TP"), None)
    main = [m for m in matches if m is not tp]
    for m in matches:
        m._bracket_rounds = rounds

    columns = []
    for r in range(1, rounds + 1):
        cards = [
            _card(m, rounds, my_team_ids, straight, _centre(r, m.bracket_slot) - CARD_H // 2, _left(r))
            for m in sorted(main, key=lambda m: m.bracket_slot)
            if m.bracket_round == r
        ]
        columns.append(BracketColumn(scheduler.round_name(r, rounds), _left(r), cards))

    present = {(m.bracket_round, m.bracket_slot) for m in main}
    connectors = [
        Connector(
            _left(r - 1) + CARD_W,
            _centre(r - 1, 2 * s),
            _centre(r - 1, 2 * s + 1) - _centre(r - 1, 2 * s),
        )
        for r, s in sorted(present)
        if r > 1 and ((r - 1, 2 * s) in present or (r - 1, 2 * s + 1) in present)
    ]

    final = next((m for m in main if m.bracket_round == rounds), None)
    champion = ""
    if final is not None and final.status == Match.Status.FINAL and final.winner_id:
        champion = final.winner.name

    height = PAD * 2 + (2 ** (rounds - 1)) * (CARD_H + GAP_Y) - GAP_Y if rounds else 0
    width = PAD * 2 + rounds * CARD_W + max(rounds - 1, 0) * GAP_X
    can_start = bool(
        admin and matches and event.uses_pools and not pool_play_complete(flight)
    )
    third = _card(tp, rounds, my_team_ids, straight, 0, 0) if tp is not None else None
    clashes = actual_clashes(event) if admin else []
    return BracketPage(columns, connectors, third, champion, width, height, clashes, can_start)
