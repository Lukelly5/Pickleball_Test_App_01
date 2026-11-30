# Slice 9: Tournament pools and single-elimination bracket — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A tournament plays either pool play then a single-elimination bracket, or a straight bracket. The whole day (every pool game and every bracket match) gets a round and court at generate time, the bracket fills itself as scores are saved, and a Bracket tab shows it.

**Architecture:** The pure-Python `scheduler/` gets a new `scheduler/bracket.py`. It holds the bracket shape (seed positions, byes, same-pool avoidance, round names) and the placement of bracket matches after pool rounds, and the fit check grows to cover both. Django side:
- `Match` gets nullable teams plus `stage` and bracket links.
- `league/pools.py` handles seeds and pool assignment.
- `league/bracket_fill.py` fills, advances and corrects slots, hooked into `score_edits.py` and `team_edits.py` under the existing Event-row lock.
- `league/bracket_labels.py` gives every screen the "Pool A #1" / "Winner QF2" text for an empty side.
- `league/bracket_page.py` plus a view and template render the Bracket tab server-side.

**Tech Stack:** Django 6.1, HTMX, Tailwind v4 + Basecoat (via `django-tailwind-cli`), pytest + pytest-django. Run everything through the project venv: `.venv/Scripts/python -m pytest`.

**Spec:** `docs/superpowers/specs/2026-11-28-tournament-bracket-design.md`

## Global Constraints

- Tests: `.venv/Scripts/python -m pytest -q`. The suite is green at **1233 tests** before Task 1 and must be green after every task. If a behavior change breaks an older test, update that test to the new rule in the same task. Never delete coverage.
- `scheduler/` imports nothing from Django.
- Every write that changes matches (generate, fill, advance, correction, start-bracket-now, withdraw) runs in `transaction.atomic()` after `Event.objects.select_for_update().get(pk=...)`. On SQLite this is a no-op, and that is accepted (A13).
- Match team FKs stay `on_delete=RESTRICT`, so catch `RestrictedError`, not `ProtectedError`.
- Generation stays blocked once any score exists (existing `_check_ready`).
- Leagues behave exactly as today: new fields default so league rows and code paths are untouched.
- Django templates + Tailwind + Basecoat + htmx only. No React, no new JS files, no new build step.
- Fit check warns and never blocks Generate. Clash warnings warn and never block.
- Exact copy (use verbatim):
  - Pool scores locked: `The bracket has started, so pool scores are locked.`
  - Next round played: `<Team> has already played the next round. Clear that score first.`
  - Unfilled match: `This match's teams aren't decided yet.`
  - Bracket before generate: `The bracket appears once the schedule is generated.`
  - Champion line: `Champion: <Team>`
  - Clash (filled): `<Player> is in two games in Round <n>. Move one.`
  - Possible clash (preview): `<Player> could be in two games in Round <n> (<Flight A> and <Flight B>).`
  - Start bracket confirm: `Start the <Flight> bracket now? Unplayed pool games will be cancelled.`
  - Source labels: `Pool A #1`, `Seed 3`, `Winner QF2`, `Loser SF1`, empty slot after walkover: `Bye`
  - Round names, counted back from the final: `Final`, `Semifinal`, `Quarterfinal`, `Round of 16`, `Round of 32`. Codes for labels: `F`, `SF`, `QF`, `R16`, `R32`. Third place: name `Third place`, code `TP`.
  - Format radio: `Pool play, then bracket` / `Straight bracket`. Checkbox: `Third-place match`. Games field: `Teams advancing per pool`. Teams field: `Pools`.

## Decisions this plan makes (builder's calls the spec allowed)

- **Fixed cross-pool layout (spec §4.3 note).** Seeds are fixed at generate time in snake order by pool letter:
  - 1st places: A, B, C, …
  - 2nd places: …, C, B, A
  - 3rd places: A, B, C, … again, and so on.

  So `pool:A:1` is seed 1. Pool winners are **not** re-ordered by record at fill time. This keeps every label exact from the morning on. It's flagged to the owner in the handoff.
- **Pool games per team.** Each pool plays `min(flight games per team, that pool's full round robin)`, so a smaller pool never repeats an opponent.
- Third-place match: in the final's round if a court is free, otherwise the earliest later round with a free court.
- `source_a`/`source_b` are text: `seed:<n>`, `pool:<letter>:<place>`, `winner:<node key>`, `loser:<node key>`. Node keys are `R<round>S<slot>` (1-based round, 0-based slot) and `TP`.
- Seed order on the Teams step: Up/Down buttons (POST, no JS).

## Review Focus

1. **Uneven pools** (10 teams in 3 pools → 4/3/3). The smaller pools must not repeat opponents. `Teams advancing per pool` must be refused when it's larger than the smallest pool. Tested in Tasks 5 and 6.
2. **Two flights sharing courts.** Flight X's bracket must wait only on Flight X's pool rounds, not Flight Y's. Tested in Task 2.
3. **A pool score cleared after round 1 filled** (no bracket score yet). Pool play is no longer complete, so round-1 slots must go back to empty, not keep stale teams. Tested in Task 9.
4. **Regenerate after a bracket exists.** The self-referencing `next_match` rows must delete cleanly, and the new bracket must not point at old rows. Tested in Task 6.
5. **The last pool game ends by forfeit or withdrawal, not a score.** The fill must still happen. A team withdrawn mid-bracket forfeits its next filled match, and its opponent advances. Tested in Tasks 9 and 10.

