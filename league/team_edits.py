"""Withdraw a team: mark it withdrawn and forfeit its remaining games.

The write runs in one transaction behind the Event row lock, then re-reads the
team and re-checks permissions under that lock.
"""

from datetime import datetime

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q

from league import bracket_fill
from league.models import Event, Match, Team, Week
from league.schedule_edits import GONE


class TeamEditRefused(Exception):
    """str(exc) is the user-facing message."""


def _remaining(team: Team):
    return (
        Match.objects.filter(Q(team_a=team) | Q(team_b=team), status=Match.Status.SCHEDULED)
        .exclude(week__status=Week.Status.CANCELLED)
        .select_related("week")
    )


def remaining_games(team: Team) -> int:
    return _remaining(team).count()


def withdraw_team(event: Event, team_id: int, user, now: datetime) -> int:
    """Withdraw the team and forfeit its remaining games. Returns the forfeit count."""
    with transaction.atomic():
        locked = Event.objects.select_for_update().get(pk=event.pk)
        team = Team.objects.filter(pk=team_id, flight__division__event=locked).first()
        if team is None:
            raise TeamEditRefused(GONE)
        if not (user.is_admin and user.organization_id == locked.organization_id):
            raise PermissionDenied
        if locked.status != Event.Status.PUBLISHED:
            raise TeamEditRefused("This league isn't published.")
        if team.withdrawn_at:
            raise TeamEditRefused(f"{team.name} is already withdrawn.")
        team.withdrawn_at = now
        team.save(update_fields=["withdrawn_at"])
        # A bracket match still waiting for the opponent has nothing to forfeit yet;
        # bracket_fill forfeits it for the team when the opponent arrives.
        matches = [m for m in _remaining(team) if m.has_teams]
        for match in matches:
            match.games.all().delete()
            match.forfeited_by = team
            match.winner_id = match.team_b_id if match.team_a_id == team.pk else match.team_a_id
            match.status = Match.Status.FINAL
            match.last_edited_by = user
            match.save(update_fields=["forfeited_by", "winner", "status", "last_edited_by", "updated_at"])
        for match in matches:
            bracket_fill.after_change(match, now.date())
        return len(matches)
