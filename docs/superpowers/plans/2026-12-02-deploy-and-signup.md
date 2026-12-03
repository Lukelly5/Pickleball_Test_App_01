# Deploy (Render) and Self Sign-up Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Graders can open a Render URL, sign up as an admin (their own club, pre-loaded with demo events) or as a player (joining a club), and use the app without touching each other's data.

**Architecture:** The data-building half of `seed_demo` moves into `league/demo.py`, so the command and admin sign-up share it. Sign-up is its own small slice in `accounts/` (a service module, a form, two views, one template), plus a `join_code` on `Organization`. Production settings are read from environment variables in `config/settings.py`. `render.yaml` and `build.sh` build a freshly seeded SQLite database on every deploy.

**Tech Stack:** Django 6.1, Python 3.13, SQLite, pytest + pytest-django, django-tailwind-cli, WhiteNoise, gunicorn, Render free tier.

**Spec:** `docs/superpowers/specs/2026-12-02-deploy-and-signup-design.md`

## Global Constraints

- Run Python and pytest through `.venv` (`.venv/Scripts/python -m pytest`), not system Python.
- Sign-up never sets `is_staff` or `is_superuser`. Only the `seed_demo` command creates a staff or superuser login (`admin@example.com`).
- `Organization.name` is unique; club names are compared case-insensitively on sign-up. `Player` email is unique per organization.
- Emails are compared case-insensitively (`email__iexact`) everywhere in sign-up.
- Match/TeamMember FKs use `on_delete=RESTRICT`: catch `RestrictedError`, not `ProtectedError`.
- On SQLite `select_for_update()` is a no-op, so the A13 setup/score lock doesn't truly hold. Accepted for the demo; don't try to fix it here.
- `seed_demo` keeps its current behaviour, flags (`--reset`, `--force`, `--tonight`), output strings and all of `tests/test_seed.py`.
- The shared demo club's name stays `"Waco Regional (Demo)"`. Demo logins: `admin@example.com` / `player@example.com`, password `pickleball`.
- Email stays on the console backend. No SMTP, Postgres, captcha, rate limiting or email verification.
- Templates follow the existing Stryde look: extend `base_public.html` and reuse `components/form_field.html`, `components/form_errors.html` and `components/copy_field.html`, as `registration/login.html` does.
- Rebuild CSS with `.venv/Scripts/python manage.py tailwind build` after adding Tailwind classes, then hard-reload (a cached `stryde.css` hides changes).

## Review Focus

1. **Sign-up when the email already belongs to a user, in any letter case** (`Admin@Example.com`). Expect the "You already have an account" message, a Log in link, and no new `Organization`, `User` or `Player`. Pinned in Task 3 (`test_signup_existing_email_any_case_creates_nothing`).
2. **A failure part-way through admin sign-up** (for example, seeding raises). Expect nothing to be left behind: no orphan club, and no user without a club. Pinned in Task 3 (`test_admin_signup_rolls_back_when_seeding_fails`).
3. **Two clubs whose demo events have the same names** ("Spring Tuesday League" in each). Each admin sees only their own events, and the other club's event URLs give 404 or 403. Pinned in Task 3 (`test_new_club_sees_only_its_own_events`).
4. **A player signing up with an email that matches a seeded, unlinked `Player` in the shared demo club.** Expect the existing `Player` to be linked rather than a second one created (a duplicate would break the per-club email constraint). Pinned in Task 3 (`test_player_signup_links_existing_player`).
5. **A production boot missing `DJANGO_SECRET_KEY`.** Expect startup to fail loudly with a message naming the variable, not a silent fallback to the dev key. Pinned in Task 5 (`test_production_requires_secret_key`).

---

## File Structure