---

### Task 1: Data model

**Files:**
- Modify: `league/models.py`
- Create: `league/migrations/00NN_tournament_bracket.py` (via `makemigrations`)
- Modify: `league/admin.py` (register `Pool`. `MatchAdmin.list_display` already tolerates `None` teams; add `stage`)
- Modify: `tests/factories.py`
- Test: `tests/test_bracket_models.py`

**Interfaces:**
- Produces:
  - `Event.Format` TextChoices `POOLS="pools"`, `BRACKET="bracket"`. `Event.tournament_format = CharField(max_length=8, choices=Event.Format.choices, blank=True, default="")`. `Event.third_place = BooleanField(default=False)`.
  - `Flight.advance_per_pool = PositiveSmallIntegerField(default=4)`.
  - `Pool(flight FK related_name="pools" CASCADE, name CharField(max_length=2), order PositiveSmallIntegerField)`, unique `(flight, name)`, ordering `["order"]`.
  - `Team.pool = FK(Pool, null=True, blank=True, on_delete=SET_NULL, related_name="teams")`. `Team.seed = PositiveSmallIntegerField(default=0)`.
  - `Match.Stage` TextChoices `POOL="pool"`, `BRACKET="bracket"`. `Match.stage` default `"pool"`.
  - `Match.team_a`/`team_b`: `null=True, blank=True`, still RESTRICT.
  - `Match.bracket_round`, `bracket_slot`: `PositiveSmallIntegerField(null=True, blank=True)`.
  - `Match.next_match`: `FK("self", null=True, blank=True, on_delete=SET_NULL, related_name="+")`, with `next_side = CharField(max_length=1, blank=True)`. Same pair for `loser_next_match` / `loser_next_side`.
  - `Match.source_a`, `source_b`: `CharField(max_length=24, blank=True)`.
  - Check constraint `pool_match_has_teams`: `Q(stage="bracket") | (Q(team_a__isnull=False) & Q(team_b__isnull=False))`.
  - `Match.is_bracket` property. `Match.has_teams` property (both ids set).
  - Factories: `make_tournament(name="Shootout", courts=4, window=180, game_minutes=15, fmt="pools", third_place=False) -> Event` (one week). `add_pool(flight, name, order) -> Pool`.

- [ ] **Step 1: Write the failing tests** in `tests/test_bracket_models.py`:
  - `test_bracket_match_may_have_no_teams`: create `Match(stage="bracket", team_a=None, team_b=None, ...)` and save, no error.
  - `test_pool_match_needs_both_teams`: `Match(stage="pool", team_b=None)` raises `IntegrityError`.
  - `test_league_defaults`: a `make_event()` league has `tournament_format == ""`, `third_place is False`, its flight has `advance_per_pool == 4`, and a created match has `stage == "pool"`.
  - `test_deleting_matches_with_next_links`: two bracket matches where A.next_match = B. `Match.objects.filter(flight=f).delete()` succeeds.
  - `test_pool_name_unique_per_flight`: a duplicate `(flight, "A")` raises `IntegrityError`.
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_bracket_models.py -q`. Expected: FAIL (fields missing).
- [ ] **Step 3: Add the fields, constraint, properties, admin and factories**, then run `.venv/Scripts/python manage.py makemigrations league -n tournament_bracket`.
- [ ] **Step 4: Run** the new test file, then the full suite. Expected: all PASS (1233 + new).
- [ ] **Step 5: Commit** `feat(bracket): pools, seeds and bracket links on the data model`.

---

### Task 2: Bracket shape and placement (pure scheduler)

**Files:**
- Create: `scheduler/bracket.py`
- Modify: `scheduler/__init__.py` (export the names below)
- Test: `tests/test_bracket_shape.py`

**Interfaces:**
- Produces (all in `scheduler/bracket.py`):
  ```python
  @dataclass(frozen=True)
  class Node:
      key: str                    # "R1S0" … or "TP"
      round: int                  # 1 = widest; TP has the final's round number
      slot: int
      source_a: str               # "seed:3" | "pool:A:1" | "winner:R1S0" | "loser:R2S0"
      source_b: str
      next: tuple[str, str] | None        # (node key, "a"|"b")
      loser_next: tuple[str, str] | None

  @dataclass(frozen=True)
  class Bracket:
      flight_id: str
      nodes: tuple[Node, ...]
      rounds: int                 # rounds excluding TP

  def seed_positions(size: int) -> list[int]          # size a power of two
  def pool_entrants(pool_names: Sequence[str], advance: int) -> list[str]
  def build_bracket(flight_id: str, entrants: Sequence[str], third_place: bool) -> Bracket
  def round_name(round_no: int, rounds: int) -> str   # "Final", "Semifinal", …
  def round_code(round_no: int, rounds: int) -> str   # "F", "SF", "QF", "R16", "R32"
  def place_brackets(pool_schedule: Schedule, brackets: Sequence[Bracket], courts: int) -> dict[tuple[str, str], tuple[int, int]]
      # (flight_id, node key) -> (round_no, court_no); week is always 1
  ```
- `ScheduleError` is raised for fewer than 2 entrants.

Algorithms the tests don't fully pin down:

```python
def seed_positions(size):           # standard order: 8 -> [1, 8, 4, 5, 2, 7, 3, 6]
    order = [1, 2]
    while len(order) < size:
        n = len(order) * 2
        order = [x for s in order for x in (s, n + 1 - s)]
    return order[:size]
