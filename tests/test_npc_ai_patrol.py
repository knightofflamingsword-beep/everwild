"""State-machine regression tests for NPC patrol and return behavior."""
from pathlib import Path
import sys

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
GAME_DIR = SERVER_DIR / "game"
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(GAME_DIR))

from ai.controller import (  # noqa: E402
    _ensure_patrol_route, decide_hostile_action, decide_npc_action,
)
from config import GRASS  # noqa: E402
from mechanics import bfs_step, has_los, in_reach, walkable  # noqa: E402


class Actor:
    def __init__(self, x, y):
        self.x, self.y = x, y
        self.hp = 10
        self.reach = 1
        self.home = (x, y)
        self.home_pos = (x, y)
        self.patrol_route = []
        self.ai_generated_patrol_route = None
        self.ai_patrol_index = 0
        self.ai_returning_home = False
        self.ai_last_seen_position = None
        self.ai_last_seen_tick = None
        self.ai_state = "idle"


def open_grid(width=20, height=20):
    return [[GRASS for _ in range(width)] for _ in range(height)]


def decide(npc, target=None, tick=0, grid=None, occupied=()):
    return decide_hostile_action(
        npc, target, grid or open_grid(), occupied, tick,
        sight=8, memory_ticks=5, has_los=has_los,
        bfs_step=bfs_step, in_reach=in_reach, walkable=walkable,
    )


def test_hostile_without_target_patrols_around_its_own_home():
    guard = Actor(10, 10)

    decision = decide(guard)

    assert decision.state == "patrol"
    assert decision.step is not None
    assert guard.ai_generated_patrol_route
    assert len(guard.ai_generated_patrol_route) >= 4
    assert all(max(abs(x - 10), abs(y - 10)) == 3
               for x, y in guard.ai_generated_patrol_route)


def test_npc_uses_its_configured_individual_patrol_route():
    guard = Actor(1, 1)
    guard.patrol_route = [(5, 1), (5, 5), (1, 5)]

    decision = decide(guard)

    assert decision.state == "patrol"
    assert decision.step == (1, 0)
    assert guard.ai_patrol_index == 0


def test_patrol_advances_to_next_waypoint_after_reaching_one():
    guard = Actor(1, 1)
    guard.patrol_route = [(3, 1), (3, 3)]

    first = decide(guard)
    assert first.step == (1, 0)
    guard.x, guard.y = 3, 1

    second = decide(guard, tick=1)

    assert second.state == "patrol"
    assert guard.ai_patrol_index == 1
    assert second.step is not None


def test_expired_investigation_transitions_to_return_home():
    wolf = Actor(1, 1)
    player = Actor(9, 1)

    chased = decide(wolf, player, tick=10)
    assert chased.state == "chase"
    wolf.x, wolf.y = 6, 1

    returned = decide(wolf, None, tick=16)

    assert returned.state == "return"
    assert returned.step == (-1, 0)
    assert wolf.ai_last_seen_position is None
    assert wolf.ai_returning_home is True


def test_return_state_finishes_at_home_then_resumes_patrol():
    wolf = Actor(1, 1)
    wolf.x = 5
    wolf.ai_returning_home = True

    returning = decide(wolf, tick=1)
    assert returning.state == "return"
    assert returning.step == (-1, 0)

    wolf.x, wolf.y = wolf.home_pos
    resumed = decide(wolf, tick=2)

    assert resumed.state == "patrol"
    assert wolf.ai_returning_home is False


def test_npc_outside_its_leash_returns_even_without_recent_target():
    wolf = Actor(2, 2)
    wolf.x, wolf.y = 12, 2

    decision = decide(wolf)

    assert decision.state == "return"
    assert decision.step == (-1, 0)


def test_invalid_custom_patrol_waypoints_are_filtered_without_losing_configuration():
    guard = Actor(5, 5)
    grid = open_grid()
    grid[2][2] = 2
    configured = [(2, 2), (8, 5)]
    guard.patrol_route = list(configured)

    route = _ensure_patrol_route(guard, grid, walkable, radius=3)

    assert route == [(8, 5)]
    assert guard.patrol_route == configured

    grid[2][2] = GRASS
    restored_route = _ensure_patrol_route(guard, grid, walkable, radius=3)

    assert restored_route == configured
    assert guard.patrol_route == configured



def test_shared_dispatcher_persists_idle_state_for_non_combat_npc():
    villager = Actor(4, 4)

    decision = decide_npc_action(
        villager, None, open_grid(), set(), 1,
        walkable=walkable, bfs_step=bfs_step, has_los=has_los,
        in_reach=in_reach, sight=8,
    )

    assert decision.state == "idle"
    assert villager.ai_state == "idle"
