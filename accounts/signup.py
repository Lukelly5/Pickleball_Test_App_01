"""Self sign-up: an admin starts a club (with its own demo events); a player joins one."""
from django.db import IntegrityError, transaction

from league.demo import ORG_NAME, seed_club
from league.models import Player

from .models import Organization, User

EXISTING_ACCOUNT = "You already have an account."
CLUB_TAKEN = "A club with that name already exists."


class SignupError(Exception):
    """A sign-up that can't go ahead; the message is shown to the person."""


def email_taken(email: str) -> bool:
    return User.objects.filter(email__iexact=email).exists()


def club_name_taken(name: str) -> bool:
    return Organization.objects.filter(name__iexact=name.strip()).exists()


def demo_club() -> Organization | None:
    """The shared demo club players join when they sign up without a link."""
    return Organization.objects.filter(name=ORG_NAME).first()


def _create_user(email: str, password: str, **fields) -> User:
    if email_taken(email):
        raise SignupError(EXISTING_ACCOUNT)
    try:
        with transaction.atomic():
            return User.objects.create_user(email, password, **fields)
    except IntegrityError:  # someone signed up with this email a moment ago
        raise SignupError(EXISTING_ACCOUNT)


def signup_admin(club_name: str, email: str, password: str) -> User:
    """A new club, its admin (never staff or superuser) and its copy of the demo events."""
    club_name = club_name.strip()
    with transaction.atomic():
        if email_taken(email):
            raise SignupError(EXISTING_ACCOUNT)
        if club_name_taken(club_name):
            raise SignupError(CLUB_TAKEN)
        try:
            with transaction.atomic():
                club = Organization.objects.create(name=club_name)
        except IntegrityError:
            raise SignupError(CLUB_TAKEN)
        user = _create_user(email, password, organization=club, is_admin=True)
        seed_club(club)
    return user


def signup_player(club: Organization, name: str, email: str, password: str) -> User:
    """A player login in the club, linked to the club's Player with that email if there is one."""
    with transaction.atomic():
        user = _create_user(email, password, organization=club, is_admin=False)
        player = (
            Player.objects.filter(organization=club, email__iexact=email, user__isnull=True)
            .order_by("pk")
            .first()
        )
        if player is None:
            Player.objects.create(organization=club, name=name.strip(), email=email, user=user)
        else:
            player.user = user
            player.save(update_fields=["user"])
    return user
