"""The league setup wizard: one frame, one view per step."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, RestrictedError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
import scheduler
from django.views.decorators.http import require_POST
from django.utils.safestring import mark_safe

from accounts.permissions import admin_required
from ui.nav import optional_reverse

from . import pools
from .models import Event, Flight, Match, Player, Team
from .scheduling import generate_event
from .setup_preview import fit_view, plan_views
from .setup import (
    WITHDRAW_HINT,
    completed_locked,
    published_locked,
    active_teams,
    delete_team,
    refresh_grids,
    STEP_LABELS,
    STEPS,
    SetupLocked,
    SetupMode,
    editing,
    ensure_pools,
    first_open_step,
    mark_stale,
    set_weeks,
    setup_mode,
    sync_flights,
    step_done,
)
from .setup_forms import (
    PLAN_OPTIONS,
    BasicsForm,
    FlightsForm,
    GamesForm,
    ScoringForm,
    TeamForm,
    TournamentGamesForm,
    player_text,
)


def setup_event(request, pk: int) -> Event:
    """The event, only if it is in the admin's organization."""
    return get_object_or_404(Event, pk=pk, organization=request.user.organization)


def step_url(event: Event, step: str) -> str:
    return reverse("event_setup_step", args=[event.pk, step])


def destination(event: Event, step: str, nav: str) -> str:
    """Where a successful save goes, from the posted nav value."""
    index = STEPS.index(step)
    if nav.startswith("goto:") and nav[5:] in STEPS:
        return step_url(event, nav[5:])
    if nav == "back":
        return step_url(event, STEPS[index - 1]) if index else reverse("event_list")
    return step_url(event, STEPS[min(index + 1, len(STEPS) - 1)])


def stepper_items(event: Event | None, current: str) -> list[dict]:
    done = step_done(event) if event else {}
    return [
        {
            "number": i + 1,
            "label": STEP_LABELS[step],
            "state": "current" if step == current else ("done" if done.get(step) else "upcoming"),
            "value": f"goto:{step}" if event else None,
        }
        for i, step in enumerate(STEPS)
    ]


def _mode(event: Event | None) -> SetupMode:
    return setup_mode(event) if event else "open"


def _locked(event: Event | None) -> bool:
    return _mode(event) != "open"


def _read_only(form, mode: SetupMode):
    """A completed league's form shows every field and lets none change."""
    if mode == "completed":
        for field in form.fields.values():
            field.disabled = True
    return form


def _kind(event: Event | None, kind: str = Event.Type.LEAGUE) -> str:
    """"league" or "tournament", for wording."""
    return event.type if event else kind


def _lock_message(mode: SetupMode, event: Event | None = None) -> str:
    kind = _kind(event)
    return completed_locked(kind) if mode == "completed" else published_locked(kind)


def frame_context(event: Event | None, step: str, kind: str = Event.Type.LEAGUE, **extra) -> dict:
    mode = _mode(event)
    noun = _kind(event, kind)
    return {
        "event": event,
        "step": step,
        "step_label": STEP_LABELS[step],
        "step_number": STEPS.index(step) + 1,
        "step_count": len(STEPS),
        "steps": stepper_items(event, step),
        "new": event is None,
        "mode": mode,
        "locked": mode != "open",
        "lock_message": _lock_message(mode, event),
        "tournament": noun == Event.Type.TOURNAMENT,
        "page_title": f"Create {noun}" if event is None else f"Edit {noun} · {event.name}",
        **extra,
    }


def _persist_locked(event: Event, step: str, form, allowed: list[str]) -> None:
    """Setup is locked: only the allowed fields are written, under the event row lock.

    Raises SetupLocked when the event is completed."""
    with editing(event, change="details") as row:
        for name in allowed:
            setattr(row, name, form.cleaned_data[name])
        row.setup_step = max(row.setup_step, STEPS.index(step) + 1)
        row.save(update_fields=[*allowed, "setup_step"])


