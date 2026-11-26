"""Standings and Teams tabs of the event page and the share link."""

from django.contrib.auth.decorators import login_required
from django.urls import reverse
from django.utils import timezone

from .event_views import (
    _frame,
    _my_team_ids,
    _noindex,
    _render,
    draft_guard,
    member_event,
    render_coming_soon,
    shared_event,
)
from .filters import filter_options, read_filters
from .standings import has_scores, standings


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


@login_required
def event_teams(request, pk: int):
    event = member_event(request, pk)
    return draft_guard(request, event) or render_coming_soon(request, event, "teams")


def share_standings(request, token: str):
    event = shared_event(token)
    return _noindex(render_standings(request, event, token=token))


def share_teams(request, token: str):
    event = shared_event(token)
    return _noindex(render_coming_soon(request, event, "teams", token=token))