```

- **`build_bracket`:**
  - `size` = next power of two ≥ len(entrants), and `rounds = log2(size)`. Seeds beyond `len(entrants)` are byes.
  - Pair `seed_positions(size)` into round-1 slots. A slot with a bye is **not a node**. Its real seed's source goes straight into the round-2 node's side (slot // 2, side "a" if slot is even else "b").
  - Each later node's sides are `winner:<feeder key>`, or the bye-advanced source.
  - With `third_place` and `rounds >= 2`: add a `TP` node fed by `loser:<each semifinal key>`, and set `loser_next` on both semifinals.
  - Same-pool avoidance (only when entrants are `pool:` sources): for each round-1 node whose two sides share a pool, look for another round-1 node in the **same half** (the same `slot // (size // 4)` group, or the whole bracket when size is 4). Swap the two lower-seeded sides there if that removes the clash in both nodes without creating one. If no such swap exists, leave it.
- **`pool_entrants`:** snake by place. Place 1 in pool order, place 2 reversed, and so on, then `pool:<p>:<place>` for each.
- **`place_brackets`:**
  - `after[flight_id]` = the max `round_no` of pool matches whose `flight_id.split(":")[0] == flight_id`, or 0.
  - `used[round]` = the courts already taken by pool matches.
  - Process nodes ordered by `(round, flight order, slot)`, with TP last for each flight. A node's earliest round is `max(after, rounds of its match feeders) + 1`.
  - Take the first round ≥ earliest with a free court, and the lowest free court in it. TP tries the final's round first.

- [ ] **Step 1: Write the failing tests** in `tests/test_bracket_shape.py`:
  - `test_seed_positions_8`: `== [1, 8, 4, 5, 2, 7, 3, 6]`. `test_seed_positions_4`: `== [1, 4, 2, 3]`.
  - `test_eight_team_bracket`: 8 `seed:` entrants. 7 nodes with `rounds == 3`. `R1S0` is `("seed:1", "seed:8")`. `R1S1` is `("seed:4", "seed:5")`. `R2S0` is `("winner:R1S0", "winner:R1S1")`. `R3S0.next is None`.
  - `test_six_teams_byes` (spec W2):
    - Round 1 has exactly 2 nodes: `("seed:4","seed:5")` and `("seed:3","seed:6")`.
    - Size 8 positions pair as slots 0 `(1, 8-bye)`, 1 `(4, 5)`, 2 `(2, 7-bye)`, 3 `(3, 6)`. So the round-1 node keys are `R1S1` and `R1S3`, `R2S0` is `("seed:1","winner:R1S1")` and `R2S1` is `("seed:2","winner:R1S3")`.
  - `test_third_place_node`: 4 entrants with `third_place=True`. `TP` sources are `loser:` both semifinal keys, and each semifinal's `loser_next` points at `TP`.
  - `test_pool_entrants_snake`: `pool_entrants(["A","B"], 2) == ["pool:A:1","pool:B:1","pool:B:2","pool:A:2"]`.
  - `test_same_pool_avoided`: 2 pools × top 2. Round 1 must be A1 v B2 and B1 v A2. With 3 pools × 2, no round-1 node pairs two sides from the same pool.
  - `test_round_names`: `round_name(3,3) == "Final"`, `(2,3) == "Semifinal"`, `(1,3) == "Quarterfinal"`, `(1,4) == "Round of 16"`. Codes are `F`, `SF`, `QF`, `R16`.
  - `test_placement_after_pools_and_feeders`: one flight with pools ending in round 6 and 4 courts. Every round-1 node is in round ≥ 7. The final's round is greater than both semifinals'. No `(round, court)` repeats, and none collides with a pool match.
  - `test_placement_per_flight`: flight "1" pools end in round 3, flight "2" pools end in round 8, 4 courts. Flight 1's bracket round 1 is in round 4 or 5 (whichever has a free court). It does **not** wait for round 9. (Review Focus 2)
  - `test_third_place_shares_final_round_when_court_free`: 2 courts, 4-team bracket. TP's round equals the final's.
  - `test_needs_two_entrants`: `build_bracket("1", ["seed:1"], False)` raises `ScheduleError`.
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_bracket_shape.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement `scheduler/bracket.py`** as specified above and export it from `scheduler/__init__.py`.
- [ ] **Step 4: Run** the file and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat(scheduler): bracket shape, seeding and placement`.

---

### Task 3: Fit check covers the whole day

**Files:**
- Modify: `scheduler/fit.py`
- Test: `tests/test_fit.py` (add cases)

**Interfaces:**
- Consumes: `build_bracket`, `place_brackets`, `Bracket` (Task 2).
- Produces: `check_fit(flights, courts, game_minutes, window_minutes, brackets: Sequence[Bracket] = ()) -> FitResult`.
  - `games` includes bracket nodes, and `rounds` is the max round over pool and bracket placements.
  - A flight list may be empty (all straight brackets).
  - The cap search lowers only pool games. If the brackets alone (placed after zero pool rounds) need more rounds than `rounds_that_fit`, then `suggested_games_per_team is None`.
  - `fit_message` is unchanged.

- [ ] **Step 1: Write the failing tests:**
  - `test_fit_counts_bracket_rounds`: 8 teams in 2 pools of 4 (pool flights `"1:A"`, `"1:B"`, 3 games each) on 4 courts, plus a bracket of `pool_entrants(["A","B"],2)`. `result.games == 12 + 3` and `result.rounds == 3 + 2`.
  - `test_fit_bracket_only_no_flights`: `check_fit([], 2, 15, 60, brackets=[8-seed bracket])`. Expect `games == 7` and `rounds == 4`: the 4 quarterfinals take 2 rounds on 2 courts, then 1 semifinal round, then the final. `fits is True`, since 60 / 15 = 4.
  - `test_fit_bracket_alone_too_long_no_suggestion`: the same bracket with a 45-minute window. `fits is False`, `suggested_games_per_team is None`, and the message ends `Add courts or extend the window.`
  - The existing T3 test still passes unchanged (no brackets).
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_fit.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** `_rounds_needed` places brackets on the generated pool schedule. The `_fewest_rounds` floor ignores brackets, which is still a valid lower bound. Drop the "exactly one week" loop guard for an empty list, and guard `largest` against no flights.
- [ ] **Step 4: Run** `tests/test_fit.py`, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat(fit): include bracket rounds in the tournament fit check`.