def _error_text(exc: Exception) -> str:
    return exc.messages[0] if isinstance(exc, ValidationError) else str(exc)


def basics_step(request, event: Event | None, step: str = "basics"):
    template = "league/setup/basics.html"
    mode = _mode(event)
    locked = mode != "open"
    wanted = request.POST.get("type") or request.GET.get("type")
    kind = Event.Type.TOURNAMENT if wanted == Event.Type.TOURNAMENT else Event.Type.LEAGUE
    if request.method != "POST":
        form = _read_only(BasicsForm(instance=event, mode=mode, kind=kind), mode)
        return render(request, template, frame_context(event, step, kind=kind, form=form))
    if mode == "completed":  # Read-only: Next and Back only navigate.
        return redirect(destination(event, step, request.POST.get("nav", "next")))
    before = (
        (event.start_date, event.courts, event.weeks.count(), event.tournament_format,
         event.third_place)
        if event
        else None
    )
    title_name = event.name if event else None
    form = BasicsForm(request.POST, instance=event, mode=mode, kind=kind)
    if form.is_valid():
        try:
            if event is None:
                event = _create(request, form)
            elif locked:
                _persist_locked(event, step, form, ["name"])
            else:
                _save_basics(event, step, form, before)
        except (SetupLocked, ValidationError) as exc:
            messages.error(request, _error_text(exc))
        else:
            return redirect(destination(event, step, request.POST.get("nav", "next")))
    if event is not None and title_name is not None:
        event.name = title_name
    return render(request, template, frame_context(event, step, kind=kind, form=form))


def _create(request, form: BasicsForm) -> Event:
    with transaction.atomic():
        event = form.save(commit=False)
        event.organization = request.user.organization
        event.type = form.kind
        event.setup_step = 1
        event.save()
        set_weeks(event, form.week_count)
    return event


def _save_basics(event: Event, step: str, form: BasicsForm, before: tuple) -> None:
    with editing(event) as row:
        form.instance.setup_step = max(row.setup_step, STEPS.index(step) + 1)
        form.save()
        weeks = form.week_count
        event = form.instance
        if (event.start_date, weeks) != (before[0], before[2]):
            set_weeks(event, weeks)
        ensure_pools(event)
        after = (event.start_date, event.courts, weeks, event.tournament_format, event.third_place)
        if after != before:
            mark_stale(event)


def scoring_step(request, event: Event, step: str = "scoring"):
    template = "league/setup/scoring.html"
    mode = _mode(event)
    locked = mode != "open"
    if request.method != "POST":
        form = _read_only(ScoringForm(instance=event, locked=locked), mode)
        return render(request, template, frame_context(event, step, form=form))
    if mode == "completed":  # Read-only: Next and Back only navigate.
        return redirect(destination(event, step, request.POST.get("nav", "next")))
    form = ScoringForm(request.POST, instance=event, locked=locked)
    if form.is_valid():
        try:
            if locked:
                _persist_locked(event, step, form, ["player_score_entry"])
            else:
                with editing(event) as row:
                    form.instance.setup_step = max(row.setup_step, STEPS.index(step) + 1)
                    form.save()
        except SetupLocked as exc:
            messages.error(request, str(exc))
        else:
            return redirect(destination(event, step, request.POST.get("nav", "next")))
    return render(request, template, frame_context(event, step, form=form))


