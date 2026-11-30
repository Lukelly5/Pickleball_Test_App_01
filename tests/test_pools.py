import pytest

from league import pools
from league.models import Pool
from league.setup_forms import TeamForm
from tests.factories import add_flight, add_team, make_tournament


def _flight(n):
    flight = add_flight(make_tournament(), games=(3,))
    teams = []
    for i in range(1, n + 1):
        team = add_team(flight, f"T{i}")
        team.seed = i
        team.save()
        teams.append(team)
    return flight, teams


def test_snake_assign():
    assert pools.snake_assign(6, 2) == [0, 1, 1, 0, 0, 1]
    assert pools.snake_assign(10, 3) == [0, 1, 2, 2, 1, 0, 0, 1, 2, 2]
    assert pools.snake_assign(4, 1) == [0, 0, 0, 0]


@pytest.mark.django_db
def test_set_pool_count_reassigns_by_seed():
    flight, teams = _flight(6)
    pools.set_pool_count(flight, 2)
    assert [p.name for p in flight.pools.all()] == ["A", "B"]
    by_team = {t.name: t.pool.name for t in pools.seeded_teams(flight)}
    assert by_team == {"T1": "A", "T2": "B", "T3": "B", "T4": "A", "T5": "A", "T6": "B"}
    assert pools.pool_sizes(flight) == [3, 3]


@pytest.mark.django_db
def test_set_pool_count_one_pool_puts_everyone_in_A():
    flight, _ = _flight(4)
    pools.set_pool_count(flight, 3)
    pools.set_pool_count(flight, 1)
    assert list(Pool.objects.filter(flight=flight).values_list("name", flat=True)) == ["A"]
    assert {t.pool.name for t in pools.seeded_teams(flight)} == {"A"}


@pytest.mark.django_db
def test_move_seed_up_and_down_renumbers():
    flight, teams = _flight(3)
    teams[0].seed = teams[1].seed = teams[2].seed = 0  # unnumbered: falls back to pk order
    for t in teams:
        t.save()
    pools.move_seed(teams[2], "up")
    assert [t.name for t in pools.seeded_teams(flight)] == ["T1", "T3", "T2"]
    assert [t.seed for t in pools.seeded_teams(flight)] == [1, 2, 3]
    pools.move_seed(pools.seeded_teams(flight)[0], "down")
    assert [t.name for t in pools.seeded_teams(flight)] == ["T3", "T1", "T2"]
    pools.move_seed(pools.seeded_teams(flight)[0], "up")  # already first: no change
    assert [t.name for t in pools.seeded_teams(flight)] == ["T3", "T1", "T2"]


@pytest.mark.django_db
def test_move_team_to_other_pool():
    flight, teams = _flight(4)
    pools.set_pool_count(flight, 2)
    b = flight.pools.get(name="B")
    pools.move_team(teams[0], b)
    teams[0].refresh_from_db()
    assert teams[0].pool == b and pools.pool_sizes(flight) == [1, 3]


@pytest.mark.django_db
def test_new_team_gets_next_seed():
    flight, _ = _flight(2)
    assert pools.next_seed(flight) == 3
    form = TeamForm(data={"name": "Newbies", "player1": "", "player2": ""}, flight=flight)
    assert form.is_valid(), form.errors
    team = form.save()
    assert team.seed == 3


@pytest.mark.django_db
def test_new_team_joins_the_only_pool():
    flight, _ = _flight(2)
    pools.set_pool_count(flight, 1)
    form = TeamForm(data={"name": "Newbies", "player1": "", "player2": ""}, flight=flight)
    assert form.is_valid(), form.errors
    assert form.save().pool.name == "A"


@pytest.mark.django_db
def test_pool_problem_when_pool_has_one_team():
    flight, teams = _flight(4)
    pools.set_pool_count(flight, 2)
    assert pools.pool_problem(flight) is None
    pools.move_team(teams[1], flight.pools.get(name="A"))
    pools.move_team(teams[2], flight.pools.get(name="A"))
    assert pools.pool_problem(flight) == (
        f"{flight.name} needs at least 2 teams in every pool."
    )