| File | Responsibility |
|---|---|
| `league/demo.py` (new) | Build the demo league and tournament for any org; re-date the league; `seed_club(org)` |
| `league/management/commands/seed_demo.py` | The command: shared club, demo logins, people demo. Calls `league/demo.py` |
| `accounts/models.py` | `Organization.join_code` |
| `accounts/migrations/0002_organization_join_code.py` (new) | Add the field, fill existing rows, make it unique |
| `accounts/signup.py` (new) | `signup_admin`, `signup_player`, `SignupError`: the transactional work |
| `accounts/signup_forms.py` (new) | `SignupForm`: validation and error copy |
| `accounts/views.py`, `accounts/urls.py` | `signup` and `join` views and their routes |
| `templates/registration/signup.html` (new) | The sign-up page (both modes) |
| `templates/registration/login.html` | "Sign up" link |
| `accounts/players_views.py`, `templates/accounts/players/list.html` | The club join link with a Copy button |
| `config/settings.py` | Environment-driven production settings, WhiteNoise, logging |
| `pyproject.toml`, `requirements.txt` (new), `render.yaml` (new), `build.sh` (new), `.gitignore`, `README.md` | Deployment |
| `tests/test_demo.py`, `tests/test_join_code.py`, `tests/test_signup.py`, `tests/test_prod_settings.py` (new) | Tests |

---

### Task 1: Extract reusable demo data (`league/demo.py`)

**Files:**
- Create: `league/demo.py`
- Modify: `league/management/commands/seed_demo.py`
- Test: `tests/test_demo.py` (new); `tests/test_seed.py` must pass unchanged