def flights_step(request, event: Event, step: str = "flights"):
    template = "league/setup/flights.html"
    locked = _locked(event)
    if request.method != "POST":
        form = FlightsForm(event=event, locked=locked)
        return render(request, template, frame_context(event, step, form=form))
    form = FlightsForm(request.POST, event=event, locked=locked)
    removing: list = []
    if form.is_valid():
        try:
            with editing(event) as row:
                removing = sync_flights(row, form.selected(), form.cleaned_data["confirm"])
                if not removing:
                    row.setup_step = max(row.setup_step, STEPS.index(step) + 1)
                    row.save(update_fields=["setup_step"])
        except SetupLocked:
            return redirect(destination(event, step, request.POST.get("nav", "next")))
        except RestrictedError:
            messages.error(
                request, "Some of those flights have games that can't be removed. Nothing was changed."
            )
        else:
            if not removing:
                return redirect(destination(event, step, request.POST.get("nav", "next")))
    # Flight names come from fixed choices (no user input), so marking them safe keeps the apostrophe literal.
    warnings = [
        mark_safe(f"Removing {flight} deletes its {n} {'team' if n == 1 else 'teams'}.")
        for flight in removing
        for n in [flight.teams.count()]
    ]
    return render(
        request,
        template,
        frame_context(
            event,
            step,
            form=form,
            warnings=warnings,
            nav=request.POST.get("nav", "next"),
        ),
    )


def _event_flights(event: Event) -> list[Flight]:
    return list(
        Flight.objects.filter(division__event=event)
        .select_related("division__event__organization")
        .order_by("division__pk", "pk")
    )


def _flight_notes(flight: Flight, uses_pools: bool = False) -> list[str]:
    teams = list(active_teams(flight).prefetch_related("members"))
    notes = []
    if len(teams) < 2:
        notes.append(f"Add at least 2 teams to {flight.name} before generating.")
    elif uses_pools and (problem := pools.pool_problem(flight)):
        notes.append(problem)
    notes += [t.roster_problem() for t in teams if not t.roster_ok()]
    return notes


def _team_of(flight: Flight, value) -> Team | None:
    """The flight's team for a posted or queried pk; junk means no team."""
    value = str(value or "")
    return flight.teams.filter(pk=int(value)).first() if value.isascii() and value.isdigit() else None


def _chosen_flight(request, flights: list[Flight]) -> Flight | None:
    wanted = request.POST.get("flight") or request.GET.get("flight") or ""
    return next((f for f in flights if str(f.pk) == wanted), flights[0] if flights else None)


def _player_options(event: Event, q: str = "", limit: int = 10) -> list[dict]:
    players = Player.objects.filter(organization=event.organization)
    if q:
        players = players.filter(Q(name__icontains=q) | Q(email__icontains=q))
    return [{"text": player_text(p)} for p in players.order_by("name", "pk")[:limit]]


def _editable(team: Team, mode: SetupMode) -> bool:
    return mode != "completed" and team.withdrawn_at is None


def _listed_teams(event: Event, flight: Flight) -> list[Team]:
    """Leagues list teams in the order added; tournaments in seed order, withdrawn teams last."""
    teams = list(flight.teams.select_related("pool").prefetch_related("members__player"))
    if event.is_tournament:
        return sorted(teams, key=lambda t: (t.withdrawn_at is not None, t.seed == 0, t.seed, t.pk))
    return sorted(teams, key=lambda t: t.pk)


def _team_context(request, event: Event, flight: Flight, form=None, team=None) -> dict:
    mode = setup_mode(event)
    # Withdrawn teams exist only once published; they stay listed, muted and not editable.
    teams = _listed_teams(event, flight)
    pool_list = list(flight.pools.all()) if event.uses_pools else []
    if form is None:
        wanted = request.GET.get("edit") or ""
        team = next((t for t in teams if str(t.pk) == wanted and _editable(t, mode)), None)
        if team or (request.GET.get("add") and mode == "open"):
            form = TeamForm(flight=flight, team=team)
    active = [t for t in teams if t.withdrawn_at is None]
    return {
        "flight": flight,
        "teams": [
            {
                "team": t,
                "editable": _editable(t, mode),
                "seed": active.index(t) + 1 if t.withdrawn_at is None else None,
                "first": bool(active) and t == active[0],
                "last": bool(active) and t == active[-1],
            }
            for t in teams
        ],
        "seeding": event.is_tournament,
        "pools": pool_list,
        "form": form,
        "editing_team": team,
        "player_options": _player_options(event, limit=50),
        "withdraw_hint": WITHDRAW_HINT,
    }


