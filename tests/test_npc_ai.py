"""Unit tests for the grid-based NPC finite-state controller."""
from pathlib import Path
import sys
from types import SimpleNamespace

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
GAME_DIR = SERVER_DIR / "game"
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(GAME_DIR))

from ai.controller import (  # noqa: E402
    decide_hostile_action, decide_npc_action, decide_wildlife_action,
    perceive_target,
)
from config import GRASS  # noqa: E402
from entities import Entity, Level, Player, spawn  # noqa: E402
from logic import _share_wildlife_alarm, monsters_turn  # noqa: E402
import logic as game_logic  # noqa: E402
from mechanics import bfs_step, has_los, in_reach, provoke, walkable  # noqa: E402
from ai.utility import choose_villager_goal, choose_wildlife_goal  # noqa: E402
from ai.needs import update_energy, update_hunger  # noqa: E402


class Actor:
    def __init__(self, x, y, reach=1):
        self.x = x
        self.y = y
        self.reach = reach
        self.ai_state = 'idle'
        self.ai_last_seen_position = None
        self.ai_last_seen_tick = None
        self.ai_memory_confidence = 0.0
        self.ai_graze_until = 0


def open_grid(width=12, height=8):
    return [[GRASS for _ in range(width)] for _ in range(height)]


def decide(npc, target, tick, occupied=(), grid=None):
    return decide_hostile_action(
        npc, target, grid or open_grid(), occupied, tick,
        sight=8, memory_ticks=5, has_los=has_los,
        bfs_step=bfs_step, in_reach=in_reach,
    )


def test_visible_target_enters_chase_and_remembers_position():
    wolf = Actor(1, 1)
    player = Actor(5, 1)

    result = decide(wolf, player, 10)

    assert result.state == "chase"
    assert result.step == (1, 0)
    assert wolf.ai_last_seen_position == (5, 1)
    assert wolf.ai_last_seen_tick == 10


def test_adjacent_visible_target_enters_attack_state():
    wolf = Actor(1, 1)
    player = Actor(2, 1)

    result = decide(wolf, player, 10)

    assert result.state == "attack"
    assert result.should_attack is True
    assert result.target is player


def test_lost_target_is_investigated_at_last_known_position():
    wolf = Actor(1, 1)
    player = Actor(5, 1)
    decide(wolf, player, 10)

    result = decide(wolf, None, 12)

    assert result.state == "investigate"
    assert result.step == (1, 0)


def test_memory_expires_and_npc_returns_to_patrol():
    wolf = Actor(1, 1)
    player = Actor(5, 1)
    decide(wolf, player, 10)

    result = decide(wolf, None, 16)

    assert result.state == "patrol"
    assert result.step is None
    assert wolf.ai_last_seen_position is None


def test_investigation_does_not_walk_into_occupied_last_position():
    wolf = Actor(1, 1)
    player = Actor(5, 1)
    decide(wolf, player, 10)

    result = decide(wolf, None, 11, occupied={(5, 1)})

    assert result.state == "investigate"
    assert result.step is None


def test_chase_respects_walls_and_does_not_step_diagonally():
    wolf = Actor(1, 1)
    player = Actor(4, 1)
    grid = open_grid()
    # A vertical wall forces the path to go around its endpoint.
    for y in range(0, 5):
        grid[y][2] = 2  # ROCK: opaque and not walkable.

    result = decide(wolf, player, 10, grid=grid)

    assert result.state == "chase"
    assert result.step in ((0, 1), (0, -1))
    assert abs(result.step[0]) + abs(result.step[1]) == 1


def wildlife_decide(npc, threat, tick, occupied=(), grid=None, **overrides):
    profile = dict(flee_radius=6, flee_ticks=3, graze_ticks=4, forage_radius=5,
                   forage_tiles=(GRASS,), walkable=walkable, bfs_step=bfs_step)
    profile.update(overrides)
    return decide_wildlife_action(npc, threat, grid or open_grid(), occupied, tick, **profile)


