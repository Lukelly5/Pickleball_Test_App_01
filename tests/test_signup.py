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


# --- Pages ----------------------------------------------------------------


def _post(client, url="/signup/", **data):
    return client.post(url, {"password": PASSWORD, **data}, follow=True)


def test_signup_page_and_login_link(client):
    assert 'href="/signup/"' in client.get("/login/").content.decode()
    html = client.get("/signup/").content.decode()
    assert "Create your account" in html and "I run a league" in html and "I&#x27;m a player" in html
    assert 'href="/login/"' in html


def test_admin_signup_logs_in_and_lands_on_events(client):
    r = _post(client, role="admin", club_name="Grader Club", email="g@example.com")
    assert r.redirect_chain[-1][0] == "/events/" and "Spring Tuesday League" in r.content.decode()
    assert not User.objects.get(email="g@example.com").is_staff


def test_player_signup_without_link_joins_demo_club(client):
    demo = Organization.objects.create(name="Waco Regional (Demo)")
    r = _post(client, role="player", name="Pat Lee", email="pat@example.com")
    assert r.redirect_chain[-1][0] == "/me/"
    assert User.objects.get(email="pat@example.com").organization == demo


def test_player_signup_without_demo_club_asks_for_link(client):
    html = _post(client, role="player", name="Pat", email="p@example.com").content.decode()
    assert "Ask your league for its join link." in html and not User.objects.exists()


def test_join_link_locks_player_and_names_club(client):
    org = Organization.objects.create(name="Club A")
    html = client.get(f"/join/{org.join_code}/").content.decode()
    assert "Join Club A" in html and "I run a league" not in html
    _post(client, f"/join/{org.join_code}/", role="admin", club_name="Sneaky", name="Pat", email="p@example.com")
    user = User.objects.get(email="p@example.com")
    assert user.organization == org and not user.is_admin
    assert not Organization.objects.filter(name="Sneaky").exists()


def test_join_bad_code_404(client):
    assert client.get("/join/nope/").status_code == 404


def test_existing_email_shows_log_in_link(client):
    User.objects.create_user("g@example.com", "x")
    html = _post(client, role="admin", club_name="New", email="G@example.com").content.decode()
    assert "You already have an account." in html and "Log in</a> instead." in html
    assert not Organization.objects.exists()


def test_duplicate_club_name_shows_error(client):
    Organization.objects.create(name="Grader Club")
    html = _post(client, role="admin", club_name="GRADER CLUB", email="g@example.com").content.decode()
    assert "A club with that name already exists." in html and not User.objects.exists()


def test_weak_password_rejected(client):
    r = client.post("/signup/", {"role": "admin", "club_name": "New", "email": "g@example.com", "password": "123"})
    assert r.status_code == 200 and not User.objects.exists() and not Organization.objects.exists()


def test_missing_role_fields(client):
    html = _post(client, role="admin", email="g@example.com").content.decode()
    assert "Enter your club&#x27;s name." in html
    html = _post(client, role="player", email="g@example.com").content.decode()
    assert "Enter your name." in html
    assert not User.objects.exists()


def test_logged_in_user_skips_signup(client):
    client.force_login(User.objects.create_user("a@example.com", "x"))
    assert client.get("/signup/").status_code == 302
    org = Organization.objects.create(name="A")
    assert client.get(f"/join/{org.join_code}/").status_code == 302


def test_admin_signup_rolls_back_half_built_demo_events(monkeypatch):
    # Fail partway through seeding: the league is already built when the tournament's pools fail.
    monkeypatch.setattr("league.demo.pools.set_pool_count", Mock(side_effect=RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        signup_admin("Grader Club", "g@example.com", PASSWORD)
    assert not Event.objects.exists() and not Player.objects.exists()
    assert not Organization.objects.exists() and not User.objects.exists()


def test_lost_race_for_email_still_offers_log_in(client, monkeypatch):
    from accounts.signup import EXISTING_ACCOUNT

    monkeypatch.setattr("accounts.views.signup_admin", Mock(side_effect=SignupError(EXISTING_ACCOUNT)))
    html = _post(client, role="admin", club_name="New", email="g@example.com").content.decode()
    assert "You already have an account." in html and "Log in</a> instead." in html


def test_player_option_says_it_joins_the_demo_club(client):
    assert "joins the demo club" in client.get("/signup/").content.decode()
    org = Organization.objects.create(name="Club A")
    assert "joins the demo club" not in client.get(f"/join/{org.join_code}/").content.decode()