def teams_step(request, event: Event, step: str = "teams"):
    template = "league/setup/teams.html"
    flights = _event_flights(event)
    flight = _chosen_flight(request, flights)
    htmx = bool(request.headers.get("HX-Request"))

    def page(**extra):
        context = {"flights": [], "has_flights": bool(flights), "oob": htmx}
        if flight is not None:
            context["flights"] = [
                {
                    "flight": f,
                    "count": active_teams(f).count(),
                    "notes": _flight_notes(f, event.uses_pools),
                    "current": f == flight,
                }
                for f in flights
            ]
            context.update(_team_context(request, event, flight, **extra))
        return frame_context(event, step, **context)

    if request.method != "POST":
        return render(request, template, page())
    nav_only = request.POST.get("action") != "save_team"
    if flight is not None and nav_only and event.is_tournament:
        if _seeds_and_pools(request, event, flight):
            return redirect(f"{step_url(event, step)}?flight={flight.pk}")
    typed = any((request.POST.get(f) or "").strip() for f in ("name", "player1", "player2"))
    if nav_only and not typed:
        try:
            with editing(event) as row:
                row.setup_step = max(row.setup_step, STEPS.index(step) + 1)
                row.save(update_fields=["setup_step"])
        except SetupLocked:
            pass  # Navigation is never blocked.
        return redirect(destination(event, step, request.POST.get("nav", "next")))
    if flight is None:
        return redirect(step_url(event, step))
    team = _team_of(flight, request.POST.get("team"))
    form = TeamForm(request.POST, flight=flight, team=team)
    if form.is_valid():
        try:
            # Editing an existing team is allowed once published; adding one is a structure change.
            with editing(event, change="team" if team else "structure") as row:
                mode = setup_mode(row)
                if mode != "open":
                    team.refresh_from_db(fields=["withdrawn_at"])
                    if team.withdrawn_at is not None:
                        raise SetupLocked(published_locked(row.type))
                form.save()
                if mode == "open":  # Locked edits keep the team count and the games as they are.
                    if form.roster_changed:
                        mark_stale(event)
                    refresh_grids(event)
        except SetupLocked as exc:
            if nav_only:
                return redirect(destination(event, step, request.POST.get("nav", "next")))
            messages.error(request, str(exc))
        else:
            if nav_only:
                try:
                    with editing(event) as row:
                        row.setup_step = max(row.setup_step, STEPS.index(step) + 1)
                        row.save(update_fields=["setup_step"])
                except SetupLocked:
                    pass
                return redirect(destination(event, step, request.POST.get("nav", "next")))
            if htmx:
                return render(request, "league/setup/_team_list.html", page())
            return redirect(f"{step_url(event, step)}?flight={flight.pk}")
    if htmx:
        response = render(request, "league/setup/_team_row.html", page(form=form, team=team))
        response["HX-Retarget"] = "#team-row-slot"
        response["HX-Reswap"] = "innerHTML"
        return response
    return render(request, template, page(form=form, team=team))


POOLS_RANGE = "Pick between 1 and 8 pools."


def _pool_changes(request, flight: Flight) -> tuple[int | None, dict[Team, object]]:
    """A new pool count (None when unchanged), or else the teams moved to another pool."""
    current = flight.pools.count()
    raw = (request.POST.get("pools") or "").strip()
    count = int(raw) if raw.isascii() and raw.isdigit() else None
    if raw and count is not None and count != current:
        return count, {}
    by_pk = {str(p.pk): p for p in flight.pools.all()}
    moves = {}
    for team in active_teams(flight):
        pool = by_pk.get(request.POST.get(f"pool_of_{team.pk}", ""))
        if pool is not None and pool.pk != team.pool_id:
            moves[team] = pool
    return None, moves