---

### Task 4: Seeds and pools (Django rules)

**Files:**
- Create: `league/pools.py`
- Test: `tests/test_pools.py`

**Interfaces:**
- Produces (`league/pools.py`, no HTTP):
  - `POOL_NAMES = "ABCDEFGH"`.
  - `seeded_teams(flight) -> list[Team]`: active teams ordered by `(seed, pk)`.
  - `move_seed(team, direction: Literal["up","down"]) -> None`: swaps seed with its neighbour, renumbering the flight to `1..n` first.
  - `next_seed(flight) -> int`: max + 1, used when a team is added (hook into the team-create path in `setup_views`/`setup_forms`).
  - `snake_assign(n_teams: int, n_pools: int) -> list[int]`: pool index for each seed position, e.g. `(6, 2) -> [0,1,1,0,0,1]`.
  - `set_pool_count(flight, n: int) -> None`: creates/deletes `Pool` rows `A..`, then reassigns every active team by `snake_assign` over `seeded_teams`.
  - `move_team(team, pool: Pool) -> None`.
  - `pool_sizes(flight) -> list[int]`.
  - `pool_problem(flight) -> str | None`: returns `"<Flight> needs at least 2 teams in every pool."` when any pool has fewer than 2 active teams.
  - All writers run inside `league.setup.editing(event)` at the call site (the views). These functions don't lock.