**Interfaces:**
- Produces:
  - `ORG_NAME = "Waco Regional (Demo)"` and `LEAGUE_NAME = "Spring Tuesday League"`, moved here. `seed_demo` imports them, and they stay importable from the command module.
  - `@dataclass(frozen=True) class DemoEvents: league: Event; tournament: Event; games: int; two_flight_player: Player`. `two_flight_player` is the Intermediate division's player who is on both the Men's and the Mixed flight (the command gives that player the `player@example.com` login).
  - `build_demo_events(org: Organization) -> DemoEvents`: creates the league (start 2027-03-02, 6 courts, `setup_step=5`, 4 weeks, 3 divisions × Men's + Mixed per `LEAGUE_DIVISIONS`, every flight `[2, 2, 2, 2]`) and the tournament (exactly as in `_seed` today), generates both schedules, publishes the league and calls `ensure_share_token()`. It creates no `User`, no `Invite`, and no player emails.
  - `redate_league(league: Event) -> None`: today's `_redate_league` logic (Week 2 = `timezone.localdate()`, `start_date` a week earlier).
  - `seed_club(org: Organization) -> DemoEvents`: `build_demo_events(org)`, then `redate_league(result.league)`. This is what sign-up calls.

- [ ] **Step 1: Write the failing tests** in `tests/test_demo.py`

```python
pytestmark = pytest.mark.django_db

def test_seed_club_builds_both_events_for_that_org():
    org = Organization.objects.create(name="Grader Club")
    result = seed_club(org)
    assert set(Event.objects.filter(organization=org).values_list("name", flat=True)) == {
        "Spring Tuesday League", "March Madness Shootout"}
    assert result.league.status == Event.Status.PUBLISHED and result.league.share_token
    assert result.tournament.status == Event.Status.DRAFT
    assert Match.objects.filter(flight__division__event__organization=org).count() == 128 == result.games

def test_seed_club_dates_week_2_today():
    result = seed_club(Organization.objects.create(name="Grader Club"))
    assert result.league.weeks.get(number=2).date == timezone.localdate()

def test_seed_club_creates_no_logins_invites_or_emails():
    org = Organization.objects.create(name="Grader Club")
    seed_club(org)
    assert User.objects.count() == 0 and Invite.objects.count() == 0
    assert not Player.objects.filter(organization=org).exclude(email="").exists()

def test_two_flight_player_is_on_two_intermediate_flights():
    result = seed_club(Organization.objects.create(name="Grader Club"))
    teams = result.two_flight_player.teams.all()
    assert teams.count() == 2 and {t.flight.division.level for t in teams} == {"intermediate"}

def test_two_clubs_can_both_be_seeded():
    seed_club(Organization.objects.create(name="A"))
    seed_club(Organization.objects.create(name="B"))
    assert Event.objects.count() == 4
```

- [ ] **Step 2: Run them and check they fail**

Run: `.venv/Scripts/python -m pytest tests/test_demo.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'league.demo'`

- [ ] **Step 3: Move the building code into `league/demo.py`**

Move `FIRST_NAMES`, `LAST_NAMES`, `TEAM_NAMES`, `LEAGUE_DIVISIONS` and the `_new_player` / `_flight` helpers there. Keep player-name generation per call: use a small builder object or a counter passed through, not module-level state, so two clubs both get "Alex Adams" first. In the command, `_seed` becomes: create org → admin login → `events = build_demo_events(org)` → `_player_login(events.two_flight_player)` → `_people_demo()` → print the same "Seeded 2 events, 7 flights, {games} games…" line. `--tonight` calls `demo.redate_league`. Keep `_people_demo` and `_player_login` in the command.

Order matters for `_people_demo`: it picks the org's first two players by `pk` (Beginner players) to give emails. That's still true after the move, because the league is built before the tournament.

- [ ] **Step 4: Run the new tests and the existing seed tests**

Run: `.venv/Scripts/python -m pytest tests/test_demo.py tests/test_seed.py -q`
Expected: all pass (`test_seed.py` unchanged)

- [ ] **Step 5: Commit**

```bash
git add league/demo.py league/management/commands/seed_demo.py tests/test_demo.py
git commit -m "refactor(seed): move demo event building into league.demo for reuse"
```

---

### Task 2: Club join code

**Files:**
- Modify: `accounts/models.py`, `accounts/players_views.py` (`player_list`), `templates/accounts/players/list.html`
- Create: `accounts/migrations/0002_organization_join_code.py`
- Test: `tests/test_join_code.py` (new)

**Interfaces:**
- Produces: `accounts.models.new_join_code() -> str` (`secrets.token_urlsafe(16)`), and `Organization.join_code = CharField(max_length=32, unique=True, default=new_join_code, editable=False)`. Don't import `league.models.new_token`, since `accounts` must not import `league` at model load.
- Produces: the Players page context key `join_url` (absolute URL of `reverse("join", args=[org.join_code])`). The `join` route itself arrives in Task 4. Until then the page builds the URL by string (`f"/join/{code}/"` via `request.build_absolute_uri`). Task 4 switches it to `reverse("join", ...)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_new_orgs_get_distinct_url_safe_join_codes():
    a, b = Organization.objects.create(name="A"), Organization.objects.create(name="B")
    assert a.join_code and a.join_code != b.join_code
    assert re.fullmatch(r"[A-Za-z0-9_-]+", a.join_code)

def test_players_page_shows_copyable_join_link(client):
    org = Organization.objects.create(name="A")
    admin = User.objects.create_user("a@example.com", "x", organization=org, is_admin=True)
    client.force_login(admin)
    html = client.get("/players/").content.decode()
    assert f"http://testserver/join/{org.join_code}/" in html
    assert "Club join link" in html and ">Copy<" in html
```

- [ ] **Step 2: Run them and check they fail**

Run: `.venv/Scripts/python -m pytest tests/test_join_code.py -q`
Expected: FAIL (`Organization` has no `join_code`)

- [ ] **Step 3: Add the field and a three-step migration**

Migration `0002`: (1) `AddField` with `null=True`, no unique constraint; (2) `RunPython` that sets `new_join_code()` on every existing row (reverse: noop); (3) `AlterField` to the final unique, non-null definition. `makemigrations` alone would give every existing row the same default and fail the unique constraint, so write the steps by hand.

- [ ] **Step 4: Show the link on Players**

In `list.html`, above the search form, add a `card mb-4 grid gap-2 p-4` with `<p class="text-sm text-muted-foreground">Players who sign up with this link join your club.</p>` and `{% include "components/copy_field.html" with id="join-link" value=join_url label="Club join link" only %}`, under the heading text "Club join link". Only the full page shows it; the htmx `_rows.html` partial doesn't change.

- [ ] **Step 5: Run the tests and check they pass**

Run: `.venv/Scripts/python -m pytest tests/test_join_code.py tests/test_players_page.py -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add accounts/models.py accounts/migrations/0002_organization_join_code.py accounts/players_views.py templates/accounts/players/list.html tests/test_join_code.py
git commit -m "feat(accounts): club join code with a copyable link on Players"
```

---

### Task 3: Sign-up services (`accounts/signup.py`)

**Files:**
- Create: `accounts/signup.py`
- Test: `tests/test_signup.py` (new; the service tests live here, and Task 4 adds the view tests to the same file)

**Interfaces:**
- Consumes: `league.demo.seed_club(org)`, `league.demo.ORG_NAME` (Task 1).
- Produces:
  - `class SignupError(Exception)`, with a user-facing message.
  - `signup_admin(club_name: str, email: str, password: str) -> User`. In one `transaction.atomic()`: raise `SignupError("You already have an account.")` if a `User` has the email (iexact); raise `SignupError("A club with that name already exists.")` if an `Organization` has the name (iexact, after `.strip()`); create the org; create the `User` with `organization=org, is_admin=True` (staff and superuser stay False); call `seed_club(org)`. If anything raises, all of it rolls back.
  - `signup_player(org: Organization, name: str, email: str, password: str) -> User`. In one `transaction.atomic()`: the same existing-email check; create the `User` with `organization=org, is_admin=False`; if `org` has a `Player` with that email (iexact) and `user` is None, set its `user`; otherwise create `Player(organization=org, name=name, email=email, user=user)`. Leave any open `Invite` alone.
  - `demo_club() -> Organization | None`: `Organization.objects.filter(name=ORG_NAME).first()`.
  - Neither function checks password strength. The form does (Task 4).

- [ ] **Step 1: Write the failing tests**

```python
pytestmark = pytest.mark.django_db

def test_admin_signup_creates_club_admin_and_demo_events():
    user = signup_admin("Grader Club", "g@example.com", "Rally-Point-77")
    assert user.is_admin and not user.is_staff and not user.is_superuser
    assert user.organization.name == "Grader Club" and user.check_password("Rally-Point-77")
    assert Event.objects.filter(organization=user.organization).count() == 2

def test_admin_signup_duplicate_club_name_any_case():
    Organization.objects.create(name="Grader Club")
    with pytest.raises(SignupError, match="A club with that name already exists."):
        signup_admin("grader club", "g@example.com", "Rally-Point-77")
    assert not User.objects.exists()

def test_signup_existing_email_any_case_creates_nothing():
    org = Organization.objects.create(name="A")
    User.objects.create_user("admin@example.com", "x")
    with pytest.raises(SignupError, match="You already have an account."):
        signup_admin("New Club", "Admin@Example.com", "Rally-Point-77")
    with pytest.raises(SignupError, match="You already have an account."):
        signup_player(org, "Pat", "ADMIN@example.com", "Rally-Point-77")
    assert Organization.objects.count() == 1 and User.objects.count() == 1 and not Player.objects.exists()

def test_admin_signup_rolls_back_when_seeding_fails(monkeypatch):
    monkeypatch.setattr("accounts.signup.seed_club", Mock(side_effect=RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        signup_admin("Grader Club", "g@example.com", "Rally-Point-77")
    assert not Organization.objects.exists() and not User.objects.exists()

def test_player_signup_creates_player():
    org = Organization.objects.create(name="A")
    user = signup_player(org, "Pat Lee", "pat@example.com", "Rally-Point-77")
    assert not user.is_admin and user.organization == org
    assert user.player.name == "Pat Lee" and user.player.organization == org

def test_player_signup_links_existing_player():
    org = Organization.objects.create(name="A")
    existing = Player.objects.create(organization=org, name="Pat Lee", email="pat@example.com")
    user = signup_player(org, "Patricia", "PAT@example.com", "Rally-Point-77")
    existing.refresh_from_db()
    assert existing.user == user and Player.objects.count() == 1 and existing.name == "Pat Lee"

def test_new_club_sees_only_its_own_events(client):
    a = signup_admin("Club A", "a@example.com", "Rally-Point-77")
    b = signup_admin("Club B", "b@example.com", "Rally-Point-77")
    client.force_login(a)
    html = client.get("/events/").content.decode()
    other = Event.objects.filter(organization=b.organization).first()
    assert html.count("Spring Tuesday League") >= 1
    assert f"/events/{other.pk}/schedule/" not in html
    assert client.get(f"/events/{other.pk}/schedule/").status_code in (403, 404)
```

- [ ] **Step 2: Run them and check they fail**

Run: `.venv/Scripts/python -m pytest tests/test_signup.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'accounts.signup'`

- [ ] **Step 3: Implement `accounts/signup.py`** with the interfaces above. Import `seed_club` at module level (`from league.demo import seed_club`), so the monkeypatch target `accounts.signup.seed_club` exists. Wrap the `Organization`/`User` creates so that an `IntegrityError` from a concurrent duplicate becomes the matching `SignupError`.

- [ ] **Step 4: Run the tests and check they pass**

Run: `.venv/Scripts/python -m pytest tests/test_signup.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add accounts/signup.py tests/test_signup.py
git commit -m "feat(accounts): admin and player sign-up services"
```

---

### Task 4: Sign-up and join pages

**Files:**
- Create: `accounts/signup_forms.py`, `templates/registration/signup.html`
- Modify: `accounts/views.py`, `accounts/urls.py`, `templates/registration/login.html`, `accounts/players_views.py` (switch `join_url` to `reverse("join", ...)`)
- Test: `tests/test_signup.py` (add the view tests)

**Interfaces:**
- Consumes: `signup_admin`, `signup_player`, `SignupError`, `demo_club` (Task 3); `Organization.join_code` (Task 2).
- Produces: URL names `signup` (`/signup/`) and `join` (`/join/<str:code>/`).
- `SignupForm(data=None, *, club: Organization | None = None)`. Fields: `role` (`ChoiceField`, radio, choices `("admin", "I run a league")`, `("player", "I'm a player")`), `club_name` (max 200), `name` (max 120), `email` (`EmailField`), `password` (`PasswordInput`, `autocomplete="new-password"`). With `club` given, `role` is fixed to `"player"` (field removed or made a hidden fixed value). `clean()`:
  - admin needs `club_name` → "Enter your club's name."
  - player needs `name` → "Enter your name."
  - player with no `club` and no demo club → non-field error "There's no demo club to join right now. Ask your league for its join link."
  - existing user email (iexact) → `email` error "You already have an account." with code `"existing_account"`
  - password runs through `validate_password(password, user=User(email=email, first_name=name))`; errors go on `password`
  - duplicate club name → `club_name` error "A club with that name already exists."
  - The view also catches `SignupError` from the service (a race) and adds it as a non-field error.
- No password-confirm field. Admins aren't asked for a name (the header already falls back to the email).

- [ ] **Step 1: Write the failing view tests** (add to `tests/test_signup.py`)

```python
def test_signup_page_and_login_link(client):
    assert 'href="/signup/"' in client.get("/login/").content.decode()
    html = client.get("/signup/").content.decode()
    assert "Create your account" in html and "I run a league" in html and "I&#x27;m a player" in html

def test_admin_signup_logs_in_and_lands_on_events(client):
    r = client.post("/signup/", {"role": "admin", "club_name": "Grader Club",
                                 "email": "g@example.com", "password": "Rally-Point-77"}, follow=True)
    assert r.redirect_chain[-1][0] == "/events/" and "Spring Tuesday League" in r.content.decode()

def test_player_signup_without_link_joins_demo_club(client):
    demo = Organization.objects.create(name="Waco Regional (Demo)")
    r = client.post("/signup/", {"role": "player", "name": "Pat Lee",
                                 "email": "pat@example.com", "password": "Rally-Point-77"}, follow=True)
    assert r.redirect_chain[-1][0] == "/me/"
    assert User.objects.get(email="pat@example.com").organization == demo

def test_player_signup_without_demo_club_asks_for_link(client):
    r = client.post("/signup/", {"role": "player", "name": "Pat", "email": "p@example.com", "password": "Rally-Point-77"})
    assert "Ask your league for its join link." in r.content.decode() and not User.objects.exists()

def test_join_link_locks_player_and_names_club(client):
    org = Organization.objects.create(name="Club A")
    html = client.get(f"/join/{org.join_code}/").content.decode()
    assert "Join Club A" in html and "I run a league" not in html
    client.post(f"/join/{org.join_code}/", {"role": "admin", "club_name": "Sneaky", "name": "Pat",
                                            "email": "p@example.com", "password": "Rally-Point-77"})
    user = User.objects.get(email="p@example.com")
    assert user.organization == org and not user.is_admin
    assert not Organization.objects.filter(name="Sneaky").exists()

def test_join_bad_code_404(client):
    assert client.get("/join/nope/").status_code == 404

def test_existing_email_shows_log_in_link(client):
    User.objects.create_user("g@example.com", "x")
    html = client.post("/signup/", {"role": "admin", "club_name": "New", "email": "G@example.com",
                                    "password": "Rally-Point-77"}).content.decode()
    assert "You already have an account." in html and 'href="/login/"' in html
    assert not Organization.objects.exists()

def test_weak_password_rejected(client):
    r = client.post("/signup/", {"role": "admin", "club_name": "New", "email": "g@example.com", "password": "123"})
    assert r.status_code == 200 and not User.objects.exists()

def test_missing_role_fields(client):
    html = client.post("/signup/", {"role": "admin", "email": "g@example.com", "password": "Rally-Point-77"}).content.decode()
    assert "Enter your club&#x27;s name." in html

def test_logged_in_user_skips_signup(client):
    client.force_login(User.objects.create_user("a@example.com", "x"))
    assert client.get("/signup/").status_code == 302
    org = Organization.objects.create(name="A")
    assert client.get(f"/join/{org.join_code}/").status_code == 302
```

(My Games is `/me/`, name `my_games`.)

- [ ] **Step 2: Run them and check they fail**

Run: `.venv/Scripts/python -m pytest tests/test_signup.py -q`
Expected: the new tests FAIL (404 on `/signup/`); the Task 3 tests still pass

- [ ] **Step 3: Implement the form, views, routes and template**

Views in `accounts/views.py`: `signup(request)` and `join(request, code)` (`get_object_or_404(Organization, join_code=code)`) share one helper. A logged-in user is redirected to `home`. A valid POST calls the service, runs `login(request, user, backend="django.contrib.auth.backends.ModelBackend")` and redirects to `home`.

Template `registration/signup.html`: copy the shape of `login.html`. The heading is "Create your account", or "Join {{ club.name }}" in join mode. Show the role radios only without a club. Hide the other role's field with CSS `:has()` on the checked radio, never by removing it from the HTML; the server-side checks above are what matter. When `form.has_error("email", "existing_account")`, render `<p role="alert">You already have an account. <a href="{% url 'login' %}">Log in</a>.</p>`. Footer: "Have an account? Log in" linking to `login`.

In `login.html`, add next to "Forgot password?": `<a href="{% url 'signup' %}">Sign up</a>` (same link classes). Switch `join_url` in `player_list` to `reverse("join", args=[org.join_code])`.

- [ ] **Step 4: Run the sign-up and auth tests and check they pass**

Run: `.venv/Scripts/python -m pytest tests/test_signup.py tests/test_auth_pages.py tests/test_join_code.py -q`
Expected: PASS

- [ ] **Step 5: Build CSS and check in the browser**

Run `.venv/Scripts/python manage.py tailwind build`, then `runserver`. Sign up as an admin (lands on My Events with 2 events) and as a player through the join link copied from Players (lands on My Games). Check at phone width that the role toggle hides and shows the right field.

- [ ] **Step 6: Commit**

```bash
git add accounts/signup_forms.py accounts/views.py accounts/urls.py accounts/players_views.py templates/registration/signup.html templates/registration/login.html tests/test_signup.py
git commit -m "feat(accounts): sign-up page and club join links"
```

---

### Task 5: Production settings

**Files:**
- Modify: `config/settings.py`, `pyproject.toml`, `.gitignore`
- Create: `requirements.txt`
- Test: `tests/test_prod_settings.py` (new)

**Interfaces:**
- Produces: settings driven by environment variables:
  - `DJANGO_DEBUG` (default `"1"`)
  - `DJANGO_SECRET_KEY` (required when DEBUG is off: raise `django.core.exceptions.ImproperlyConfigured("DJANGO_SECRET_KEY must be set when DEBUG is off.")`)
  - `DJANGO_ALLOWED_HOSTS` (default `localhost,127.0.0.1`)
  - `RENDER_EXTERNAL_HOSTNAME` (when set, append it to `ALLOWED_HOSTS` and set `CSRF_TRUSTED_ORIGINS = [f"https://{host}"]`)
- When DEBUG is off: `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")`, `SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SECURE_SSL_REDIRECT = True`, and `STORAGES["staticfiles"]["BACKEND"] = "whitenoise.storage.CompressedManifestStaticFilesStorage"`. HSTS stays off (a throwaway `onrender.com` subdomain).
- Always: `STATIC_ROOT = BASE_DIR / "staticfiles"`; `"whitenoise.middleware.WhiteNoiseMiddleware"` right after `SecurityMiddleware`; `STORAGES["default"]` stays `FileSystemStorage`; a console `LOGGING` config (root handler at `INFO`, `django` logger at `INFO`). With DEBUG on, the staticfiles storage stays the default, so tests and runserver don't need `collectstatic`.
- Dependencies: `pyproject.toml` adds `"gunicorn>=23"` and `"whitenoise>=6.9"`. `requirements.txt` lists only the runtime deps: `django>=6.1,<6.2`, `django-tailwind-cli==4.8.3`, `gunicorn>=23`, `whitenoise>=6.9`.

- [ ] **Step 1: Write the failing tests.** Settings are read once at import, so each test starts a fresh Python process.

```python
ROOT = Path(__file__).resolve().parent.parent
PROBE = ("import django; django.setup(); from django.conf import settings as s; "
         "print(s.DEBUG, s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, s.SECURE_SSL_REDIRECT, "
         "'stryde.onrender.com' in s.ALLOWED_HOSTS, s.CSRF_TRUSTED_ORIGINS, "
         "'whitenoise.middleware.WhiteNoiseMiddleware' in s.MIDDLEWARE)")

def _run(**env):
    full = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings", **env}
    full.pop("DJANGO_SECRET_KEY", None) if "DJANGO_SECRET_KEY" not in env else None
    return subprocess.run([sys.executable, "-c", PROBE], cwd=ROOT, env=full, capture_output=True, text=True)

def test_production_requires_secret_key():
    r = _run(DJANGO_DEBUG="0")
    assert r.returncode != 0 and "DJANGO_SECRET_KEY must be set when DEBUG is off." in r.stderr

def test_production_settings_are_secure():
    r = _run(DJANGO_DEBUG="0", DJANGO_SECRET_KEY="x" * 50, RENDER_EXTERNAL_HOSTNAME="stryde.onrender.com")
    assert r.stdout.split() == ["False", "True", "True", "True", "True", "['https://stryde.onrender.com']", "True"]

def test_dev_defaults_still_work():
    r = _run(DJANGO_DEBUG="1")
    assert r.returncode == 0 and r.stdout.startswith("True False False False")
```

(Write `_run` cleanly; the `pop` line above only shows the intent: the secret key must be absent unless a test passes one.)

- [ ] **Step 2: Run them and check they fail**

Run: `.venv/Scripts/python -m pytest tests/test_prod_settings.py -q`
Expected: FAIL (no error without a key; cookies not secure)

- [ ] **Step 3: Install the dependencies and implement the settings**

Run: `.venv/Scripts/python -m pip install "gunicorn>=23" "whitenoise>=6.9"`. Gunicorn won't import on Windows; it only needs to install. Then edit `settings.py` as specified. Add `staticfiles/` to `.gitignore`.

- [ ] **Step 4: Run the new tests, then the full suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass (about 1,400 tests; the full run takes ~3.5 minutes)

- [ ] **Step 5: Check a production-style static build locally**

Run (bash): `DJANGO_DEBUG=0 DJANGO_SECRET_KEY=local-check .venv/Scripts/python manage.py tailwind build && DJANGO_DEBUG=0 DJANGO_SECRET_KEY=local-check .venv/Scripts/python manage.py collectstatic --noinput && DJANGO_DEBUG=0 DJANGO_SECRET_KEY=local-check .venv/Scripts/python manage.py check --deploy`
Expected: collectstatic succeeds, and `check --deploy` shows no errors (an HSTS warning `security.W004` is expected and accepted). Delete `staticfiles/` afterwards; it's ignored by git anyway.

- [ ] **Step 6: Commit**

```bash
git add config/settings.py pyproject.toml requirements.txt .gitignore tests/test_prod_settings.py
git commit -m "feat(deploy): production settings from env, WhiteNoise, logging"
```

---

### Task 6: Render Blueprint, build script and README

**Files:**
- Create: `render.yaml`, `build.sh`
- Modify: `README.md` (new "Deploy to Render" section; update "Environment variables" and "Demo data")

**Interfaces:**
- Consumes: Tasks 1–5.

- [ ] **Step 1: Write `build.sh`** (LF line endings: add `*.sh text eol=lf` to a `.gitattributes`, because Render runs it on Linux)

```bash
#!/usr/bin/env bash
set -o errexit
pip install -r requirements.txt
python manage.py tailwind build
python manage.py collectstatic --noinput
python manage.py migrate
python manage.py seed_demo --force --tonight
```

- [ ] **Step 2: Write `render.yaml`**

```yaml
services:
  - type: web
    name: stryde
    runtime: python
    plan: free
    buildCommand: bash build.sh
    startCommand: gunicorn config.wsgi --workers 2
    envVars:
      - key: PYTHON_VERSION
        value: 3.13.1
      - key: DJANGO_DEBUG
        value: "0"
      - key: DJANGO_SECRET_KEY
        generateValue: true
```

(`bash build.sh` avoids needing an executable bit set from Windows. Two workers fit the free tier's 512 MB.)

- [ ] **Step 3: Update the README**

- Add a "Deploy to Render" section: push to GitHub → Render → New → Blueprint → pick the repo. Then explain: the app sleeps after ~15 minutes idle (first visit takes ~30s); every deploy or restart wipes sign-ups and returns to the freshly seeded demo; the demo logins still work after every deploy; anyone can sign up at `/signup/` (admins get their own club with a copy of the demo league and tournament; players join the demo club, or a club through the join link on its Players page); password-reset emails go to the Render logs.
- Add `RENDER_EXTERNAL_HOSTNAME` (set by Render) to "Environment variables", and note that `DJANGO_SECRET_KEY` is required when DEBUG is off.
- Mention sign-up under "Players and admins".

- [ ] **Step 4: Check the build script locally** (Git Bash, from the project root, on a throwaway database)

Run: `cp db.sqlite3 db.backup.sqlite3 2>/dev/null; rm -f db.sqlite3; DJANGO_DEBUG=0 DJANGO_SECRET_KEY=local-check PATH=".venv/Scripts:$PATH" bash build.sh`, then restore the backup (`mv db.backup.sqlite3 db.sqlite3`) and delete `staticfiles/`.
Expected: every step succeeds, ending with the "Seeded 2 events, 7 flights, 128 games…" line. Ask the user before moving their local `db.sqlite3`, or point `build.sh` at a temp copy of the project instead.

- [ ] **Step 5: Commit**

```bash
git add render.yaml build.sh .gitattributes README.md
git commit -m "feat(deploy): Render Blueprint, build script and deploy docs"
```

- [ ] **Step 6: Deploy (the user does this)**

The user connects the repo in Render (New → Blueprint) and pushes. Then smoke-test on the live URL:
- log in as `admin@example.com`
- sign up a new admin and check that 2 events are there
- copy that club's join link and sign up a player in a private window
- check that the CSS loads (WhiteNoise) and that Tonight shows games

Creating the Render service needs the user's Render account, so don't attempt it.