def _seeds_and_pools(request, event: Event, flight: Flight) -> bool:
    """Apply a posted seed move, pool count or pool moves on a tournament's Teams step.

    Returns True when the post asked for one of these (stay on the page), False for plain
    navigation, which applies pool edits typed before Next but never blocks on them."""
    seed = request.POST.get("seed") or ""
    explicit = bool(seed) or request.POST.get("action") == "pools"
    team, direction = None, None
    if seed:
        pk, _, direction = seed.partition(":")
        team = _team_of(flight, pk)
        if team is None or team.withdrawn_at or direction not in ("up", "down"):
            return True
    count, moves = _pool_changes(request, flight) if event.uses_pools else (None, {})
    if count is not None and not 1 <= count <= 8:
        if explicit:
            messages.error(request, POOLS_RANGE)
        count = None
    if team is None and count is None and not moves:
        return explicit
    try:
        with editing(event) as row:
            if team is not None:
                pools.move_seed(team, direction)
            if count is not None:
                pools.set_pool_count(flight, count)
            for moved, pool in moves.items():
                pools.move_team(moved, pool)
            mark_stale(row)
    except SetupLocked as exc:
        if explicit:
            messages.error(request, str(exc))
    return explicit


@admin_required
def event_team_row(request, pk):
    event = setup_event(request, pk)
    flight = _chosen_flight(request, _event_flights(event))
    if flight is None:
        raise Http404
    team = _team_of(flight, request.GET.get("team"))
    context = _team_context(
        request, event, flight, form=TeamForm(flight=flight, team=team), team=team
    )
    return render(
        request,
        "league/setup/_team_row.html",
        {"event": event, "oob": bool(request.headers.get("HX-Request")), **context},
    )


@admin_required
@require_POST
def event_team_delete(request, pk, team_pk):
    event = setup_event(request, pk)
    team = get_object_or_404(Team, pk=team_pk, flight__division__event=event)
    flight_pk = team.flight_id
    try:
        with editing(event):
            delete_team(team)
    except SetupLocked as exc:
        messages.error(request, str(exc))
    except RestrictedError:
        messages.error(request, f"{team.name} has games that can't be removed. Nothing was changed.")
    return redirect(f"{step_url(event, 'teams')}?flight={flight_pk}")


@admin_required
def player_search(request, pk):
    event = setup_event(request, pk)
    q = request.GET.get("q") or request.GET.get("player1") or request.GET.get("player2") or ""
    return render(
        request, "league/setup/_player_options.html", {"players": _player_options(event, q.strip())}
    )


def _bracket_text(size: int) -> str:
    rounds = (size - 1).bit_length()
    return f"{size} teams · {rounds} {'round' if rounds == 1 else 'rounds'}"


def _bound_int(field, fallback: int) -> int:
    try:
        return int(field.value())
    except (TypeError, ValueError):
        return fallback


def _tournament_card(sub, view, locked: bool) -> dict:
    card = {
        "view": view,
        "straight": sub.straight,
        "inputs": not locked and view.blocker is None,
        "bracket": None,
    }
    if sub.straight:
        if view.team_count >= 2:
            card["bracket"] = _bracket_text(view.team_count)
        return card
    field = sub["games"]
    value = field.value() if sub.is_bound else (view.grid[0] if view.grid else 1)
    if not sub.is_bound and sub.round_robin:
        value = min(value, sub.round_robin[0])
    card.update({
        "games_name": field.html_name,
        "games_id": field.id_for_label,
        "games_value": value,
        "games_errors": field.errors if sub.is_bound else [],
        "round_robin": sub.round_robin[0] if sub.round_robin else None,
    })
    if "advance" in sub.fields:
        advance = sub["advance"]
        shown = advance.value() if sub.is_bound else None
        if shown in (None, ""):
            shown = advance.initial
        card.update({
            "advance_name": advance.html_name,
            "advance_id": advance.id_for_label,
            "advance_value": shown,
            "advance_errors": advance.errors if sub.is_bound else [],
        })
        size = len(sub.pool_sizes) * _bound_int(advance, sub.initial["advance"])
        if size >= 2:
            card["bracket"] = _bracket_text(size)
    return card


