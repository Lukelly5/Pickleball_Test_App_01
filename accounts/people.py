"""People: account status badges, linking logins to players, and issuing invites."""
from collections.abc import Iterable
from datetime import datetime
from typing import Literal

from league.models import Invite, Player

from .invites import issue_invite, open_invite, send_invite
from .models import User

AccountStatus = Literal["active", "invited", "not_invited"]

STATUS_LABELS: dict[AccountStatus, str] = {
    "active": "Active",
    "invited": "Invited",
    "not_invited": "Not invited",
}


def account_statuses(players: Iterable[Player], now: datetime) -> dict[int, AccountStatus]:
    """Badge status per player id, using a fixed number of queries."""
    players = list(players)
    org_ids = {p.organization_id for p in players}
    emails = {p.email.lower() for p in players if p.email}

    users = {
        (org_id, email.lower())
        for org_id, email in User.objects.filter(organization_id__in=org_ids).values_list(
            "organization_id", "email"
        )
        if email.lower() in emails
    }
    invited_emails: set[tuple[int, str]] = set()
    invited_players: set[int] = set()
    for org_id, email, player_id in Invite.objects.filter(
        organization_id__in=org_ids, accepted_at=None, expires_at__gt=now
    ).values_list("organization_id", "email", "player_id"):
        invited_emails.add((org_id, email.lower()))
        if player_id:
            invited_players.add(player_id)

    result: dict[int, AccountStatus] = {}
    for p in players:
        key = (p.organization_id, p.email.lower())
        if p.user_id or (p.email and key in users):
            result[p.pk] = "active"
        elif (p.email and key in invited_emails) or p.pk in invited_players:
            result[p.pk] = "invited"
        else:
            result[p.pk] = "not_invited"
    return result


def link_matching_users(players: Iterable[Player]) -> None:
    """Link each unlinked player to the same-org login with their email, if that login is free."""
    for player in players:
        if player.user_id or not player.email:
            continue
        user = User.objects.filter(
            organization_id=player.organization_id, email__iexact=player.email
        ).first()
        if user is None or Player.objects.filter(user=user).exists():
            continue
        player.user = user
        player.save(update_fields=["user"])


def email_in_other_org(org, email: str) -> bool:
    return User.objects.filter(email__iexact=email).exclude(organization_id=org.pk).exists()


def invite_player(request, player: Player, by: User, *, send: bool) -> Invite:
    """Send (or just produce a link for) a player's invite. The player needs an email."""
    org = player.organization
    if send:
        admin_invite = open_invite(org.pk, player.email, Invite.Role.ADMIN)
        role = Invite.Role.ADMIN if admin_invite else Invite.Role.PLAYER
        invite = issue_invite(org, player.email, role, player=player, by=by)
        send_invite(request, invite)
        return invite
    return open_invite(org.pk, player.email) or issue_invite(
        org, player.email, Invite.Role.PLAYER, player=player, by=by
    )
