"""Shared grid-based finite-state decision pipeline for NPCs."""
from dataclasses import dataclass

from .states import (
    ATTACK, CHASE, FLEE, GRAZE, IDLE, INVESTIGATE, PATROL,
    RETURN, SEEK_FOOD, WANDER,
)
from .performance import without_occupancy_cells, with_occupancy_cells
from .blackboard import build_blackboard
from .transitions import transition
from .utility import (
    choose_hostile_goal, choose_villager_goal, choose_wildlife_goal,
)
from .needs import update_hunger


@dataclass(frozen=True)
class Decision:
    """One NPC decision for the current world tick."""

    state: str
    step: tuple[int, int] | None = None
    target: object | None = None
    should_attack: bool = False
    reason: str | None = None


def _home_position(npc):
    home = getattr(npc, "home_pos", None)
    if home is None:
        home = getattr(npc, "home", None)
    return tuple(home) if home is not None else (npc.x, npc.y)


def _valid_walkable(grid, position, walkable):
    x, y = position
    return (walkable is not None and 0 <= y < len(grid)
            and 0 <= x < len(grid[0]) and walkable(grid, x, y))


def _ensure_patrol_route(npc, grid, walkable, radius):
    """Return currently walkable waypoints without mutating the configured route."""
    configured_route = list(getattr(npc, "patrol_route", ()) or ())
    route = [
        tuple(point) for point in configured_route
        if isinstance(point, (tuple, list)) and len(point) == 2
        and _valid_walkable(grid, tuple(point), walkable)
    ]

    if not route:
        generated_route = getattr(npc, "ai_generated_patrol_route", None)
        if generated_route is None:
            home_x, home_y = _home_position(npc)
            offsets = (
                (-radius, -radius), (0, -radius), (radius, -radius),
                (radius, 0), (radius, radius), (0, radius),
                (-radius, radius), (-radius, 0),
            )
            generated_route = [
                (home_x + dx, home_y + dy)
                for dx, dy in offsets
                if _valid_walkable(grid, (home_x + dx, home_y + dy), walkable)
            ]
            if not generated_route and _valid_walkable(
                grid, (home_x, home_y), walkable,
            ):
                generated_route = [(home_x, home_y)]
            npc.ai_generated_patrol_route = tuple(generated_route) or None

        route = [
            tuple(point) for point in (generated_route or ())
            if isinstance(point, (tuple, list)) and len(point) == 2
            and _valid_walkable(grid, tuple(point), walkable)
        ]

    if route:
        index = int(getattr(npc, "ai_patrol_index", 0)) % len(route)
        npc.ai_patrol_index = index
    else:
        npc.ai_patrol_index = 0
    return route

def _patrol_action(npc, grid, occupied, *, walkable, bfs_step, patrol_radius, tick=None):
    npc.ai_returning_home = False
    if walkable is None:
        transition(npc, PATROL, "following patrol route", tick=tick)
        return Decision(PATROL)
    route = _ensure_patrol_route(npc, grid, walkable, patrol_radius)
    if not route:
        transition(npc, IDLE, "no valid behavior available", tick=tick)
        return Decision(IDLE)
    blocked = without_occupancy_cells(occupied, (npc.x, npc.y))
    start_index = int(getattr(npc, "ai_patrol_index", 0)) % len(route)
    for offset in range(len(route)):
        index = (start_index + offset) % len(route)
        waypoint = route[index]
        if (npc.x, npc.y) == waypoint:
            index = (index + 1) % len(route)
            waypoint = route[index]
        if (npc.x, npc.y) == waypoint:
            continue
        step = bfs_step(grid, (npc.x, npc.y), waypoint, blocked, max_dist=16)
        if step is not None:
            npc.ai_patrol_index = index
            transition(npc, PATROL, "following patrol route", tick=tick)
            return Decision(PATROL, step=step)
    transition(npc, PATROL, "following patrol route", tick=tick)
    return Decision(PATROL)


def _return_action(npc, grid, occupied, *, walkable, bfs_step,
                   patrol_radius, tick=None):
    home = tuple(_home_position(npc))
    if (npc.x, npc.y) == home:
        npc.ai_returning_home = False
        return _patrol_action(
            npc, grid, occupied, walkable=walkable, bfs_step=bfs_step,
            patrol_radius=patrol_radius, tick=tick,
        )
    blocked = without_occupancy_cells(occupied, (npc.x, npc.y))
    step = bfs_step(grid, (npc.x, npc.y), home, blocked, max_dist=32)
    transition(npc, RETURN, "returning to home position", tick=tick)
    return Decision(RETURN, step=step)