def _cards(form: GamesForm, views, locked: bool) -> list[dict]:
    """Template data per flight: plan radios and week cells (typed values when the form is bound)."""
    by_flight = {v.flight.pk: v for v in views}
    cards = []
    for sub in form.forms:
        view = by_flight[sub.flight.pk]
        if form.event.is_tournament:
            cards.append(_tournament_card(sub, view, locked))
            continue
        plan = sub["plan"].value() if form.bound else view.plan
        seed = view.grid or [1] * sub.weeks
        custom = plan == "custom"
        cells = []
        for week in range(1, sub.weeks + 1):
            name = f"{sub.prefix}-w{week}"
            if form.bound and custom and f"w{week}" in sub.fields:
                value, error = sub[f"w{week}"].value(), "; ".join(sub[f"w{week}"].errors)
            else:
                value, error = seed[week - 1] if week <= len(seed) else 1, ""
            shown = view.grid[week - 1] if week <= len(view.grid) else ""
            cells.append({
                "week": week, "name": name, "id": f"id_{name}", "value": value, "error": error,
                "shown": shown, "empty": week in view.empty_weeks,
            })
        cards.append({
            "view": view,
            "plan_name": sub["plan"].html_name,
            "options": [{"value": v, "label": label, "checked": v == plan} for v, label in PLAN_OPTIONS],
            "plan_errors": sub["plan"].errors,
            "cells": cells,
            "inputs": custom and not locked and view.blocker is None,
            "hidden": not locked and not (custom and view.blocker is None),
        })
    return cards


def _games_context(event: Event, form: GamesForm, step: str = "games", **extra) -> dict:
    locked = _locked(event)
    views, error = plan_views(event, form.valid_overrides())
    return frame_context(
        event,
        step,
        form=form,
        cards=_cards(form, views, locked),
        fit=fit_view(event, views, form.valid_advances()),
        dry_run_error=error,
        has_matches=Match.objects.filter(flight__division__event=event).exists(),
        **extra,
    )


def _save_games(event: Event, form: GamesForm) -> None:
    """Store each flight's plan and grid under the event lock. Raises SetupLocked."""
    with editing(event) as row:
        before = {f.flight.pk: list(f.flight.games_per_team_by_week) for f in form.forms}
        presets = False
        advancing_changed = False
        for sub in form.forms:
            plan, grid = sub.override()
            flight = sub.flight
            flight.games_plan = plan
            if plan == "custom":
                flight.games_per_team_by_week = grid
            else:
                presets = True
            fields = ["games_plan", "games_per_team_by_week"]
            advance = sub.advance_value() if isinstance(sub, TournamentGamesForm) else None
            if advance is not None and advance != flight.advance_per_pool:
                flight.advance_per_pool = advance
                fields.append("advance_per_pool")
                advancing_changed = True
            flight.save(update_fields=fields)
        if presets:
            refresh_grids(row)
        after = {
            f.pk: list(f.games_per_team_by_week)
            for f in Flight.objects.filter(division__event=row)
        }
        row.setup_step = max(row.setup_step, len(STEPS))
        row.save(update_fields=["setup_step"])
        if after != before or advancing_changed:
            mark_stale(row)


def _locked_refusal(request, event: Event):
    messages.error(request, _lock_message(setup_mode(event), event))
    return redirect(step_url(event, "games"))