- [ ] **Step 1: Write the failing tests:** `test_snake_assign` (`(6,2)`, `(10,3) -> [0,1,2,2,1,0,0,1,2,2]`), `test_set_pool_count_reassigns_by_seed`, `test_set_pool_count_one_pool_puts_everyone_in_A`, `test_move_seed_up_and_down_renumbers`, `test_new_team_gets_next_seed`, `test_pool_problem_when_pool_has_one_team`.
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_pools.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `league/pools.py`** and the `next_seed` hook on team create.
- [ ] **Step 4: Run** the file and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat(pools): seed order and pool assignment rules`.

---

### Task 5: Wizard: Basics format, Teams seeds/pools, Games advancing

**Files:**
- Modify: `league/setup_forms.py` (`BasicsForm`, `TournamentGamesForm`, new `PoolCountForm`)
- Modify: `league/setup_views.py` (`basics_step`, `teams_step`, `_tournament_card`, `_save_games`)
- Modify: `league/setup.py` (`step_done["teams"]` also requires `pool_problem(f) is None` for pool tournaments)
- Modify: `templates/league/setup/basics.html`, `_team_list.html`, `_games_cards.html`
- Test: `tests/test_setup_bracket.py`

**Interfaces:**
- Consumes: Task 4's `league/pools.py`.
- Produces:
  - `BasicsForm` gains `tournament_format` (RadioSelect, default `pools`) and `third_place` for tournaments only. Both are removed for leagues.
  - `TournamentGamesForm` gains `advance = IntegerField(min_value=1, max_value=16, label="Teams advancing per pool")` (pools format only), and has no `games` field for straight brackets.
  - `TournamentGamesForm.override()` still returns `(plan, [games])`. Straight brackets store `[0]`. New method `advance_value() -> int | None`.
  - Teams step POST actions (all through `editing(event)`):
    - `seed=<team pk>:up|down`
    - `pools=<n>` (1–8)
    - `pool_of_<team pk>=<pool pk>`

  Each of these marks the schedule stale, using the existing `mark_stale`.

- [ ] **Step 1: Write the failing tests** in `tests/test_setup_bracket.py`:
  - `test_basics_tournament_saves_format_and_third_place`
  - `test_basics_league_has_no_format_field`
  - `test_teams_seed_up_moves_team` (rendered order changes)
  - `test_teams_pool_count_splits_snake`
  - `test_teams_move_team_to_other_pool`
  - `test_teams_pool_controls_hidden_for_straight_bracket`
  - `test_games_advance_saved_per_flight`
  - `test_games_advance_larger_than_smallest_pool_refused`: 10 teams in 3 pools with advance 4 shows the error `Teams advancing per pool can't be more than 3, the smallest pool.` (Review Focus 1)
  - `test_games_straight_bracket_shows_size_and_rounds`: 6 teams, and the card text contains `6 teams · 3 rounds`.
  - `test_published_tournament_pool_and_seed_changes_refused`: uses the existing lock copy.
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_setup_bracket.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the forms, views and templates. A new pool tournament flight gets one `Pool("A")` when it's created in `sync_flights`.
- [ ] **Step 4: Run** the file plus `tests/test_setup_tournament.py tests/test_setup_teams.py tests/test_setup_games.py`, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat(setup): tournament format, seeds, pools and advancing teams`.

---

### Task 6: Generate the whole day

**Files:**
- Modify: `league/scheduling.py` (`event_flights`, `_check_ready`, `generate_event`, `load_schedule`)
- Modify: `league/setup_preview.py` (`fit_view` passes brackets)
- Create: `league/bracket_build.py`
- Test: `tests/test_bracket_generate.py`

**Interfaces:**
- Consumes: Tasks 1–5.
- Produces:
  - `league/bracket_build.py`:
    - `event_brackets(event) -> list[scheduler.Bracket]`: one per flight. Entrants come from `pool_entrants([pool names], flight.advance_per_pool)` for pools, or from `[f"seed:{i}" for i in 1..n]` for straight.
    - `write_bracket(event, bracket, placements, flight) -> dict[str, Match]`: creates the rows, then sets `next_match`/`loser_next_match` in a second pass.
  - `event_flights(event)` for a pools tournament returns one `scheduler.Flight` per pool, with `id=f"{flight.pk}:{pool.name}"`, `name=f"{flight.name} · Pool {pool.name}"`, and `games_per_team_by_week=(min(games, pool round robin),)`. Straight-bracket flights contribute none.
  - `generate_event` writes pool matches (`flight_id=int(id.split(":")[0])`), then bracket matches with `stage="bracket"`, `bracket_round`, `bracket_slot`, sources, `round_no`/`court_no`. For straight brackets it then calls `bracket_fill.fill_flight(...)` (Task 9). Until Task 9 lands, guard the call with a stub that fills only round 1 from seeds.
  - `load_schedule` gives an empty side the placeholder `scheduler.Team(id=f"tbd:{match.pk}:{side}", name="TBD", players=())`. Swap/move then see no false clashes.
  - `_check_ready` also refuses with `pool_problem(flight)` for pools. For straight brackets it refuses `Add at least 2 teams to <Flight> before generating.` when there are fewer than 2.

- [ ] **Step 1: Write the failing tests** in `tests/test_bracket_generate.py`:
  - `test_w1_generate` (spec W1): 8 teams, 2 pools, advance 2, third place, 4 courts.
    - 12 pool matches (6 per pool) and 4 bracket matches, all on week 1 with a round and court.
    - Each semifinal's `round_no` is greater than every pool match's, and the final's and TP's `round_no` is greater than both semifinals'.
    - The semifinals' sources are `{("pool:A:1","pool:B:2"), ("pool:B:1","pool:A:2")}`, and their teams are `None`.
  - `test_w2_generate_straight_byes`: 6 seeded teams. 2 round-1 matches with teams set (3v6, 4v5). In the semifinals, seed 1 and seed 2 are already placed on one side each. The final exists with a round and court and no teams.
  - `test_uneven_pools_no_repeat_opponents`: 10 teams in pools 4/3/3 with games 3. No pair of teams meets twice. (Review Focus 1)
  - `test_regenerate_replaces_bracket`: generate twice. The match count is the same, and no `next_match` points at a deleted id. (Review Focus 4)
  - `test_fit_view_includes_bracket`: the games-step fit message counts 16 games for W1.
  - `test_league_generate_unchanged`: an existing league generates with every `stage == "pool"`.
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_bracket_generate.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** as specified above.
- [ ] **Step 4: Run** the file, `tests/test_scheduling_bridge.py tests/test_setup_tournament.py`, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bracket): generate pool play and the full bracket up front`.

---

### Task 7: Labels and empty sides on every match screen

**Files:**
- Create: `league/bracket_labels.py`
- Modify: `league/schedule_page.py` (`Side`, `card_for`, `_rounds` "sitting out" set), `league/preview.py` (`TeamSlot` for empty sides), `league/my_games.py` (`opponent` may be TBD), `templates/league/event/_card.html`, `templates/league/preview/_tile.html`
- Test: `tests/test_bracket_labels.py`

