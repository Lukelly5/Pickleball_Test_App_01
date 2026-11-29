from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404


def admin_required(view):
    """League Admins only. Anonymous users go to log in; other users get a 403."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_admin:
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return login_required(wrapped)


def org_required(view):
    """Inside admin_required: an admin with no organization (a superuser) gets a 404."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.user.organization_id is None:
            raise Http404
        return view(request, *args, **kwargs)

    return wrapped