def decide_hostile_action(
    npc,
    visible_target,
    grid,
    occupied,
    tick,
    *,
    sight,
    memory_ticks,
    has_los,
    bfs_step,
    in_reach,
    walkable=None,
    patrol_radius=3,
    return_radius=8,
):
    """Choose a state and at most one cardinal grid step for a hostile NPC.

    ``visible_target`` must already have passed the caller's perception rules.
    The controller stores only the last known player position and the tick when
    it was observed; it never stores or receives private client state.
    """
    position = (npc.x, npc.y)
    occupied = without_occupancy_cells(occupied, position)
    blackboard = build_blackboard(
        npc, visible_target, tick, memory_ticks,
    )
    if (blackboard.last_known_position is not None
            and not blackboard.memory_valid):
        npc.ai_last_seen_position = None
        npc.ai_last_seen_tick = None
        npc.ai_returning_home = True
    home = tuple(_home_position(npc))
    home_distance = max(abs(position[0] - home[0]), abs(position[1] - home[1]))
    goal = choose_hostile_goal(
        visible_target=visible_target is not None,
        can_attack=(
            visible_target is not None
            and in_reach(
                visible_target.x - npc.x, visible_target.y - npc.y,
                getattr(npc, "reach", 1),
            )
        ),
        memory_valid=blackboard.memory_valid,
        memory_confidence=blackboard.memory_confidence,
        returning_home=getattr(npc, "ai_returning_home", False),
        outside_leash=home_distance > return_radius,
    )

    if goal.state == ATTACK:
        transition(npc, ATTACK, goal.reason, tick=tick)
        return Decision(
            ATTACK, target=visible_target, should_attack=True,
            reason=goal.reason,
        )

    if goal.state == CHASE:
        target_pos = blackboard.visible_target_position
        transition(npc, CHASE, goal.reason, tick=tick)
        blocked = with_occupancy_cells(occupied, target_pos)
        step = bfs_step(grid, position, target_pos, blocked, max_dist=12)
        return Decision(CHASE, step=step, target=visible_target, reason=goal.reason)

    if goal.state == INVESTIGATE:
        last_position = blackboard.last_known_position
        transition(npc, INVESTIGATE, goal.reason, tick=tick)
        # Reaching the last known position ends movement, not the memory window.
        if last_position == position or last_position in occupied:
            return Decision(INVESTIGATE, reason=goal.reason)
        step = bfs_step(grid, position, last_position, occupied, max_dist=12)
        return Decision(INVESTIGATE, step=step, reason=goal.reason)

    if goal.state == RETURN:
        return _return_action(
            npc, grid, occupied, walkable=walkable, bfs_step=bfs_step,
            patrol_radius=patrol_radius, tick=tick,
        )

    return _patrol_action(
        npc, grid, occupied, walkable=walkable, bfs_step=bfs_step,
        patrol_radius=patrol_radius, tick=tick,
    )