**Interfaces:**
- Produces:
  - `source_label(source: str, rounds: int, nodes_by_key: dict[str, Match] | None = None) -> str`: `"seed:3"` gives `"Seed 3"`, `"pool:A:1"` gives `"Pool A #1"`, `"winner:R2S1"` gives `"Winner SF2"` (code from `round_code`, then slot + 1), `"loser:R2S0"` gives `"Loser SF1"`, and `""` gives `"Bye"`.
  - `side_label(match, side: Literal["a","b"]) -> str`: the team name when set, otherwise the source label.
  - `stage_name(match) -> str`: `""` for pool matches, otherwise `round_name(...)` or `"Third place"`.
  - `Side.team_id` becomes `int | None`, and `Side.tbd: bool`. `Card.stage_name: str`.
  - `NextUp.opponent` is `"TBD (<label>)"` when the other side is empty.

- [ ] **Step 1: Write the failing tests:** each `source_label` case above; `test_schedule_card_shows_source_label_for_empty_side` (a rendered schedule page of a W1 tournament shows `Pool A #1` and `Semifinal`); `test_preview_tile_renders_empty_side`; `test_my_games_opponent_tbd` (a team in a half-filled semifinal shows `TBD (Winner SF…)` or the right source); `test_tonight_renders_bracket_matches` (no 500).
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_bracket_labels.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the labels and template changes. The empty side gets muted text (`text-muted-foreground`) and no team highlight.
- [ ] **Step 4: Run** the file plus `tests/test_schedule_page.py tests/test_preview_page.py tests/test_my_games.py`, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bracket): show source labels for undecided sides`.

---

### Task 8: Pool standings and the score/edit guards

**Files:**
- Modify: `league/standings.py` (pool stage only; per-pool tables), `templates/league/event/_standings_body.html`
- Modify: `league/score_edits.py` (`_rules_allow`/`save_*` refuse an unfilled match), `league/score_views.py` (hide the score action, refuse the URL)
- Modify: `league/schedule_edits.py` (`_locked_matches` tolerates `None` teams, plus the bracket move/swap rules)
- Test: `tests/test_bracket_guards.py`

**Interfaces:**
- Produces:
  - `pool_table(event, flight, pool, today) -> Table`: the same `Row`s and ordering as `standings()`, restricted to that pool's teams and pool-stage matches.
  - `standings()` for a pools tournament returns one `Table` per pool. `Table` gains `pool: str = ""`, rendered as the heading `<Flight> · Pool A`. Straight-bracket flights return no table, and the body shows a link to the Bracket tab.
  - `_counted` excludes `stage="bracket"`.
  - `ScoreRefused(UNFILLED)` with `UNFILLED = "This match's teams aren't decided yet."`
  - Moving a bracket match: allowed only if the target round is > every feeder match's round and < its `next_match`'s (and `loser_next_match`'s) round. Otherwise refuse `Can't move: <Stage name> must come after the games that feed it.` or `… before <next stage name>.`
  - Swapping teams between two bracket round-1 slots of the same flight is allowed only before any bracket score in that flight. Swapping a bracket team with a pool slot is refused: `Can't swap a bracket team with a pool game.`

- [ ] **Step 1: Write the failing tests:** `test_pool_tables_one_per_pool`, `test_bracket_results_not_in_standings`, `test_score_unfilled_match_refused` (POST to `match_score` gives the UNFILLED message, and nothing is saved), `test_score_button_hidden_for_unfilled`, `test_move_final_before_semifinal_refused`, `test_move_semifinal_later_within_window_allowed`, `test_swap_round_one_bracket_teams_allowed`, `test_swap_bracket_with_pool_refused`.
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_bracket_guards.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the file plus `tests/test_standings*.py tests/test_score_*.py tests/test_schedule_edits.py tests/test_preview_edit.py`, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bracket): pool standings, unfilled-match and bracket edit guards`.

---

### Task 9: Fill, advance and corrections

**Files:**
- Create: `league/bracket_fill.py`
- Modify: `league/score_edits.py` (`save_score`, `save_forfeit`, `clear_score` call the hooks after `_finish`, in the same transaction)
- Test: `tests/test_bracket_fill.py`

**Interfaces:**
- Consumes: `pool_table` (Task 8), sources (Task 6).
- Produces (`league/bracket_fill.py`; every function expects the caller to hold the Event lock):
  - `pool_play_complete(flight) -> bool`: every pool-stage match is `final`, ignoring `cancelled`/`void`.
  - `fill_flight(flight, today) -> None`:
    - If pool play is complete (or the flight is a straight bracket), resolve every `seed:`/`pool:` source to a team and set it on its side. Withdrawn teams are skipped and the next-ranked team moves up. A source with no team left becomes a walkover (`walkover(match, side)`).
    - If pool play is **not** complete, clear every `seed:`/`pool:`-sourced side in a pools flight (Review Focus 3).
    - Idempotent.
  - `before_pool_change(match) -> None`: raises `ScoreRefused("The bracket has started, so pool scores are locked.")` when `match.stage == "pool"` and any bracket match in its flight is in `event.scored_match_ids()`.
  - `before_bracket_change(match, new_winner_id: int | None) -> None`: raises `ScoreRefused("<Team> has already played the next round. Clear that score first.")` when the winner changes (or is cleared) and the `next_match` (or `loser_next_match`) is scored. `<Team>` is the team currently sitting in that next slot.
  - `after_change(match, today) -> None`:
    - Pool match: `fill_flight`.
    - Bracket match: set or clear the winner in `next_match.<next_side>`, and the loser in `loser_next_match.<side>`.
    - If the next match becomes a walkover pairing, recurse.
  - `walkover(match, present_side) -> None`: marks the match final with the present team as winner, no games and `forfeited_by=None`, since there is no team to blame. Then it advances. Cards show the chip `Walkover`, and the empty side's label is `Bye`. Add `Walkover` to the copy list and to Task 11's chip values.
- `save_score`/`save_forfeit` call `before_pool_change`/`before_bracket_change` before writing, and `after_change` after. `clear_score` does the same with `new_winner_id=None`.

- [ ] **Step 1: Write the failing tests:**
  - `test_semis_fill_when_last_pool_score_saved` (W1): the semis are A1 v B2 and B1 v A2, using real team names from the entered scores.
  - `test_fill_after_last_pool_forfeit` (Review Focus 5)
  - `test_final_fills_from_semis_and_tp_from_losers`
  - `test_pool_edit_refills_before_bracket_scored` (W3a)
  - `test_pool_clear_empties_round_one` (Review Focus 3)
  - `test_pool_edit_refused_after_bracket_scored` (W3b, exact copy)
  - `test_bracket_winner_change_swaps_next_slot`
  - `test_bracket_change_refused_when_next_scored` (exact copy)
  - `test_bracket_clear_empties_next_slot` (W3c)
  - `test_withdrawn_pool_team_skipped_next_ranked_advances`
  - `test_short_pool_walkover`: a pool of 2 with advance 2 and one team withdrawn. Its opponent wins by walkover and appears in the next round.
  - `test_straight_bracket_bye_seeds_placed_at_generate`
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_bracket_fill.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement**, and replace Task 6's stub with `fill_flight`.
- [ ] **Step 4: Run** the file plus `tests/test_score_edits.py tests/test_score_flow.py`, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bracket): fill, advance and correct bracket slots on score changes`.