def test_wildlife_utility_prioritizes_threat_memory_and_fades_urgency():
    fresh_threat = choose_wildlife_goal(
        threat_memory_valid=True, memory_confidence=1.0,
        on_forage=True, grazing_active=True,
    )
    fading_threat = choose_wildlife_goal(
        threat_memory_valid=True, memory_confidence=0.25,
        on_forage=True, grazing_active=True,
    )

    assert fresh_threat.state == "flee"
    assert fresh_threat.score == 100.0
    assert fading_threat.state == "flee"
    assert fading_threat.score == 77.5
    assert fading_threat.score > 60.0  # Flee window remains species-defined.


def test_wildlife_utility_selects_graze_wander_and_seek_food():
    assert choose_wildlife_goal(
        threat_memory_valid=False, memory_confidence=0.0,
        on_forage=True, grazing_active=True,
    ).state == "graze"
    assert choose_wildlife_goal(
        threat_memory_valid=False, memory_confidence=0.0,
        on_forage=True, grazing_active=False,
    ).state == "wander"
    assert choose_wildlife_goal(
        threat_memory_valid=False, memory_confidence=0.0,
        on_forage=False, grazing_active=False,
    ).state == "seek_food"


def test_energy_drains_while_active_and_recovers_at_rest():
    npc = Actor(2, 2)
    npc.ai_energy = 0.5
    npc.ai_energy_tick = 10

    active = update_energy(npc, 20, resting=False)
    rested = update_energy(npc, 30, resting=True)

    assert abs(active - 0.48) < 1e-12
    assert abs(rested - 0.78) < 1e-12


def test_villager_utility_interrupts_schedule_when_exhausted():
    exhausted = choose_villager_goal(
        scheduled_state="patrol", energy=0.1, resting=False,
    )
    recovering = choose_villager_goal(
        scheduled_state="patrol", energy=0.6, resting=True,
    )
    recovered = choose_villager_goal(
        scheduled_state="patrol", energy=0.85, resting=True,
    )

    assert exhausted.state == "rest"
    assert recovering.state == "rest"
    assert recovered.state == "patrol"


def test_sated_wildlife_wanders_instead_of_seeking_food():
    sated = choose_wildlife_goal(
        threat_memory_valid=False, memory_confidence=0.0,
        on_forage=False, grazing_active=False, hunger=0.0,
    )
    hungry = choose_wildlife_goal(
        threat_memory_valid=False, memory_confidence=0.0,
        on_forage=False, grazing_active=False, hunger=1.0,
    )

    assert sated.state == "wander"
    assert hungry.state == "seek_food"


def test_wildlife_hunger_recovers_while_grazing_and_rises_while_active():
    rabbit = Actor(4, 3)
    rabbit.ai_hunger = 1.0
    rabbit.ai_needs_tick = 10
    rabbit.ai_state = "graze"
    rabbit.ai_graze_until = 14

    assert update_hunger(rabbit, 12) == 0.5

    rabbit.ai_state = "wander"
    assert abs(update_hunger(rabbit, 22) - 0.7) < 1e-12


def test_wildlife_hunger_changes_grazing_and_exploration_priority():
    rabbit = Actor(4, 3)
    rabbit.ai_hunger = 0.2
    rabbit.ai_needs_tick = 10

    first = wildlife_decide(rabbit, None, 10)
    later = wildlife_decide(rabbit, None, 30)

    assert first.state == "wander"
    assert later.state == "graze"
    assert abs(rabbit.ai_hunger - 0.6) < 1e-12


def test_rabbit_flees_from_nearby_visible_player():
    rabbit, player = Actor(4, 3), Actor(5, 3)
    result = wildlife_decide(rabbit, player, 10)
    assert result.state == "flee"
    assert result.step == (-1, 0)
    assert rabbit.ai_last_seen_position == (5, 3)
    assert rabbit.ai_last_seen_tick == 10
    assert rabbit.ai_memory_confidence == 1.0


