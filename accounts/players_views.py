"""P9 Players: the organization's player directory (spec §6)."""
from django.db import transaction
from django.db.models import Prefetch, Q
from django.db.models.functions import Lower
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_http_methods

from league.models import Event, Invite, Player, Team

from .people import STATUS_LABELS, account_statuses, link_matching_users
from .people_forms import PlayerForm
from .permissions import admin_required


def _is_htmx(request) -> bool:
    # htmx's history-restore request also sends HX-Request; it needs the whole page.
    return bool(request.headers.get("HX-Request")) and not request.headers.get(
        "HX-History-Restore-Request"
    )


def _respond(request, template, partial, context):
    response = render(request, partial if _is_htmx(request) else template, context)
    patch_vary_headers(response, ["HX-Request", "HX-History-Restore-Request"])
    return response


def _team_rows(player) -> list[dict]:
    teams = sorted(
        player.teams.all(),
        key=lambda t: (t.flight.division.event.start_date, t.flight.division.event.pk),
        reverse=True,
    )
    return [
        {
            "label": f"{t.name} · {t.flight.division.event.name}",
            "muted": bool(t.withdrawn_at)
            or t.flight.division.event.status == Event.Status.COMPLETED,
        }
        for t in teams
    ]


def _rows(org, q: str) -> list[Player]:
    players = Player.objects.filter(organization=org)
    if q:
        players = players.filter(Q(name__icontains=q) | Q(email__icontains=q))
    players = list(
        players.order_by(Lower("name"), "pk").prefetch_related(
            Prefetch(
                "teams",
                queryset=Team.objects.select_related("flight__division__event"),
            )
        )
    )
    link_matching_users(players)
    statuses = account_statuses(players, timezone.now())
    for player in players:
        player.status = statuses[player.pk]
        player.status_label = STATUS_LABELS[player.status]
        player.team_rows = _team_rows(player)
    return players


@admin_required
def player_list(request):
    q = request.GET.get("q", "").strip()
    context = {"players": _rows(request.user.organization, q), "q": q}
    return _respond(request, "accounts/players/list.html", "accounts/players/_rows.html", context)


def _form_view(request, instance):
    org = request.user.organization
    posted = request.method == "POST"
    form = PlayerForm(request.POST if posted else None, org=org, instance=instance)
    if posted and form.is_valid():
        with transaction.atomic():
            _save(org, form, instance)
        if _is_htmx(request):
            response = HttpResponse()
            response["HX-Redirect"] = reverse("player_list")
            return response
        return redirect("player_list")
    context = {"form": form, "player": instance, "live": _is_htmx(request)}
    return _respond(request, "accounts/players/form_page.html", "accounts/players/_form.html", context)


def _save(org, form, instance):
    name, email = form.cleaned_data["name"], form.cleaned_data["email"]
    if instance is None:
        player = Player.objects.create(organization=org, name=name, email=email)
    else:
        player, old_email = instance, instance.email
        player.name, player.email = name, email
        player.save(update_fields=["name", "email"])
        if old_email and old_email.lower() != email.lower() and not player.user_id:
            _expire_open_invites(org, player, old_email)
    link_matching_users([player])


def _expire_open_invites(org, player, old_email):
    now = timezone.now()
    Invite.objects.filter(
        Q(player=player) | Q(email__iexact=old_email, role=Invite.Role.PLAYER),
        organization=org,
        accepted_at=None,
        expires_at__gt=now,
    ).update(expires_at=now)


@admin_required
@require_http_methods(["GET", "POST"])
def player_create(request):
    return _form_view(request, None)


@admin_required
@require_http_methods(["GET", "POST"])
def player_edit(request, pk: int):
    player = get_object_or_404(Player, pk=pk, organization=request.user.organization)
    return _form_view(request, player)
