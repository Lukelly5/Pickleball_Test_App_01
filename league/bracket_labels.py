"""Words for bracket matches: stage names and labels for sides not decided yet."""

from typing import Literal

import scheduler

from league.models import Match


def _node_label(key: str, rounds: int) -> str:
    """"R2S1" in a 3-round bracket is "SF2"."""
    round_part, slot = key[1:].split("S")
    return f"{scheduler.round_code(int(round_part), rounds)}{int(slot) + 1}"


def source_label(source: str, rounds: int, nodes_by_key: dict[str, Match] | None = None) -> str:
    """What fills an empty side, in words: "Seed 3", "Pool A #1", "Winner SF2", "Bye"."""
    if not source:
        return "Bye"
    kind, _, rest = source.partition(":")
    if kind == "seed":
        return f"Seed {rest}"
    if kind == "pool":
        pool, place = rest.split(":")
        return f"Pool {pool} #{place}"
    if kind in ("winner", "loser"):
        return f"{kind.title()} {_node_label(rest, rounds)}"
    return source


def bracket_rounds(match: Match) -> int:
    """How many rounds the match's flight bracket has (the final's round)."""
    cache = getattr(match, "_bracket_rounds", None)
    if cache is None:
        cache = max(
            Match.objects.filter(flight_id=match.flight_id, stage=Match.Stage.BRACKET)
            .values_list("bracket_round", flat=True),
            default=0,
        )
        match._bracket_rounds = cache
    return cache


def side_label(match: Match, side: Literal["a", "b"], rounds: int | None = None) -> str:
    """The team's name when the side is filled, otherwise where its team comes from."""
    team = match.team_a if side == "a" else match.team_b
    if team is not None:
        return team.name
    if match.status in (Match.Status.FINAL, Match.Status.VOID):
        return "Bye"  # decided without a team on this side (a walkover)
    return source_label(getattr(match, f"source_{side}"), rounds or bracket_rounds(match))


def stage_name(match: Match, rounds: int | None = None) -> str:
    """"" for pool play, otherwise "Semifinal", "Final", "Third place" and so on."""
    if not match.is_bracket:
        return ""
    if match.bracket_key == "TP":
        return "Third place"
    return scheduler.round_name(match.bracket_round, rounds or bracket_rounds(match))