def test_wildlife_refreshes_shared_memory_when_threat_is_seen_again():
    rabbit, player = Actor(4, 3), Actor(5, 3)
    wildlife_decide(rabbit, player, 10)

    player.x = 6
    refreshed = wildlife_decide(rabbit, player, 12)

    assert refreshed.state == "flee"
    assert rabbit.ai_last_seen_position == (6, 3)
    assert rabbit.ai_last_seen_tick == 12
    assert rabbit.ai_memory_confidence == 1.0


def test_wildlife_continues_fleeing_briefly_after_losing_sight():
    rabbit, player = Actor(4, 3), Actor(5, 3)
    wildlife_decide(rabbit, player, 10)
    result = wildlife_decide(rabbit, None, 11)
    assert result.state == "flee"
    assert result.step is not None


def test_wildlife_starts_grazing_after_threat_passes():
    rabbit, player = Actor(4, 3), Actor(5, 3)
    wildlife_decide(rabbit, player, 10)
    result = wildlife_decide(rabbit, None, 14)
    assert result.state == "graze"
    assert result.step is None


def test_grazing_wildlife_wanders_after_graze_interval():
    rabbit = Actor(4, 3)
    first = wildlife_decide(rabbit, None, 10)
    second = wildlife_decide(rabbit, None, 14)
    assert first.state == "graze"
    assert second.state == "wander"
    assert second.step is not None
    assert abs(second.step[0]) + abs(second.step[1]) == 1


def test_wildlife_seeks_nearest_grass_when_off_forage_tile():
    rabbit = Actor(1, 1)
    grid = [[2 for _ in row] for row in open_grid()]
    grid[1][2] = GRASS
    result = wildlife_decide(rabbit, None, 10, grid=grid)
    assert result.state == "seek_food"
    assert result.step == (1, 0)


def test_fleeing_wildlife_never_steps_into_occupied_cell():
    rabbit, player = Actor(4, 3), Actor(5, 3)
    result = wildlife_decide(rabbit, player, 10,
                             occupied={(3, 3), (4, 2), (4, 4)})
    assert result.state == "flee"
    assert result.step is None

def test_wolf_chases_player_across_ticks_then_attacks_in_reach():
    wolf, player = Actor(1, 1), Actor(8, 1)

    for tick in range(6):
        result = decide(wolf, player, tick)
        assert result.state == "chase"
        assert result.step is not None
        assert abs(result.step[0]) + abs(result.step[1]) == 1
        wolf.x += result.step[0]
        wolf.y += result.step[1]

    assert (wolf.x, wolf.y) == (7, 1)
    result = decide(wolf, player, 6)
    assert result.state == "attack"
    assert result.should_attack is True


def test_wolf_loses_interest_before_memory_expires_then_returns_to_patrol():
    wolf, player = Actor(1, 1), Actor(5, 1)
    decide(wolf, player, 20)

    states = []
    memory_retained_when_patrol_begins = False
    for tick in range(21, 27):
        states.append(decide(wolf, None, tick).state)
        if tick == 24:
            # Confidence has fallen below PATROL priority, but the memory
            # window itself has not expired yet (age 4 of 5).
            memory_retained_when_patrol_begins = (
                wolf.ai_last_seen_position == (5, 1)
                and wolf.ai_last_seen_tick == 20
            )

    assert states == ["investigate"] * 3 + ["patrol"] * 3
    assert memory_retained_when_patrol_begins
    assert wolf.ai_last_seen_position is None
    assert wolf.ai_last_seen_tick is None


def test_deer_uses_its_larger_flee_radius():
    deer, player = Actor(4, 3), Actor(11, 3)
    result = wildlife_decide(deer, player, 10, flee_radius=8, flee_ticks=5)

    assert result.state == "flee"
    assert result.step == (-1, 0)
    assert deer.ai_last_seen_position == (11, 3)
    assert deer.ai_last_seen_tick == 10
    assert deer.ai_memory_confidence == 1.0


def test_rabbit_does_not_flee_from_threat_outside_its_radius():
    rabbit, player = Actor(4, 3), Actor(11, 3)

    result = wildlife_decide(rabbit, player, 10, flee_radius=6)

    assert result.state == "graze"
    assert result.step is None
    assert rabbit.ai_last_seen_position is None
    assert rabbit.ai_last_seen_tick is None


