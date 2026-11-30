"""The Bracket tab's admin actions. (The page view itself arrives with the Bracket tab.)"""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required
from ui.nav import optional_reverse

from .bracket_fill import start_bracket_now
from .models import Flight
from .preview_views import preview_event
from .score_errors import ScoreRefused


def start_confirm_text(flight: Flight) -> str:
    return f"Start the {flight.name} bracket now? Unplayed pool games will be cancelled."


def _bracket_url(event, flight: Flight, confirm: bool = False) -> str:
    base = optional_reverse("event_bracket", event.pk) or reverse("event_schedule", args=[event.pk])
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
