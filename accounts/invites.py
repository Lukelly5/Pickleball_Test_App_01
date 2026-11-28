"""Accepting an invite link (PRD Flow D): set a password, get an account, link the player."""
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from league.models import Invite, Player

from .models import User

ALREADY_USED = "This invite has already been used. Log in instead."
EXPIRED = "This invite link has expired. Ask your league admin to resend it."
HAS_ACCOUNT = "That email already has an account — log in instead."


class InviteError(Exception):
    """The invite can't be accepted; the message is shown to the person."""


def check_invite(invite: Invite) -> None:
    if invite.accepted_at is not None:
        raise InviteError(ALREADY_USED)
    if invite.is_expired():
        raise InviteError(EXPIRED)
    if User.objects.filter(email__iexact=invite.email).exists():
        raise InviteError(HAS_ACCOUNT)


def _player_to_link(invite: Invite) -> Player | None:
    if invite.player_id and invite.player.user_id is None:
        return invite.player
    return (
        Player.objects.filter(
            organization_id=invite.organization_id,
            email__iexact=invite.email,
            user__isnull=True,
        )
        .order_by("pk")
        .first()
    )


def accept_invite(token: str, password: str) -> User:
    """Create the invited person's account. Raises Invite.DoesNotExist or InviteError."""
    with transaction.atomic():
        invite = Invite.objects.select_for_update().select_related("player").get(token=token)
        check_invite(invite)
        user = User.objects.create_user(
            invite.email,
            password,
            organization_id=invite.organization_id,
            is_admin=invite.role == Invite.Role.ADMIN,
        )
        player = _player_to_link(invite)
        if player is not None:
            player.user = user
            player.save(update_fields=["user"])
        invite.accepted_at = timezone.now()
        invite.save(update_fields=["accepted_at"])
    return user


def open_invite(org_id: int, email: str, role: str | None = None) -> Invite | None:
    """The newest unaccepted, unexpired invite for this org and email (either role by default)."""
    invites = Invite.objects.filter(
        organization_id=org_id, email__iexact=email, accepted_at=None, expires_at__gt=timezone.now()
    )
    if role is not None:
        invites = invites.filter(role=role)
    return invites.order_by("-created_at", "-pk").first()


def issue_invite(org, email: str, role: str, *, player=None, by=None) -> Invite:
    """Expire every open invite for this org and email, then create a fresh one."""
    now = timezone.now()
    with transaction.atomic():
        Invite.objects.filter(
            organization=org, email__iexact=email, accepted_at=None, expires_at__gt=now
        ).update(expires_at=now)
        return Invite.objects.create(
            organization=org, email=email, role=role, player=player, created_by=by
        )


def invite_url(request, invite: Invite) -> str:
    return request.build_absolute_uri(reverse("invite_accept", args=[invite.token]))


def send_invite(request, invite: Invite) -> None:
    org = invite.organization
    inviter = invite.created_by.email if invite.created_by_id else org.name
    body = render_to_string(
        "registration/invite_email.txt",
        {"inviter": inviter, "organization": org.name, "link": invite_url(request, invite)},
    )
    send_mail(f"You're invited to {org.name} on Stryde", body, None, [invite.email])


def reset_url(request, user: User) -> str:
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return request.build_absolute_uri(
        reverse("password_reset_confirm", kwargs={"uidb64": uid, "token": token})
    )