def decide_wildlife_action(
    npc, visible_threat, grid, occupied, tick, *,
    flee_radius, flee_ticks, graze_ticks, forage_radius, forage_tiles,
    walkable, bfs_step,
):
    """Choose wildlife behavior through the shared Blackboard and Utility AI."""
    position = (npc.x, npc.y)
    occupied = without_occupancy_cells(occupied, position)

    remembered_threat = None
    if visible_threat is not None:
        distance = max(
            abs(visible_threat.x - npc.x),
            abs(visible_threat.y - npc.y),
        )
        if distance <= flee_radius:
            remembered_threat = visible_threat

    blackboard = build_blackboard(
        npc, remembered_threat, tick, flee_ticks,
    )
    hunger = update_hunger(npc, tick)
    if (blackboard.last_known_position is not None
            and not blackboard.memory_valid):
        npc.ai_last_seen_position = None
        npc.ai_last_seen_tick = None

    on_forage = grid[npc.y][npc.x] in forage_tiles
    grazing_active = on_forage and (
        npc.ai_state != GRAZE
        or tick < getattr(npc, "ai_graze_until", tick)
    )
    goal = choose_wildlife_goal(
        threat_memory_valid=blackboard.memory_valid,
        memory_confidence=blackboard.memory_confidence,
        on_forage=on_forage,
        grazing_active=grazing_active,
        hunger=hunger,
    )

    if goal.state == FLEE:
        threat_position = blackboard.last_known_position
        transition(npc, FLEE, goal.reason, tick=tick)
        current_distance = max(
            abs(npc.x - threat_position[0]),
            abs(npc.y - threat_position[1]),
        )
        options = []
        for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = npc.x + step[0], npc.y + step[1]
            if not walkable(grid, nx, ny) or (nx, ny) in occupied:
                continue
            distance = max(
                abs(nx - threat_position[0]),
                abs(ny - threat_position[1]),
            )
            if distance > current_distance:
                options.append((distance, step))
        if options:
            best_distance = max(distance for distance, _ in options)
            best_steps = sorted(
                step for distance, step in options
                if distance == best_distance
            )
            index = (tick + npc.x * 31 + npc.y * 17) % len(best_steps)
            return Decision(FLEE, step=best_steps[index], reason=goal.reason)
        return Decision(FLEE, reason=goal.reason)

    if goal.state == GRAZE:
        if npc.ai_state != GRAZE:
            transition(npc, GRAZE, goal.reason, tick=tick)
            npc.ai_graze_until = tick + graze_ticks
        return Decision(GRAZE, reason=goal.reason)

    if goal.state == WANDER:
        options = []
        for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = npc.x + step[0], npc.y + step[1]
            if walkable(grid, nx, ny) and (nx, ny) not in occupied:
                options.append(step)
        transition(npc, WANDER, goal.reason, tick=tick)
        npc.ai_graze_until = tick + graze_ticks
        if not options:
            return Decision(WANDER, reason=goal.reason)
        options.sort()
        index = (tick + npc.x * 31 + npc.y * 17) % len(options)
        return Decision(WANDER, step=options[index], reason=goal.reason)

    transition(npc, SEEK_FOOD, goal.reason, tick=tick)
    goals = []
    y0, y1 = max(0, npc.y - forage_radius), min(len(grid), npc.y + forage_radius + 1)
    x0, x1 = max(0, npc.x - forage_radius), min(len(grid[0]), npc.x + forage_radius + 1)
    for y in range(y0, y1):
        for x in range(x0, x1):
            if (x, y) != position and grid[y][x] in forage_tiles:
                goals.append((abs(x - npc.x) + abs(y - npc.y), y, x))
    for _, y, x in sorted(goals):
        step = bfs_step(grid, position, (x, y), occupied, max_dist=forage_radius)
        if step is not None:
            return Decision(SEEK_FOOD, step=step, reason=goal.reason)
    return Decision(SEEK_FOOD, reason=goal.reason)



def perceive_target(npc, candidates, grid, sight, has_los, *, actor=None):
    """Return the nearest living, line-of-sight target within sight range.

    actor adapts a candidate such as a multiplayer session to the entity
    whose position and hit points should be perceived. The candidate itself is
    returned so callers retain their session/ownership context.
    """
    best_candidate = None
    best_distance = None
    for candidate in candidates:
        target = actor(candidate) if actor is not None else candidate
        if target is None or getattr(target, "hp", 1) <= 0:
            continue
        distance = max(abs(target.x - npc.x), abs(target.y - npc.y))
        if distance > sight or (best_distance is not None and distance >= best_distance):
            continue
        if not has_los(grid, npc.x, npc.y, target.x, target.y):
            continue
        best_candidate = candidate
        best_distance = distance
    return best_candidate, best_distance


def decide_flee_action(npc, visible_threat, grid, occupied, *,
                       flee_radius, walkable, tick=None):
    """Choose a safe cardinal step away from a nearby visible threat."""
    if visible_threat is None:
        transition(npc, IDLE, "no valid behavior available", tick=tick)
        return Decision(IDLE)

    threat_pos = (visible_threat.x, visible_threat.y)
    current_distance = max(abs(npc.x - threat_pos[0]),
                           abs(npc.y - threat_pos[1]))
    if current_distance > flee_radius:
        transition(npc, IDLE, "no valid behavior available", tick=tick)
        return Decision(IDLE)

    blocked = without_occupancy_cells(occupied, (npc.x, npc.y))
    options = []
    for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nx, ny = npc.x + step[0], npc.y + step[1]
        if not walkable(grid, nx, ny) or (nx, ny) in blocked:
            continue
        distance = max(abs(nx - threat_pos[0]), abs(ny - threat_pos[1]))
        if distance > current_distance:
            options.append((distance, step))
    transition(npc, FLEE, "escaping visible threat", tick=tick)
    if not options:
        return Decision(FLEE)
    best_distance = max(distance for distance, _ in options)
    best_steps = sorted(step for distance, step in options
                        if distance == best_distance)
    # Stable tie-breaking avoids random-number coupling between simulation loops.
    index = (npc.x * 31 + npc.y * 17) % len(best_steps)
    return Decision(FLEE, step=best_steps[index])


