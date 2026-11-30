"""The Bracket tab (member and share link) and its admin action, Start bracket now."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required

from .bracket_fill import start_bracket_now
from .bracket_page import build_bracket_page
from .event_views import _frame, _my_team_ids, _noindex, _render, draft_guard, member_event, shared_event
from .filters import filter_options, read_filters
from .models import Flight
from .preview_views import preview_event
from .score_errors import ScoreRefused


def start_confirm_text(flight: Flight) -> str:
    return f"Start the {flight.name} bracket now? Unplayed pool games will be cancelled."


def render_bracket(request, event, *, token: str | None = None):
    if not event.is_tournament:
        raise Http404
    division, flight_pk = read_filters(event, request.GET)
    divisions, flights = filter_options(event, division)
    frame = _frame(request, event, "bracket", token)
    flight = None
    if flight_pk or flights:
        flight = Flight.objects.get(pk=flight_pk or flights[0][0])
    page = None
    if flight is not None:
        page = build_bracket_page(
            event, flight, _my_team_ids(request, event, token), admin=frame["is_admin"]
        )
        if not page.columns:
            page = None
    confirm = None
    if frame["is_admin"] and request.GET.get("confirm") == "start" and flight is not None:
        confirm = start_confirm_text(flight)
    url = reverse("share_bracket", args=[token]) if token else reverse("event_bracket", args=[event.pk])
    context = {
        **frame,
        "page": page,
        "flight_obj": flight,
        "confirm": confirm,
        "divisions": divisions,
        "flights": flights,
        "division": division,
        "flight": flight.pk if flight else None,
        "url": url,
    }
    return _render(request, "league/event/bracket.html", "league/event/_bracket_body.html", context)


@login_required
def event_bracket(request, pk: int):
    event = member_event(request, pk)
    if not event.is_tournament:
        raise Http404
    return draft_guard(request, event) or render_bracket(request, event)


def share_bracket(request, token: str):
    event = shared_event(token)
    return _noindex(render_bracket(request, event, token=token))


def _bracket_url(event, flight: Flight, confirm: bool = False) -> str:
    base = reverse("event_bracket", args=[event.pk])
    query = f"?flight={flight.pk}"
    if confirm:
        query += "&confirm=start"
    return base + query


@admin_required
@require_POST
def bracket_start(request, pk: int, flight_pk: int):
    """Confirm first (back to the Bracket tab with ?confirm=start), then cancel the
    flight's unplayed pool games and seed the bracket from the current standings."""
    event = preview_event(request, pk)
    flight = get_object_or_404(Flight, pk=flight_pk, division__event=event)
    if request.POST.get("confirm") != "1":
        return redirect(_bracket_url(event, flight, confirm=True))
    try:
        count = start_bracket_now(flight, request.user, timezone.localdate())
    except ScoreRefused as exc:
        messages.error(request, str(exc))
    else:
        cancelled = f" · {count} pool {'game' if count == 1 else 'games'} cancelled" if count else ""
        messages.success(request, f"{flight.name} bracket started{cancelled}")
    return redirect(_bracket_url(event, flight))
