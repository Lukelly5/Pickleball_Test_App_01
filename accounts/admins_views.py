"""P10 Admins: who can run the league, and admin invites (spec §6)."""
from django import forms
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from league.models import Invite

from .invites import invite_url
from .models import User
from .people import PeopleError, add_admin, cancel_admin_invite, remove_admin
from .permissions import admin_required, org_required
from .roles import player_for


class AdminEmailForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"autocapitalize": "none"}))


def _page(request, form):
    org = request.user.organization
    admins = User.objects.filter(organization=org, is_admin=True).order_by("email")
    rows = []
    for user in admins:
        player = player_for(user)
        rows.append({"user": user, "name": player.name if player else user.email})
    invites = Invite.objects.filter(
        organization=org, role=Invite.Role.ADMIN, accepted_at=None, expires_at__gt=timezone.now()
    ).order_by("-created_at", "-pk")
    pending = [{"invite": i, "url": invite_url(request, i)} for i in invites]
    context = {"form": form, "admins": rows, "pending": pending, "last_admin": len(rows) == 1}
    return render(request, "accounts/admins/list.html", context)


@admin_required
@org_required
def admin_list(request):
    return _page(request, AdminEmailForm())


@admin_required
@org_required
@require_POST
def admin_add(request):
    form = AdminEmailForm(request.POST)
    if not form.is_valid():
        return _page(request, form)
    email = form.cleaned_data["email"].strip()
    try:
        outcome, _invite = add_admin(request, request.user.organization, email, request.user)
    except PeopleError as error:
        messages.error(request, str(error))
    else:
        if outcome == "invited" and _invite.mail_failed:
            messages.error(request, "Couldn't send the email. Copy the link instead.")
            return redirect("admin_list")
        messages.success(
            request,
            {
                "promoted": f"{email} is now an admin.",
                "already": f"{email} is already an admin.",
                "invited": f"Invite sent to {email}.",
            }[outcome],
        )
    return redirect("admin_list")


@admin_required
@org_required
@require_POST
def admin_remove(request, user_pk: int):
    try:
        remove_admin(request.user.organization, user_pk)
    except User.DoesNotExist:
        raise Http404 from None
    except PeopleError as error:
        messages.error(request, str(error))
        return redirect("admin_list")
    if user_pk == request.user.pk:
        messages.success(request, "You're no longer an admin.")
        return redirect("home")
    return redirect("admin_list")


@admin_required
@org_required
@require_POST
def admin_invite_cancel(request, pk: int):
    try:
        cancel_admin_invite(request.user.organization, pk)
    except Invite.DoesNotExist:
        raise Http404 from None
    return redirect("admin_list")