---

### Task 10: Withdrawal and Start bracket now

**Files:**
- Modify: `league/team_edits.py` (`withdraw_team` calls `after_change` for each forfeited match. It also handles a team withdrawn mid-bracket whose next match isn't filled yet: nothing to forfeit now, and `fill_flight`/advance will walk it over when it arrives)
- Create: view `bracket_start` in `league/bracket_views.py` (the file is created here; Task 11 adds the page view)
- Modify: `league/urls.py`: `events/<int:pk>/bracket/start/<int:flight_pk>/` name `bracket_start` (POST, `@admin_required`)
- Test: `tests/test_bracket_withdraw_start.py`

**Interfaces:**
- Produces:
  - `bracket_fill.start_bracket_now(flight, user, today) -> int`: under the lock, sets every unplayed pool match in the flight to `cancelled`, runs `fill_flight`, and returns the count cancelled. It refuses (`ScoreRefused`) when pool play is already complete.
  - `bracket_start` view: POST with CSRF. Confirmation uses the existing confirm pattern (a `confirm` query param, as `event_settings` does) with the copy `Start the <Flight> bracket now? Unplayed pool games will be cancelled.` It redirects to `event_bracket` (Task 11; use `optional_reverse` until then).

- [ ] **Step 1: Write the failing tests:** `test_withdraw_mid_bracket_opponent_advances` (Review Focus 5), `test_withdraw_before_reaching_next_match_walks_over_later`, `test_start_bracket_now_cancels_and_fills`, `test_start_bracket_now_refused_when_complete`, `test_start_bracket_now_admin_only` (a player gets 403, another org gets 404).
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_bracket_withdraw_start.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the file plus `tests/test_standings_teams*.py` (if present) and `tests/test_players_actions.py`, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bracket): withdrawals advance opponents; start bracket now`.

---

### Task 11: Bracket tab

**Files:**
- Create: `league/bracket_page.py`
- Modify: `league/bracket_views.py` (`event_bracket`, `share_bracket`)
- Modify: `league/urls.py` (`events/<int:pk>/bracket/` → `event_bracket`; `s/<str:token>/bracket/` → `share_bracket`)
- Modify: `league/event_views.py` (`event_tabs` inserts `("bracket", "Bracket")` after Schedule for tournaments only)
- Create: `templates/league/event/bracket.html`, `templates/league/event/_bracket_body.html`, `templates/league/event/_bracket_card.html`
- Test: `tests/test_bracket_page.py`

**Interfaces:**
- Consumes: `league/bracket_labels.py`, `card_for` chips (game scores), `read_filters`/`filter_options`.
- Produces:
  - `build_bracket_page(event, flight: Flight, my_team_ids: frozenset[int], admin: bool) -> BracketPage`:
    ```python
    @dataclass(frozen=True)
    class BracketCard:
        match_id: int; header: str            # "Round 9 · Court 2"
        chip: str                             # "Final" | "Forfeit" | "Walkover" | "Up next" | ""
        rows: tuple[BracketRow, BracketRow]   # seed (int|None), name, tbd, mine, winner, dim, scores "11-7 · 9-11"
        top: int                              # px within the stage
    @dataclass(frozen=True)
    class BracketColumn: name: str; left: int; cards: list[BracketCard]
    @dataclass(frozen=True)
    class Connector: left: int; top: int; height: int
    @dataclass(frozen=True)
    class BracketPage:
        columns: list[BracketColumn]; connectors: list[Connector]
        third_place: BracketCard | None; champion: str   # "" until the final is done
        width: int; height: int; clashes: list[str]      # admin only (Task 12)
        can_start: bool                                  # admin, pools flight, pool play incomplete
    ```
  - Layout constants as in the reference: `CARD_W=250, CARD_H=124, GAP_X=40, GAP_Y=20, PAD=12`.
    - Round-1 cards stack at `PAD + i*(CARD_H+GAP_Y)`.
    - Every later card's centre is the midpoint of its two feeders' centres. A bye-fed side uses the centre its absent round-1 slot would have had.
    - Connectors are `]` boxes from the feeder's right edge (`border-y border-r rounded-r-xl`, width 20) plus a 20px stem, the same as `BracketConnector`.
  - Template: an `overflow-x-auto` container with `snap-x` and a `snap-start` column header row. Cards are `absolute` with inline `style="left:…px;top:…px"`. Winner rows get the triangle marker, and loser rows are `text-muted-foreground`. The viewer's own team gets the same highlight as `_card.html`. The champion line goes above the stage, and the third-place card goes below a `border-t`.
  - Flight picker: the existing Division/Flight filters. With no flight chosen, show the first flight.
  - Empty states: before generate, `The bracket appears once the schedule is generated.` For a draft seen by a player, use the same `draft_guard` as Schedule.

- [ ] **Step 1: Write the failing tests:**
  - `test_tab_only_for_tournaments`: a league's tabs have no Bracket entry, and `/events/<league>/bracket/` is a 404.
  - `test_w1_bracket_columns`: the page has column headers `Semifinal`, `Final`, and the third-place card.
  - `test_card_centered_between_feeders`: for 8 seeds, the `top` of `R2S0` equals the midpoint of `R1S0` and `R1S1` (unit test on `build_bracket_page`).
  - `test_scores_and_winner_marker_rendered`
  - `test_champion_line_after_final`: `Champion: <name>`
  - `test_share_link_bracket_no_login`: `/s/<token>/bracket/` returns 200 for an anonymous user on a published tournament.
  - `test_empty_before_generate`
  - `test_start_button_admin_only_during_pool_play`
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_bracket_page.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement**, then run `.venv/Scripts/python manage.py tailwind build` so the new classes are in `static/css/stryde.css`.
- [ ] **Step 4: Run** the file plus `tests/test_event_schedule.py tests/test_share_pages.py tests/test_nav.py`, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bracket): Bracket tab with columns, connectors and champion`.

