"""P9 Players: the organization's player directory (spec §6)."""
from django.db import transaction
from django.db.models import Prefetch, Q
from django.db.models.functions import Lower
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_POST, require_http_methods

from league.models import Event, Invite, Player, Team

from .invites import invite_url, reset_url
from .people import STATUS_LABELS, account_statuses, invite_player, link_matching_users
from .people_forms import PlayerForm
from .permissions import admin_required, org_required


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
@org_required
def player_list(request):
    q = request.GET.get("q", "").strip()
    org = request.user.organization
    context = {
        "players": _rows(org, q),
        "q": q,
        "join_url": request.build_absolute_uri(reverse("join", args=[org.join_code])),
    }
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
@org_required
@require_http_methods(["GET", "POST"])
def player_create(request):
    return _form_view(request, None)


@admin_required
@org_required
@require_http_methods(["GET", "POST"])
def player_edit(request, pk: int):
    player = get_object_or_404(Player, pk=pk, organization=request.user.organization)
    return _form_view(request, player)


def _refuse(request, text):
    # htmx doesn't swap 4xx responses, so a refused htmx action answers 200 into #player-link.
    status = 200 if _is_htmx(request) else 400
    return HttpResponse(text, status=status, content_type="text/plain")


def _link_response(request, player, *, field_id, link_label, link_url, notice=""):
    context = {
        "player": player,
        "field_id": field_id,
        "link_label": link_label,
        "link_url": link_url,
        "notice": notice,
    }
    if _is_htmx(request):
        response = render(request, "accounts/players/_link.html", context)
        response["HX-Trigger"] = "players-changed"
        return response
    context.update(players=_rows(request.user.organization, ""), q="")
    return render(request, "accounts/players/list.html", context)


def _invite_target(request, pk):
    """The player for an invite action, plus a 400 response when an invite makes no sense."""
    player = get_object_or_404(Player, pk=pk, organization=request.user.organization)
    if not player.email:
        return player, _refuse(request, "Add an email first")
    link_matching_users([player])
    if account_statuses([player], timezone.now())[player.pk] == "active":
        return player, _refuse(request, "This player already has an account.")
    return player, None


@admin_required
@org_required
@require_POST
def player_invite(request, pk: int):
    player, refusal = _invite_target(request, pk)
    if refusal:
        return refusal
    invite = invite_player(request, player, request.user, send=True)
    return _link_response(
        request,
        player,
        field_id=f"invite-link-{player.pk}",
        link_label="Invite link",
        link_url=invite_url(request, invite),
        notice=(
            "Couldn't send the email. Copy the link instead."
            if invite.mail_failed
            else f"Invite sent to {player.email}."
        ),
    )


@admin_required
@org_required
@require_POST
def player_invite_link(request, pk: int):
    player, refusal = _invite_target(request, pk)
    if refusal:
        return refusal
    invite = invite_player(request, player, request.user, send=False)
    return _link_response(
        request,
        player,
        field_id=f"invite-link-{player.pk}",
        link_label="Invite link",
        link_url=invite_url(request, invite),
    )


@admin_required
@org_required
@require_POST
def player_reset_link(request, pk: int):
    player = get_object_or_404(Player, pk=pk, organization=request.user.organization)
    link_matching_users([player])
    if account_statuses([player], timezone.now())[player.pk] != "active" or not player.user_id:
        return _refuse(request, "Only players with an account can have a reset link.")
    return _link_response(
        request,
        player,
        field_id=f"reset-link-{player.pk}",
        link_label="Reset link",
        link_url=reset_url(request, player.user),
    )
