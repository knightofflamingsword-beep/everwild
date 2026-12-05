"""Village clock, resident schedules, and compatibility facade.

Construction is implemented in village_layout.py; crop, herd, and trading
production lives in village_production.py. The imports below intentionally
re-export the previous village_sim API for existing callers.
"""
from collections import deque
import logging

from config import (
    DOOR, FARMLAND, FENCE, FENCE_GATE, FLOOR, GRASS, ROAD, RNG, SIGHT, WALKABLE,
)
from data import CROPS, LIVESTOCK
from economy import VillageEconomy
from caravans import advance_caravans, load_trader_cargo
from entities import spawn
from mechanics import has_los, walkable
from ai.controller import decide_npc_action, perceive_target
from ai.needs import update_energy
from ai.states import FLEE, IDLE, PATROL, REST, RETURN, WORK
from village_constants import (
    DAY_LENGTH_TICKS, TICKS_PER_GAME_MINUTE, START_MINUTES, PHASES,
    PHASE_LABELS, PHASE_MESSAGES, PROFESSION_NAMES, PROFESSION_TASKS,
    MOVE_CHANCE, GUARD_PATROL_TICKS, MAX_PATH_LENGTH,
    FARMER_SOW_INTERVAL, NPC_CROP_GROWTH_MULTIPLIER, NPC_CROP_MATURE_DELAY,
    VILLAGE_PRODUCT_TIME_MULTIPLIER, HERD_BREED_INTERVAL_DAYS,
    HERD_MATURITY_DAYS, TRADER_LOAD_INTERVAL, TRADER_LOAD_LIMIT,
)
from village_data import ANIMAL_BY_CHAR
from village_layout import (
    _manhattan, _edge_distance, _rectangle_positions, _find_pen_rectangle,
    _build_species_pen, _build_pens, _find_field_patch, _free_pen_cells,
    _local_herd_targets, _prepare_local_herd, _inside, _free_walk_tiles,
    _choose_home, _choose_work, initialize_villages,
)
from village_production import (
    _choose_crop, _advance_village_fields, _local_animals,
    _advance_village_herd, _free_cell_in_pen, _advance_breeding_and_meat,
    _consume_daily_food, advance_village_production,
)


def phase_for_tick(day_tick):
    tick = int(day_tick) % DAY_LENGTH_TICKS
    for start, end, phase, _label in PHASES:
        if start <= tick < end:
            return phase
    return 'night'


def clock_minutes(state):
    tick = int(state.get('day_tick', 0)) % DAY_LENGTH_TICKS
    return int((START_MINUTES + tick * TICKS_PER_GAME_MINUTE) % 1440)


def clock_text(state):
    minutes = clock_minutes(state)
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def phase_label(state):
    phase = state.get('day_phase') or phase_for_tick(state.get('day_tick', 0))
    return PHASE_LABELS.get(phase, 'День')


def advance_day_clock(state):
    """Продвигает игровые часы на один тик. Возвращает True при смене фазы."""
    old_phase = state.get('day_phase', phase_for_tick(state.get('day_tick', 0)))
    next_tick = int(state.get('day_tick', 0)) + 1
    if next_tick >= DAY_LENGTH_TICKS:
        next_tick = 0
        state['day_number'] = int(state.get('day_number', 1)) + 1
    state['day_tick'] = next_tick
    new_phase = phase_for_tick(next_tick)
    state['day_phase'] = new_phase
    changed = new_phase != old_phase
    if changed:
        state['log'].append(PHASE_MESSAGES[new_phase])
    return changed