---

### Task 12: Clash warnings (players in two flights)

**Files:**
- Create: `league/bracket_clashes.py`
- Modify: `league/preview_views.py` (show possible clashes as warnings, like the fit toast), `league/schedule_page.py` / `league/event_views.py` (admin-only clash list on Schedule), `league/bracket_page.py` (`clashes`)
- Test: `tests/test_bracket_clashes.py`

**Interfaces:**
- Produces:
  - `possible_clashes(event) -> list[str]`: for each bracket match with an empty side, and each player on any team in that match's flight who is also on a team in another flight with a match in the same `round_no`, return `<Player> could be in two games in Round <n> (<Flight A> and <Flight B>).` One line per (player, round), sorted by round then name.
  - `actual_clashes(event) -> list[str]`: for each round, any player in two matches with both sides filled gets `<Player> is in two games in Round <n>. Move one.`
  - Both are read-only and need no lock.

- [ ] **Step 1: Write the failing tests:** `test_possible_clash_listed_for_shared_player`, `test_no_possible_clash_without_shared_players`, `test_actual_clash_after_fill`, `test_clash_shown_to_admin_not_player` (Schedule and Bracket tabs).
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_bracket_clashes.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the file and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat(bracket): warn about players double-booked across flights`.

---

### Task 13: Demo data, docs and the walk-through

**Files:**
- Modify: `league/management/commands/seed_demo.py`: the tournament becomes pools format with 2 pools of 4 (the 8 existing teams split by `set_pool_count`), `advance_per_pool=2` and `third_place=True`.
- Modify: `README.md` (a short "Tournaments" paragraph), the PRD's roadmap row (move "playoff brackets" from phase 2 into v1 with a note), `tests/test_seed.py` (match count)
- Test: `tests/test_bracket_flow.py`

- [ ] **Step 1: Write the failing walk-through tests**, end to end through the views with the test client as an admin:
  - `test_w1_pool_play_to_champion`: create, generate, publish, score every pool game, score the semis, score the final. The Bracket tab shows `Champion:`.
  - `test_w2_straight_bracket_with_byes`
  - `test_w3_corrections`
  - `test_w4_league_untouched`: generate, score and check standings for a league, with no `stage="bracket"` rows.
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_bracket_flow.py tests/test_seed.py -q`. Expected: FAIL (seed count, plus any gaps).
- [ ] **Step 3: Fix the gaps and update the seed and docs.**
- [ ] **Step 4: Run** the full suite, `.venv/Scripts/python manage.py seed_demo` on a fresh DB, and a manual check of `/events/<tournament>/bracket/` in the browser at phone width.
- [ ] **Step 5: Commit** `feat(bracket): demo tournament with pools and bracket; walk-through tests`.