def test_wildlife_leaves_flee_state_after_timer_expires():
    rabbit, player = Actor(4, 3), Actor(5, 3)
    first = wildlife_decide(rabbit, player, 10, flee_ticks=3)
    at_deadline = wildlife_decide(rabbit, None, 13, flee_ticks=3)
    after_deadline = wildlife_decide(rabbit, None, 14, flee_ticks=3)

    assert first.state == "flee"
    assert at_deadline.state == "flee"
    assert after_deadline.state == "graze"
    assert rabbit.ai_last_seen_position is None
    assert rabbit.ai_last_seen_tick is None
    assert rabbit.ai_memory_confidence == 0.0


def test_wildlife_fsm_progresses_from_flee_to_graze_to_wander():
    rabbit, player = Actor(4, 3), Actor(5, 3)

    states = [
        wildlife_decide(rabbit, player, 10).state,
        wildlife_decide(rabbit, None, 14).state,
        wildlife_decide(rabbit, None, 18).state,
    ]

    assert states == ["flee", "graze", "wander"]
    assert all(state in {"flee", "graze", "wander", "seek_food"} for state in states)




def test_perception_selects_nearest_visible_living_target():
    wolf = Actor(1, 1)
    farther = Actor(7, 1)
    nearer = Actor(4, 1)
    dead = Actor(2, 1)
    dead.hp = 0
    grid = open_grid()

    target, distance = perceive_target(
        wolf, (farther, dead, nearer), grid, 8, has_los,
    )

    assert target is nearer
    assert distance == 3


def test_shared_dispatcher_uses_hostile_controller():
    wolf, player = Actor(1, 1), Actor(5, 1)
    result = decide_npc_action(
        wolf, player, open_grid(), set(), 10,
        hostile=True, walkable=walkable, bfs_step=bfs_step,
        has_los=has_los, in_reach=in_reach, sight=8,
    )

    assert result.state == "chase"
    assert result.step == (1, 0)
    assert wolf.ai_last_seen_position == (5, 1)


def test_shared_dispatcher_uses_species_wildlife_profile():
    rabbit, player = Actor(4, 3), Actor(5, 3)
    profile = dict(flee_radius=6, flee_ticks=3, graze_ticks=4, forage_radius=5)
    result = decide_npc_action(
        rabbit, player, open_grid(), set(), 10,
        wildlife_profile=profile, forage_tiles=(GRASS,),
        walkable=walkable, bfs_step=bfs_step,
        has_los=has_los, in_reach=in_reach, sight=8,
    )

    assert result.state == "flee"
    assert result.step == (-1, 0)


def test_shared_dispatcher_handles_profileless_skittish_animals():
    fox, player = Actor(4, 3), Actor(5, 3)
    fox.skittish = True
    fox.kind = "animal"
    result = decide_npc_action(
        fox, player, open_grid(), set(), 10,
        walkable=walkable, bfs_step=bfs_step,
        has_los=has_los, in_reach=in_reach, sight=8, flee_radius=4,
    )

    assert result.state == "flee"
    assert result.step == (-1, 0)


def test_shared_dispatcher_returns_idle_for_unthreatened_skittish_animal():
    fox = Actor(4, 3)
    fox.skittish = True
    fox.kind = "animal"
    result = decide_npc_action(
        fox, None, open_grid(), set(), 10,
        walkable=walkable, bfs_step=bfs_step,
        has_los=has_los, in_reach=in_reach, sight=8, flee_radius=4,
    )

    assert result.state == "idle"



def test_single_player_combat_uses_shared_hostile_controller():
    player = Player(8, 1)
    level = Level("AI test", open_grid())
    wolf = spawn(1, 1, "s")
    level.entities.append(wolf)
    state = {
        "player": player,
        "current": level,
        "log": [],
        "clock": 10,
    }

    monsters_turn(state)

    assert wolf.ai_state == "chase"
    assert (wolf.x, wolf.y) == (2, 1)
    assert wolf.ai_last_seen_position == (8, 1)