def decide_villager_action(
    npc, visible_threat, grid, occupied, tick, *,
    scheduled_state, scheduled_target, home_target, energy, resting=False,
    memory_ticks=5, walkable, bfs_step, defer_pathfinding=False,
):
    """Choose a resident's next intention through shared memory and Utility AI.

    Profession and time-of-day provide a preferred state and destination.
    Recovery can override that preference, while a visible or remembered
    hostile threat has the highest priority. Movement remains a single
    cardinal step supplied by the calling simulation.
    """
    position = (npc.x, npc.y)
    occupied = without_occupancy_cells(occupied, position)
    blackboard = build_blackboard(
        npc, visible_threat, tick, memory_ticks,
    )
    if (blackboard.last_known_position is not None
            and not blackboard.memory_valid):
        npc.ai_last_seen_position = None
        npc.ai_last_seen_tick = None

    goal = choose_villager_goal(
        scheduled_state=scheduled_state,
        energy=energy,
        resting=resting,
        threat_memory_valid=blackboard.memory_valid,
        memory_confidence=blackboard.memory_confidence,
    )

    if goal.state == FLEE:
        threat_position = blackboard.last_known_position
        options = []
        if threat_position is not None:
            current_distance = max(
                abs(position[0] - threat_position[0]),
                abs(position[1] - threat_position[1]),
            )
            for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = position[0] + step[0], position[1] + step[1]
                if not walkable(grid, nx, ny) or (nx, ny) in occupied:
                    continue
                distance = max(
                    abs(nx - threat_position[0]),
                    abs(ny - threat_position[1]),
                )
                if distance > current_distance:
                    options.append((distance, step))
        transition(npc, FLEE, goal.reason, tick=tick)
        if not options:
            return Decision(FLEE, target=threat_position, reason=goal.reason)
        best_distance = max(distance for distance, _step in options)
        best_steps = sorted(
            step for distance, step in options if distance == best_distance
        )
        index = (tick + npc.x * 31 + npc.y * 17) % len(best_steps)
        return Decision(
            FLEE, step=best_steps[index], target=threat_position,
            reason=goal.reason,
        )

    target = home_target if goal.state == REST else scheduled_target
    target = tuple(target) if target is not None else position
    transition(npc, goal.state, goal.reason, tick=tick)
    if target == position or defer_pathfinding:
        return Decision(goal.state, target=target, reason=goal.reason)

    step = bfs_step(grid, position, target, occupied, max_dist=32)
    return Decision(goal.state, step=step, target=target, reason=goal.reason)


def decide_npc_action(
    npc, visible_target, grid, occupied, tick, *,
    hostile=False, wildlife_profile=None, villager_context=None, forage_tiles=(),
    walkable, bfs_step, has_los=None, in_reach=None, sight=0, memory_ticks=5,
    flee_radius=4,
):
    """Shared NPC decision entry point used by every game mode.

    Perception is supplied by the caller. Hostile, wildlife, and villager
    profiles share Blackboard memory, Utility AI, and FSM execution; schedule
    targets are contextual preferences rather than a separate decision path.
    Player-owned livestock retain their husbandry-specific execution.
    """
    if hostile:
        return decide_hostile_action(
            npc, visible_target, grid, occupied, tick,
            sight=sight, memory_ticks=memory_ticks,
            has_los=has_los, bfs_step=bfs_step, in_reach=in_reach,
            walkable=walkable,
        )
    if wildlife_profile is not None:
        # alarm_radius belongs to the social-alarm broadcaster, not the
        # per-animal decision function. Keep profile metadata out of kwargs.
        decision_profile = {
            key: wildlife_profile[key]
            for key in ("flee_radius", "flee_ticks", "graze_ticks", "forage_radius")
            if key in wildlife_profile
        }
        return decide_wildlife_action(
            npc, visible_target, grid, occupied, tick,
            **decision_profile, forage_tiles=forage_tiles,
            walkable=walkable, bfs_step=bfs_step,
        )
    if villager_context is not None:
        return decide_villager_action(
            npc, visible_target, grid, occupied, tick,
            **villager_context, walkable=walkable, bfs_step=bfs_step,
        )
    if getattr(npc, "skittish", False) or (
        getattr(npc, "kind", None) == "animal" and getattr(npc, "angry", False)
    ):
        return decide_flee_action(
            npc, visible_target, grid, occupied,
            flee_radius=flee_radius, walkable=walkable, tick=tick,
        )
    transition(npc, IDLE, "no valid behavior available", tick=tick)
    return Decision(IDLE)
