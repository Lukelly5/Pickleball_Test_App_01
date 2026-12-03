from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.invites import issue_invite
from accounts.models import Organization, User
from league.demo import LEAGUE_NAME, ORG_NAME, build_demo_events, redate_league
from league.models import Event, Invite, Player

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "pickleball"
PLAYER_EMAIL = "player@example.com"
INVITED_EMAIL = "alex.adams@example.com"
NOT_INVITED_EMAIL = "blake.adams@example.com"

__all__ = ["Command", "ORG_NAME", "LEAGUE_NAME"]


class Command(BaseCommand):
    help = "Create demo data: a 6-flight league and an 8-team tournament."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset", action="store_true", help="Delete the demo data first and rebuild it."
        )
        parser.add_argument(
            "--force", action="store_true", help="Run even when DEBUG is off."
        )
        parser.add_argument(
            "--tonight",
            action="store_true",
            help="Re-date the league so Week 2 is today.",
        )

    def handle(self, *args, **options):
        if not settings.DEBUG and not options["force"]:
            self.stderr.write("seed_demo only runs with DEBUG on. Use --force to run it anyway.")
            raise CommandError("seed_demo refused to run with DEBUG off.")
        with transaction.atomic():
            existing = Organization.objects.filter(name=ORG_NAME)
            if existing.exists():
                if not options["reset"]:
                    if options["tonight"]:
                        redate_league(self._demo_league())
                        self.stdout.write("Demo league re-dated: Week 2 is tonight.")
                    else:
                        self.stdout.write("Demo data already exists. Use --reset to rebuild it.")
                    return
                existing.delete()
                User.objects.filter(email__in=[ADMIN_EMAIL, PLAYER_EMAIL]).delete()
            self._seed()
            if options["tonight"]:
                redate_league(self._demo_league())

    def _demo_league(self):
        try:
            return Event.objects.get(organization__name=ORG_NAME, name=LEAGUE_NAME)
        except Event.DoesNotExist:
            raise CommandError("Demo league not found; run seed_demo --reset.")

    def _seed(self):
        org = Organization.objects.create(name=ORG_NAME)
        flags = {"organization": org, "is_admin": True, "is_staff": True, "is_superuser": True}
        admin = User.objects.filter(email=ADMIN_EMAIL).first()
        if admin is None:
            User.objects.create_user(ADMIN_EMAIL, ADMIN_PASSWORD, **flags)
        else:
            for field, value in flags.items():
                setattr(admin, field, value)
            admin.set_password(ADMIN_PASSWORD)
            admin.save()

        events = build_demo_events(org)
        self._player_login(org, events.two_flight_player)
        self._people_demo(org)
        self.stdout.write(
            f"Seeded 2 events, 7 flights, {events.games} games. Log in at /login/ as "
            f"{ADMIN_EMAIL} (admin) or {PLAYER_EMAIL} (player), password {ADMIN_PASSWORD}"
        )

    def _people_demo(self, org):
        """Two more players with emails: one holds an open invite, one is not invited yet."""
        first, second = Player.objects.filter(organization=org).order_by("pk")[:2]
        first.email, second.email = INVITED_EMAIL, NOT_INVITED_EMAIL
        first.save(update_fields=["email"])
        second.save(update_fields=["email"])
        issue_invite(org, INVITED_EMAIL, Invite.Role.PLAYER, player=first)
        self.stdout.write(f"{INVITED_EMAIL} has an open invite.")

    def _player_login(self, org, player):
        """Give one demo player (on two flights) an email and a player login."""
        player.email = PLAYER_EMAIL
        user = User.objects.filter(email=PLAYER_EMAIL).first()
        if user is None:
            user = User.objects.create_user(PLAYER_EMAIL, ADMIN_PASSWORD, organization=org)
        else:
            user.organization = org
            user.is_admin = user.is_staff = user.is_superuser = False
            user.set_password(ADMIN_PASSWORD)
            user.save()
        player.user = user
        player.save(update_fields=["email", "user"])
