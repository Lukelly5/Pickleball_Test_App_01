import re

import pytest

from league.models import Event, Match
from league.scheduling import generate_event
from league.setup import COMPLETED_LOCKED, PUBLISHED_LOCKED, SetupLocked, editing, setup_mode
from tests.factories import add_flight, add_team, make_event, score

pytestmark = pytest.mark.django_db

DRAFT, PUBLISHED, COMPLETED = Event.Status.DRAFT, Event.Status.PUBLISHED, Event.Status.COMPLETED


def event_with(status=DRAFT):
    return make_event(status=status)


def test_mode_open_for_draft_without_scores():
    assert setup_mode(event_with(DRAFT)) == "open"


def test_mode_published_when_visible():
    assert setup_mode(event_with(PUBLISHED)) == "published"


def test_mode_published_when_scored_draft():
    event = event_with(DRAFT)
    flight = add_flight(event, games=(1, 1, 1, 1))
    add_team(flight, "A")
    add_team(flight, "B")
    generate_event(event)
    score(Match.objects.filter(flight=flight).first())
    assert setup_mode(event) == "published"


def test_mode_completed():
    assert setup_mode(event_with(COMPLETED)) == "completed"


@pytest.mark.parametrize(
    ("status", "change", "refused_with"),
    [
        (DRAFT, "structure", None),
        (DRAFT, "team", None),
        (DRAFT, "details", None),
        (PUBLISHED, "structure", PUBLISHED_LOCKED),
        (PUBLISHED, "team", None),
        (PUBLISHED, "details", None),
        (COMPLETED, "structure", COMPLETED_LOCKED),
        (COMPLETED, "team", COMPLETED_LOCKED),
        (COMPLETED, "details", COMPLETED_LOCKED),
    ],
)
def test_editing_matrix(status, change, refused_with):
    event = event_with(status)
    if refused_with is None:
        with editing(event, change=change) as row:
            assert row.pk == event.pk
    else:
        with pytest.raises(SetupLocked, match=re.escape(refused_with)):
            with editing(event, change=change):
                pass


def test_default_message_is_published_lock():
    assert str(SetupLocked()) == PUBLISHED_LOCKED
