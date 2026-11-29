from django.contrib.auth.decorators import login_required
from django.db.models import Count, Exists, Max, Min, OuterRef
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import admin_required
from accounts.roles import player_for
from ui.nav import optional_reverse

from .display import date_range
from .models import Event, Match
from .my_games import my_games_page


def _row_link(event) -> str | None:
    if event.status != Event.Status.DRAFT:
        return optional_reverse("event_schedule", event.pk) or optional_reverse("event_preview", event.pk)
    if event.type == Event.Type.LEAGUE:
        setup = reverse("event_setup", args=[event.pk])
        return (optional_reverse("event_preview", event.pk) or setup) if event.has_matches else setup
    return optional_reverse("event_preview", event.pk)


@admin_required
def event_list(request):
    """P2 My Events: the admin's organization's events, newest first."""
    org_id = request.user.organization_id
    events = list(
        Event.objects.filter(organization_id=org_id)
        .annotate(
            first_date=Min("weeks__date"),
            last_date=Max("weeks__date"),
            flight_count=Count("divisions__flights", distinct=True),
            has_matches=Exists(Match.objects.filter(flight__division__event=OuterRef("pk"))),
        )
        .order_by(*Event._meta.ordering)
    ) if org_id else []
    for event in events:
        event.dates = date_range(event.first_date or event.start_date, event.last_date)
        event.link = _row_link(event)
    return render(
        request,
        "league/event_list.html",
        {"events": events},
    )


@login_required
def my_games(request):
    """P11 My Games: the player's next game and a record card per team."""
    next_up, teams = my_games_page(
        player_for(request.user), request.user.organization_id, timezone.localdate()
    )
    return render(request, "league/my_games.html", {"next_up": next_up, "teams": teams})