def games_step(request, event: Event, step: str = "games"):
    template = "league/setup/games.html"
    if request.method != "POST":
        return render(request, template, _games_context(event, GamesForm(event), step))
    nav = request.POST.get("nav", "stay")
    if _locked(event):
        if nav == "back" or nav.startswith("goto:"):  # Navigation is never blocked.
            return redirect(destination(event, step, nav))
        return _locked_refusal(request, event)
    form = GamesForm(event, request.POST)
    if form.is_valid():
        try:
            _save_games(event, form)
        except SetupLocked as exc:
            messages.error(request, str(exc))
            return redirect(step_url(event, step))
        if nav == "back" or nav.startswith("goto:"):
            return redirect(destination(event, step, nav))
        return render(request, template, _games_context(event, GamesForm(event), step))
    return render(request, template, _games_context(event, form, step))


@admin_required
@require_POST
def event_games_preview(request, pk):
    event = setup_event(request, pk)
    locked = _locked(event)
    form = GamesForm(event, None if locked else request.POST)
    if not locked:
        form.is_valid()
    return render(request, "league/setup/_games_cards.html", _games_context(event, form))


@admin_required
@require_POST
def event_generate(request, pk):
    event = setup_event(request, pk)
    template = "league/setup/games.html"
    if _locked(event):
        return _locked_refusal(request, event)
    form = GamesForm(event, request.POST)
    if not form.is_valid():
        return render(request, template, _games_context(event, form))
    has_matches = Match.objects.filter(flight__division__event=event).exists()
    if has_matches and request.POST.get("confirm") != "1":
        return render(request, template, _games_context(event, form, confirm_needed=True))
    try:
        _save_games(event, form)
    except SetupLocked as exc:
        messages.error(request, str(exc))
        return redirect(step_url(event, "games"))
    fresh = GamesForm(event)
    views, _ = plan_views(event)
    blocker = next((v.blocker for v in views if v.blocker), None)
    try:
        if blocker:
            raise scheduler.ScheduleError(blocker)
        schedule = generate_event(event)
    except scheduler.ScheduleError as exc:
        messages.error(request, str(exc))
        return render(request, template, _games_context(event, fresh))
    games = len(schedule.matches)
    if event.is_tournament:
        _tournament_toasts(request, event, schedule, views)
    else:
        weeks = event.weeks.count()
        messages.success(
            request,
            f"Schedule drafted · {games} {'game' if games == 1 else 'games'} over "
            f"{weeks} {'week' if weeks == 1 else 'weeks'}",
        )
    return redirect(optional_reverse("event_preview", event.pk) or reverse("event_list"))


def _tournament_toasts(request, event: Event, schedule, views) -> None:
    games = len(schedule.matches)
    rounds = max((m.round_no for m in schedule.matches), default=0)
    minutes = rounds * event.fit_game_minutes
    messages.success(
        request,
        f"Schedule drafted · {games} {'game' if games == 1 else 'games'} · "
        f"{rounds} {'round' if rounds == 1 else 'rounds'} (about {scheduler.duration_text(minutes)})",
    )
    fit = fit_view(event, views)
    if fit is not None and fit.fits is False:
        messages.warning(request, fit.message)


def placeholder_step(request, event: Event, step: str):
    """Stand-in until the step is built: navigation works, nothing is saved."""
    if request.method == "POST":
        return redirect(destination(event, step, request.POST.get("nav", "next")))
    return render(
        request,
        "league/setup/placeholder.html",
        frame_context(event, step),
    )


# Step name -> view(request, event, step). Later tasks replace the placeholders.
STEP_VIEWS = {
    "basics": basics_step,
    "scoring": scoring_step,
    "flights": flights_step,
    "teams": teams_step,
    "games": games_step,
}


@admin_required
def event_create(request):
    if request.user.organization_id is None:
        raise Http404
    return basics_step(request, None)


@admin_required
def event_setup(request, pk):
    event = setup_event(request, pk)
    return redirect(step_url(event, first_open_step(event)))


@admin_required
def event_setup_step(request, pk, step):
    event = setup_event(request, pk)
    view = STEP_VIEWS.get(step)
    if view is None:
        raise Http404
    return view(request, event, step)
