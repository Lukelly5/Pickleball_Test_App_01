"""Standings and Teams tabs of the event page and the share link."""

from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required
from accounts.roles import player_for

from .event_views import (
    _frame,
    _my_team_ids,
    _noindex,
    _render,
    draft_guard,
    member_event,
    shared_event,
)
from .filters import filter_options, read_filters
from .models import Event, Team
from .standings import has_scores, standings
from .team_edits import TeamEditRefused, remaining_games, withdraw_team
from .teams_page import teams_page


def render_standings(request, event, *, token: str | None = None):
    today = timezone.localdate()
    division, flight = read_filters(event, request.GET)
    divisions, flights = filter_options(event, division)
    url = (
        reverse("share_standings", args=[token])
        if token
        else reverse("event_standings", args=[event.pk])
    )
    context = {
        **_frame(request, event, "standings", token),
        "tables": standings(event, division, flight, _my_team_ids(request, event, token), today),
        "empty": not has_scores(event, today),
        "divisions": divisions,
        "flights": flights,
        "division": division,
        "flight": flight,
        "url": url,
    }
    return _render(
        request, "league/event/standings.html", "league/event/_standings_body.html", context
    )


@login_required
def event_standings(request, pk: int):
    event = member_event(request, pk)
    return draft_guard(request, event) or render_standings(request, event)


def render_teams(request, event, *, token: str | None = None, confirm_team=None):
    today = timezone.localdate()
    division, flight = read_filters(event, request.GET or request.POST)
    divisions, flights = filter_options(event, division)
    url = (
        reverse("share_teams", args=[token]) if token else reverse("event_teams", args=[event.pk])
    )
    context = {
        **_frame(request, event, "teams", token),
        "flight_teams": teams_page(event, division, flight, today, timezone.now()),
        "divisions": divisions,
        "flights": flights,
        "division": division,
        "flight": flight,
        "url": url,
        "confirm_team": confirm_team,
        "confirm_remaining": remaining_games(confirm_team) if confirm_team else 0,
    }
    return _render(request, "league/event/teams.html", "league/event/_teams_body.html", context)


@login_required
def event_teams(request, pk: int):
    event = member_event(request, pk)
    return draft_guard(request, event) or render_teams(request, event)


@admin_required
@require_POST
def team_withdraw(request, pk: int, team_pk: int):
    event = member_event(request, pk)
    if redirect_to_preview := draft_guard(request, event):
        return redirect_to_preview
    team = get_object_or_404(Team, pk=team_pk, flight__division__event=event)
    try:
        if request.POST.get("confirm") != "1":
            # Refuse up front rather than ask about a withdraw that can't happen.
            if event.status != Event.Status.PUBLISHED:
                raise TeamEditRefused("This league isn't published.")
            if team.withdrawn_at:
                raise TeamEditRefused(f"{team.name} is already withdrawn.")
            return render_teams(request, event, confirm_team=team)
        forfeited = withdraw_team(event, team.pk, request.user, timezone.now())
    except TeamEditRefused as exc:
        messages.error(request, str(exc))
    else:
        text = f"{team.name} withdrawn"
        if forfeited:
            text += f" · {forfeited} {'game' if forfeited == 1 else 'games'} forfeited"
        messages.success(request, text)
    filters = {k: v for k in ("division", "flight") if (v := request.POST.get(k))}
    query = f"?{urlencode(filters)}" if filters else ""
    return redirect(reverse("event_teams", args=[event.pk]) + query)


def share_standings(request, token: str):
    event = shared_event(token)
    return _noindex(render_standings(request, event, token=token))


def share_teams(request, token: str):
    event = shared_event(token)
    return _noindex(render_teams(request, event, token=token))


@login_required
def my_standings(request):
    """The player's Standings tab: straight to the event when there is one, else a picker."""
    player = player_for(request.user)
    teams = []
    if player is not None:
        teams = (
            Team.objects.filter(
                members__player=player,
                flight__division__event__organization=request.user.organization,
                flight__division__event__status__in=(
                    Event.Status.PUBLISHED,
                    Event.Status.COMPLETED,
                ),
            )
            .select_related("flight__division__event")
            .order_by("flight__division__event__name", "flight__division__event_id", "flight_id")
            .distinct()
        )
    by_event: dict[int, dict] = {}
    for team in teams:
        event = team.flight.division.event
        entry = by_event.setdefault(event.pk, {"event": event, "flights": []})
        entry["flights"].append(team.flight)
    entries = list(by_event.values())
    if len(entries) == 1:
        entry = entries[0]
        url = reverse("event_standings", args=[entry["event"].pk])
        if len(entry["flights"]) == 1:
            url += "?" + urlencode({"flight": entry["flights"][0].pk})
        return redirect(url)
    for entry in entries:
        entry["flight_names"] = ", ".join(f.name for f in entry["flights"])
    return render(request, "league/my_standings.html", {"entries": entries})