def _schedule_for(entity, phase, day_tick):
    role = getattr(entity, 'profession', 'resident')
    home = getattr(entity, 'home_pos', entity.home)
    work = getattr(entity, 'work_pos', entity.home)

    if role == 'guard':
        route = getattr(entity, 'patrol_route', None) or [work]
        index = (day_tick // GUARD_PATROL_TICKS) % len(route)
        return 'дежурит и патрулирует', route[index]

    if role == 'elder':
        if phase == 'day':
            return 'принимает жителей в ратуше', work
        return 'отдыхает дома', home

    if phase in ('dawn', 'day'):
        task = {
            'crop_farmer': 'работает на поле',
            'herder': 'ухаживает за скотом в загоне',
            'trader': 'торгует на рынке',
            'resident': 'занимается делами деревни',
        }.get(role, 'работает')
        return task, work

    if phase == 'evening':
        return 'возвращается домой', home
    return 'спит', home


def _find_step(grid, start, goal, blocked, max_dist=MAX_PATH_LENGTH,
               profiler=None):
    """Ограниченный BFS для небольших деревенских маршрутов."""
    if start == goal:
        if profiler:
            profiler.increment('villager_path_same_position')
        return None
    width = len(grid[0])
    height = len(grid)
    queue = deque([(start, 0)])
    parent = {start: None}
    distance_limit_reached = False
    while queue:
        current, distance = queue.popleft()
        if profiler:
            profiler.increment('villager_path_nodes')
        if current == goal:
            path = []
            node = current
            while parent[node] is not None:
                path.append(node)
                node = parent[node]
            path.reverse()
            if path:
                return path[0][0] - start[0], path[0][1] - start[1]
            return None
        if distance >= max_dist:
            distance_limit_reached = True
            continue
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nxt = (current[0] + dx, current[1] + dy)
            if nxt in parent:
                continue
            nx, ny = nxt
            if not (0 <= nx < width and 0 <= ny < height):
                continue
            if nxt != goal and (grid[ny][nx] not in WALKABLE or nxt in blocked):
                continue
            if nxt == goal and grid[ny][nx] not in WALKABLE:
                continue
            parent[nxt] = current
            queue.append((nxt, distance + 1))
    if profiler:
        reason = ('villager_path_limit_truncated' if distance_limit_reached
                  else 'villager_path_exhausted_failures')
        profiler.increment(reason)
    return None


def _nearest_free_destination(grid, target, occupied, radius=2):
    if target not in occupied and grid[target[1]][target[0]] in WALKABLE:
        return target
    candidates = []
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            pos = (target[0] + dx, target[1] + dy)
            x, y = pos
            if not (0 <= y < len(grid) and 0 <= x < len(grid[0])):
                continue
            if pos in occupied or grid[y][x] not in WALKABLE:
                continue
            candidates.append(pos)
    return min(candidates, key=lambda p: _manhattan(p, target)) if candidates else None


def update_villagers(state, profiler=None):
    """Update residents through shared perception, memory, Utility AI and FSM."""
    world = state['world']
    phase = state.get('day_phase', phase_for_tick(state.get('day_tick', 0)))
    day_tick = int(state.get('day_tick', 0))
    player_on_surface = state.get('current') is world
    player = state['player']

    villagers = [
        entity for entity in world.entities
        if (entity.hp > 0 and getattr(entity, 'profession', None)
            and not getattr(entity, 'angry', False))
    ]
    occupied = {(entity.x, entity.y) for entity in world.entities if entity.hp > 0}
    occupied.update(state.get('player_cells', ()))
    # Compatibility with single-player mode and older callers.
    if player_on_surface and not state.get('player_cells'):
        occupied.add((player.x, player.y))

    threats = tuple(
        entity for entity in world.entities
        if entity.hp > 0 and (
            getattr(entity, 'kind', None) == 'enemy'
            or (getattr(entity, 'kind', None) == 'peaceful'
                and getattr(entity, 'angry', False))
            or (getattr(entity, 'kind', None) == 'animal'
                and getattr(entity, 'angry', False))
        )
    )

    def find_villager_step(grid, start, goal, occupied_cells,
                           max_dist=MAX_PATH_LENGTH):
        if profiler:
            profiler.increment('villager_path_searches')
        return _find_step(
            grid, start, goal, occupied_cells,
            max_dist=min(max_dist, MAX_PATH_LENGTH), profiler=profiler,
        )

    moving = at_target = caravans = 0
    for entity in villagers:
        try:
            if getattr(entity, 'caravan_status', None) in ('outbound', 'returning'):
                caravans += 1
                continue

            task, scheduled_target = _schedule_for(entity, phase, day_tick)
            position = (entity.x, entity.y)
            home = tuple(getattr(
                entity, 'home_pos', getattr(entity, 'home', position),
            ))
            scheduled_target = tuple(scheduled_target)
            clock = int(state.get('clock', day_tick))

            visible_threat, _distance = perceive_target(
                entity, threats, world.grid, SIGHT, has_los,
            )
            resting_at_home = (
                position == home
                and (phase == 'night' or getattr(entity, 'ai_state', IDLE) == REST)
                and visible_threat is None
                and getattr(entity, 'ai_state', IDLE) != FLEE
            )
            energy = update_energy(entity, clock, resting=resting_at_home)

            if getattr(entity, 'profession', None) == 'guard':
                scheduled_state = PATROL
            elif scheduled_target == home and position != home:
                scheduled_state = RETURN
            elif scheduled_target == home:
                scheduled_state = REST if phase == 'night' or 'отдыхает' in task else IDLE
            else:
                scheduled_state = WORK

            blocked = occupied - {position}
            destination = _nearest_free_destination(
                world.grid, scheduled_target, blocked,
            )
            if destination is None:
                destination = position
            rest_destination = _nearest_free_destination(
                world.grid, home, blocked,
            )
            if rest_destination is None:
                rest_destination = position

            decision = decide_npc_action(
                entity, visible_threat, world.grid, blocked, clock,
                villager_context={
                    'scheduled_state': scheduled_state,
                    'scheduled_target': destination,
                    'home_target': rest_destination,
                    'energy': energy,
                    'resting': getattr(entity, 'ai_state', IDLE) == REST,
                    'memory_ticks': 5,
                    'defer_pathfinding': True,
                },
                walkable=walkable,
                bfs_step=find_villager_step,
                has_los=has_los,
                in_reach=None,
                sight=SIGHT,
            )

            if decision.state == FLEE:
                task = 'убегает от угрозы'
            elif decision.state == REST:
                task = 'отдыхает дома' if position == home else 'возвращается отдыхать'
            if decision.state in (FLEE, REST):
                entity.current_task = task
            else:
                entity.current_task = (
                    task if position == decision.target else f'идёт: {task}'
                )
            entity.schedule_phase = phase
            entity.schedule_target = scheduled_target

            if position == decision.target:
                at_target += 1
                continue
            moving += 1
            if decision.state != FLEE and RNG.random() > MOVE_CHANCE:
                continue

            if profiler:
                profiler.increment('villager_move_attempts')
            step = decision.step
            if step is None and decision.state != FLEE:
                step = find_villager_step(
                    world.grid, position, decision.target, blocked,
                )
            if step is None:
                if profiler:
                    profiler.increment('villager_path_failures')
                continue

            nx, ny = entity.x + step[0], entity.y + step[1]
            if (nx, ny) in blocked or not (0 <= ny < world.h and 0 <= nx < world.w):
                if profiler:
                    profiler.increment('villager_path_failures')
                    profiler.increment('villager_path_step_blocked')
                continue
            occupied.discard((entity.x, entity.y))
            entity.x, entity.y = nx, ny
            occupied.add((nx, ny))
            if profiler:
                profiler.increment('villager_moves')
            if (nx, ny) == decision.target:
                entity.current_task = task
        except Exception:
            logging.getLogger(__name__).exception(
                'ошибка обновления жителя %s', getattr(entity, 'name', '?'),
            )

    if profiler:
        profiler.increment('villager_sample_ticks')
        profiler.increment('villager_population_sum', len(villagers))
        profiler.increment('villager_moving_sum', moving)
        profiler.increment('villager_at_target_sum', at_target)
        profiler.increment('villager_caravans_sum', caravans)
        for entity in villagers:
            role = getattr(entity, 'profession', None) or 'unknown'
            profiler.increment(f'villager_role_{role}_sum')




def phase_tint(phase):
    """Return a map-lighting label for the current day phase."""
    if phase == 'night':
        return 'dark'
    if phase in ('dawn', 'evening'):
        return 'dim'
    return 'bright'
