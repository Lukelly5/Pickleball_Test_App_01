"""The score refusal, kept apart so bracket_fill and score_edits can both raise it."""


class ScoreRefused(Exception):
    """str(exc) is the user-facing message."""