def _provoked_resting_villager_state(player_position, attacked_position):
    villager = Entity(
        2, 3, "v", "Житель", 12, (2, 2), verb="бьёт", kind="peaceful",
    )
    villager.ai_state = "rest"
    attacked = Entity(
        attacked_position[0], attacked_position[1],
        "x", "Цель нападения", 12, 1, kind="enemy",
    )
    assert provoke([villager], attacked) is True

    level = Level("REST interrupt test", open_grid())
    level.entities.append(villager)
    state = {
        "player": Player(*player_position),
        "current": level,
        "log": [],
        "clock": 10,
    }
    return villager, state


def test_provoked_resting_villager_can_chase_player():
    villager, state = _provoked_resting_villager_state(
        player_position=(5, 3), attacked_position=(6, 3),
    )

    monsters_turn(state)

    assert villager.angry is True
    assert villager.ai_state == "chase"
    assert villager.ai_last_seen_position == (5, 3)


def test_provoked_resting_villager_can_attack_player():
    villager, state = _provoked_resting_villager_state(
        player_position=(3, 3), attacked_position=(4, 3),
    )

    monsters_turn(state)

    assert villager.angry is True
    assert villager.ai_state == "attack"
    assert any("бьёт тебя" in entry for entry in state["log"])


def test_wildlife_alarm_reaches_nearby_members_of_the_same_species():
    source = spawn(4, 7, "k")
    nearby_rabbit = spawn(4, 13, "k")
    distant_rabbit = spawn(12, 7, "k")
    nearby_deer = spawn(5, 7, "d")
    player = Player(4, 1)
    entities = [source, nearby_rabbit, distant_rabbit, nearby_deer]

    alerted = _share_wildlife_alarm(
        entities, player, open_grid(20, 20), tick=20,
    )

    assert alerted == 1
    assert nearby_rabbit.ai_last_seen_position == (4, 1)
    assert nearby_rabbit.ai_last_seen_tick == 20
    assert distant_rabbit.ai_last_seen_position is None
    assert nearby_deer.ai_last_seen_position is None

    response = wildlife_decide(nearby_rabbit, None, 21, grid=open_grid(20, 20))
    assert response.state == "flee"
    assert response.step is not None


def test_wildlife_alarm_does_not_relay_a_recipients_old_memory():
    alerted_rabbit = spawn(1, 1, "k")
    alerted_rabbit.ai_last_seen_position = (5, 3)
    alerted_rabbit.ai_last_seen_tick = 10
    nearby_rabbit = spawn(4, 1, "k")
    player = Player(11, 7)

    alerted = _share_wildlife_alarm(
        [alerted_rabbit, nearby_rabbit], player, open_grid(), tick=11,
    )

    assert alerted == 0
    assert nearby_rabbit.ai_last_seen_position is None


def test_world_tick_runs_wildlife_ai_for_livestock_and_penned_animals(monkeypatch):
    livestock = Entity(3, 3, "C", "Корова", 10, 2, kind="livestock")
    penned_animal = Entity(8, 8, "A", "Животное в загоне", 10, 2, kind="animal")
    penned_animal.pen_bounds = (7, 7, 9, 9)

    level = Level("World tick AI test", open_grid(12, 12))
    level.entities.extend((livestock, penned_animal))
    state = {
        "player": Player(1, 1),
        "world": level,
        "current": level,
        "mode": game_logic.MODE_EXPLORE,
        "clock": 0,
        "log": [],
    }

    # Keep the test focused on world_tick's dispatch and the real AI controller.
    for name in (
        "advance_day_clock",
        "_advance_crops",
        "advance_livestock",
        "update_villagers",
        "advance_village_production",
    ):
        monkeypatch.setattr(game_logic, name, lambda *_args, **_kwargs: None)
    monkeypatch.setattr(game_logic, "should_update_npc", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(
        game_logic, "RNG", SimpleNamespace(random=lambda: 0.0),
    )

    game_logic.world_tick(state)

    assert livestock.ai_state == "graze"
    assert penned_animal.ai_state == "graze"

