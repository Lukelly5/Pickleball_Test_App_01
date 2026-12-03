from unittest.mock import Mock

import pytest

from accounts.models import Organization, User
from accounts.signup import SignupError, signup_admin, signup_player
from league.models import Event, Player

pytestmark = pytest.mark.django_db

PASSWORD = "Rally-Point-77"


# --- Services -------------------------------------------------------------


def test_admin_signup_creates_club_admin_and_demo_events():
    user = signup_admin("Grader Club", "g@example.com", PASSWORD)
    assert user.is_admin and not user.is_staff and not user.is_superuser
    assert user.organization.name == "Grader Club" and user.check_password(PASSWORD)
    assert Event.objects.filter(organization=user.organization).count() == 2


def test_admin_signup_trims_club_name():
    assert signup_admin("  Grader Club ", "g@example.com", PASSWORD).organization.name == "Grader Club"


def test_admin_signup_duplicate_club_name_any_case():
    Organization.objects.create(name="Grader Club")
    with pytest.raises(SignupError, match="A club with that name already exists."):
        signup_admin("grader club", "g@example.com", PASSWORD)
    assert not User.objects.exists()


def test_signup_existing_email_any_case_creates_nothing():
    org = Organization.objects.create(name="A")
    User.objects.create_user("admin@example.com", "x")
    with pytest.raises(SignupError, match="You already have an account."):
        signup_admin("New Club", "Admin@Example.com", PASSWORD)
    with pytest.raises(SignupError, match="You already have an account."):
        signup_player(org, "Pat", "ADMIN@example.com", PASSWORD)
    assert Organization.objects.count() == 1 and User.objects.count() == 1
    assert not Player.objects.exists()


def test_admin_signup_rolls_back_when_seeding_fails(monkeypatch):
    monkeypatch.setattr("accounts.signup.seed_club", Mock(side_effect=RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        signup_admin("Grader Club", "g@example.com", PASSWORD)
    assert not Organization.objects.exists() and not User.objects.exists()


def test_player_signup_creates_player():
    org = Organization.objects.create(name="A")
    user = signup_player(org, "Pat Lee", "pat@example.com", PASSWORD)
    assert not user.is_admin and not user.is_staff and user.organization == org
    assert user.player.name == "Pat Lee" and user.player.organization == org
    assert user.player.email == "pat@example.com"


def test_player_signup_links_existing_player():
    org = Organization.objects.create(name="A")
    existing = Player.objects.create(organization=org, name="Pat Lee", email="pat@example.com")
    user = signup_player(org, "Patricia", "PAT@example.com", PASSWORD)
    existing.refresh_from_db()
    assert existing.user == user and Player.objects.count() == 1 and existing.name == "Pat Lee"


def test_new_club_sees_only_its_own_events(client):
    a = signup_admin("Club A", "a@example.com", PASSWORD)
    b = signup_admin("Club B", "b@example.com", PASSWORD)
    client.force_login(a)
    html = client.get("/events/").content.decode()
    other = Event.objects.filter(organization=b.organization).first()
    assert "Spring Tuesday League" in html
    assert f"/events/{other.pk}/" not in html
    assert client.get(f"/events/{other.pk}/schedule/").status_code in (403, 404)
