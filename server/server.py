#!/usr/bin/env python3
"""Сетевой сервер игры.

Запуск: python3 server.py [--game-dir ПАПКА] [--host 0.0.0.0] [--port 7777]
                          [--seed N] [--tick 0.6] [--creative]

Сервер хранит единый мир и всю игровую логику; клиенты только отправляют
команды и рисуют присланное состояние. Протокол — JSON, одно сообщение на строку
(описание в PROTOCOL.md). Существующие модули игры не изменены: сервер
использует их функции через PlayerView — «личный» словарь состояния игрока,
который подмешивает общие данные мира.
"""
import argparse
import asyncio
import json
import logging
import math
import os
import random
import sys
import time
from collections import Counter, defaultdict, deque
from collections.abc import MutableMapping


def _find_game_dir():
    """Папка с игрой: --game-dir, переменная GAME_DIR или папка рядом с сервером."""
    path = os.environ.get('GAME_DIR')
    argv = sys.argv
    for i, arg in enumerate(argv):
        if arg == '--game-dir' and i + 1 < len(argv):
            path = argv[i + 1]
        elif arg.startswith('--game-dir='):
            path = arg.split('=', 1)[1]
    if not path:
        beside = os.path.dirname(__file__)
        nested_game = os.path.join(beside, 'game')
        path = nested_game if os.path.isfile(os.path.join(nested_game, 'config.py')) else beside
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(os.path.join(path, 'config.py')):
        sys.exit(f'В папке {path} не найдена игра (нет config.py).\n'
                 'Укажи её: python3 server.py --game-dir ~/путь/к/игре')
    return path


GAME_DIR = _find_game_dir()
sys.path.insert(0, GAME_DIR)

import config
from config import (BIOME_NAME, GLYPH, GRASS, OPAQUE, RNG, SIGHT,
                    STAIRS_DOWN, STAIRS_UP, WALKABLE)
from data import (CRAFTING_STATIONS, CROP_SEED_TO_ID, CROPS, ITEMS, QUESTS,
                  RECIPES, SKILLS)
from crafting import craft_recipe, place_station
import entities
from entities import Player
from leveling import gain_xp, xp_to_next
from logic import (MODE_EXPLORE, _advance_crops, _ambient_step, threats_near,
                   _livestock_ai_step, _normalize_crop_state, _share_wildlife_alarm,
                   _penned_animal_ai_step, aim_preview, ascend, descend,
                   farm_plot, fertilize_plot, handle_kill, new_game,
                   open_chest, player_attack, use_item, use_tool,
                   PATROL_CHANCE)
import husbandry
import dialogue_engine
from ai.controller import decide_npc_action, perceive_target
from ai.performance import (
    PathfindingBudget, VersionedSet, rotated_entities, should_update_npc,
)
from data import LIVESTOCK, MAX_LIVESTOCK, WILDLIFE_PROFILES
from husbandry import advance_livestock, livestock_status
from mechanics import angle_of, bfs_path, bfs_step, entity_at, has_los, hit, in_reach, \
    compute_visible, provoke, walkable
from skills import spend_skill_point
from trading import (buy_potion, quest_action, sell_item,
                     sell_meat, sync_quest_progress, upgrade_armor,
                     upgrade_weapon)
from village_sim import (PROFESSION_NAMES, advance_day_clock,
                         advance_village_production, update_villagers)

PROTOCOL_VERSION = 3
MAX_LINE = 64 * 1024
MAX_NAME = 20
MAX_HALF_W, MAX_HALF_H = 40, 40
RESPAWN_SECONDS = 5.0

# Тестовый инвентарь творческого режима: количество каждого предмета.
CREATIVE_ITEM_COUNT = 999

# Минимальная пауза между действиями одного игрока (сек).
COOLDOWN = {'move': 0.12, 'attack': 0.45, 'tool': 0.3, 'farm': 0.3,
            'fertilize': 0.3, 'use': 0.3, 'interact': 0.3,
            'craft': 0.3, 'cook': 0.3, 'build': 0.3, 'dialogue': 0.0}
DEFAULT_COOLDOWN = 0.2

# Состояние, которое у каждого игрока своё. Всё остальное — общее для мира.
PER_PLAYER_KEYS = ('player', 'current', 'overworld_return', 'mode',
                   'combat_turn', 'calm_turns', 'log')

log = logging.getLogger('server')


class ServerProfiler:
    """Collect lightweight timing samples and counters for periodic reports."""

    def __init__(self, interval=60.0):
        if interval <= 0:
            raise ValueError('интервал профилирования должен быть больше нуля')
        self.interval = float(interval)
        self.samples = defaultdict(lambda: deque(maxlen=2048))
        self.counters = Counter()
        self.last_report = time.monotonic()

    def observe(self, name, elapsed_seconds):
        self.samples[name].append(elapsed_seconds * 1000.0)

    def increment(self, name, amount=1):
        self.counters[name] += amount

    def report_if_due(self, now=None):
        now = time.monotonic() if now is None else now
        window = now - self.last_report
        if window < self.interval:
            return False

        fields = []
        for name, samples in sorted(self.samples.items()):
            if not samples:
                continue
            ordered = sorted(samples)
            p95 = ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]
            fields.append(
                f'{name}[n={len(ordered)},avg={sum(ordered) / len(ordered):.2f},'
                f'p95={p95:.2f},max={ordered[-1]:.2f}]ms'
            )

        villager_ticks = self.counters.get('villager_sample_ticks', 0)
        if villager_ticks:
            average = lambda name: self.counters.get(name, 0) / villager_ticks
            roles = ','.join(
                f'{name[len("villager_role_"):-len("_sum")]}:{value / villager_ticks:.1f}'
                for name, value in sorted(self.counters.items())
                if name.startswith('villager_role_') and name.endswith('_sum')
            )
            fields.append(
                f'villagers[avg={average("villager_population_sum"):.1f},'
                f'moving={average("villager_moving_sum"):.1f},'
                f'at_target={average("villager_at_target_sum"):.1f},'
                f'caravans={average("villager_caravans_sum"):.1f},'
                f'roles={roles or "none"}]'
            )
            fields.append(
                'villager_ai['
                f'attempts={self.counters.get("villager_move_attempts", 0)},'
                f'dest_blocked={self.counters.get("villager_destination_blocked", 0)},'
                f'path_searches={self.counters.get("villager_path_searches", 0)},'
                f'path_nodes={self.counters.get("villager_path_nodes", 0)},'
                f'path_failed={self.counters.get("villager_path_failures", 0)},'
                f'path_same_pos={self.counters.get("villager_path_same_position", 0)},'
                f'path_limit_truncated={self.counters.get("villager_path_limit_truncated", 0)},'
                f'path_exhausted={self.counters.get("villager_path_exhausted_failures", 0)},'
                f'path_step_blocked={self.counters.get("villager_path_step_blocked", 0)},'
                f'moves={self.counters.get("villager_moves", 0)}]'
            )

        other_counters = {
            name: value for name, value in self.counters.items()
            if not name.startswith('villager_')
        }
        if other_counters:
            counts = ' '.join(
                f'{name}={value}' for name, value in sorted(other_counters.items())
            )
            fields.append(f'counts[{counts}]')

        log.info('PROFILE window=%.1fs %s', window, ' | '.join(fields) or 'no samples')
        self.samples.clear()
        self.counters.clear()
        self.last_report = now
        return True


class PlayerView(MutableMapping):
    """state-словарь для игровой логики: личные ключи свои, остальные общие.

    Функции игры принимают `state` и читают/пишут state['player'],
    state['current'], state['log'], state['clock'] и т. д. Через этот класс
    они работают с конкретным игроком, но с общим миром.
    """

    def __init__(self, shared, **own):
        self._shared = shared
        self._own = own

    def __getitem__(self, key):
        return self._own[key] if key in self._own else self._shared[key]

    def __setitem__(self, key, value):
        if key in PER_PLAYER_KEYS:
            self._own[key] = value
        else:
            self._shared[key] = value

    def __delitem__(self, key):
        if key in self._own:
            del self._own[key]
        else:
            del self._shared[key]

    def __iter__(self):
        yield from self._shared
        yield from (key for key in self._own if key not in self._shared)

    def __len__(self):
        return len(self._shared) + sum(key not in self._shared for key in self._own)


class Session:
    def __init__(self, sid, name, writer, view, half_w, half_h):
        self.id = sid
        self.name = name
        self.writer = writer
        self.view = view
        self.half_w, self.half_h = half_w, half_h
        self.seen = {}           # ключ уровня -> клетки, которые игрок видел
        self.vis_cache = None    # (уровень, x, y, множество видимых клеток)
        self.last_action = {}
        self.dead_at = None
        self.dirty = True
        self.closed = False
        self.dialogue_id = None
        self.dialogue_node = None
        self.dialogue_npc = None
        self.profiler = None
        self.message_window = time.monotonic()
        self.message_count = 0

    @property
    def player(self):
        return self.view['player']

    @property
    def level(self):
        return self.view['current']

    def say(self, text):
        self.view['log'].append(text)

    def _close_writer(self):
        """Mark the session closed and release its transport immediately."""
        self.closed = True
        try:
            self.writer.close()
        except (OSError, RuntimeError):
            log.debug('%s: writer.close() failed during shutdown', self.name,
                      exc_info=True)

    def send(self, obj):
        if self.closed:
            return
        try:
            profiler = self.profiler
            started = time.perf_counter() if profiler else None
            payload = (json.dumps(obj, ensure_ascii=False) + '\n').encode()
            if profiler:
                profiler.observe('serialize_encode', time.perf_counter() - started)
                profiler.increment('messages')
                profiler.increment('bytes_queued', len(payload))
                started = time.perf_counter()
            self.writer.write(payload)
            if profiler:
                profiler.observe('writer_write', time.perf_counter() - started)
            if self.writer.transport.get_write_buffer_size() > 4 * 1024 * 1024:
                log.warning('%s: клиент не успевает читать, отключаю', self.name)
                self._close_writer()
        except (ConnectionError, RuntimeError):
            self._close_writer()


class GameServer:
    def __init__(self, tick=0.6, profile=False, profile_interval=60.0,
                 creative=False):
        self.tick_seconds = tick
        self.profiler = (ServerProfiler(profile_interval) if profile else None)
        self.creative = bool(creative)
        self.shared = new_game()
        # В общем состоянии «игрок» нужен только как заглушка для старых функций
        # (village_sim и др.). Убираем его за пределы карты.
        ghost = self.shared['player']
        ghost.x = ghost.y = -999
        self.ghost = ghost
        self.shared['log'] = []
        self.world = self.shared['world']
        self.sessions = {}       # имя -> Session
        self.offline = {}        # имя -> (Player, уровень, overworld_return)
        self.next_id = 1

    # ---------- Утилиты ----------
    def level_key(self, lvl):
        return 'world' if lvl is self.world else lvl.depth

    def entity_target_id(self, lvl, entity):
        """Stable identity for a level entity, independent of its current cell."""
        home = getattr(entity, 'home', None) or (entity.x, entity.y)
        return (f"{self.level_key(lvl)}:{entity.kind}:{entity.char}:"
                f"{entity.name}:{home[0]}:{home[1]}")

    def players_on(self, lvl):
        return [s for s in self.sessions.values() if s.level is lvl]

    def occupied(self, lvl, exclude=None):
        cells = VersionedSet((e.x, e.y) for e in lvl.entities if e.hp > 0)
        cells.update((s.player.x, s.player.y) for s in self.players_on(lvl)
                     if s.player.hp > 0 and s is not exclude)
        return cells

    def free_cell_near(self, lvl, x, y, exclude=None):
        """Ближайшая свободная проходимая клетка (саму (x, y), если она свободна)."""
        taken = self.occupied(lvl, exclude)
        for r in range(0, 8):
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    nx, ny = x + dx, y + dy
                    if max(abs(dx), abs(dy)) == r and walkable(lvl.grid, nx, ny) \
                            and (nx, ny) not in taken:
                        return nx, ny
        return x, y

    def visible(self, s):
        p, lvl = s.player, s.level
        c = s.vis_cache
        if c and c[0] is lvl and c[1] == p.x and c[2] == p.y:
            return c[3]
        vis = compute_visible(lvl.grid, p.x, p.y, lvl.view_radius)
        s.vis_cache = (lvl, p.x, p.y, vis)
        return vis

    # ---------- Подключение ----------
    @staticmethod
    def _grant_creative_inventory(player):
        """Ensure the player has every catalog item for crafting tests."""
        inventory = player.inventory
        for item_id in ITEMS:
            if inventory.count(item_id) < CREATIVE_ITEM_COUNT:
                inventory.set(item_id, CREATIVE_ITEM_COUNT)

    def join(self, name, writer, half_w, half_h):
        sid = self.next_id
        self.next_id += 1
        if name in self.offline:
            saved = self.offline.pop(name)
            player, lvl, ret = saved[:3]
            seen = saved[3] if len(saved) > 3 else {}
        else:
            player, lvl, ret = Player(*self.world.player_start), self.world, None
            seen = {}
        if self.creative:
            self._grant_creative_inventory(player)
        view = PlayerView(self.shared, player=player, current=lvl,
                          overworld_return=ret, mode=MODE_EXPLORE,
                          combat_turn=0, calm_turns=0, log=[])
        player.account = name
        s = Session(sid, name, writer, view, half_w, half_h)
        s.seen = seen
        s.profiler = self.profiler
        player.x, player.y = self.free_cell_near(lvl, player.x, player.y)
        self.sessions[name] = s
        return s

    def leave(self, s):
        if self.sessions.get(s.name) is s:
            del self.sessions[s.name]
            # The network simulation does not maintain the single-player
            # MODE_COMBAT state. Determine combat logout from the authoritative
            # world state: a living hostile NPC is close enough and has line of
            # sight to threaten this player.
            if s.player.hp > 0 and threats_near(s.view):
                s.player.hp = 0
            # Preserve dead characters as dead while offline. Reconnecting
            # must not silently bypass the regular respawn flow.
            self.offline[s.name] = (s.player, s.level, s.view['overworld_return'], s.seen)
            self.broadcast({'t': 'info', 'text': f'{s.name} вышел из игры.'})

    def respawn(self, s):
        p = s.player
        p.hp = p.maxhp
        s.view['current'] = self.world
        p.x, p.y = self.free_cell_near(self.world, *self.world.player_start, exclude=s)
        s.dead_at = None
        s.say('Ты приходишь в себя в начале мира.')
        s.dirty = True

    # ---------- Рассылка ----------
    def broadcast(self, obj):
        for s in self.sessions.values():
            s.send(obj)

    def build_state(self, s):
        p, lvl = s.player, s.level
        vis = self.visible(s)
        key = self.level_key(lvl)
        seen = s.seen.setdefault(key, set())
        seen |= vis
        x0, x1 = max(0, p.x - s.half_w), min(lvl.w - 1, p.x + s.half_w)
        y0, y1 = max(0, p.y - s.half_h), min(lvl.h - 1, p.y + s.half_h)
        rows = []
        for y in range(y0, y1 + 1):
            row = []
            for x in range(x0, x1 + 1):
                if (x, y) in vis:
                    row.append(chr(97 + lvl.grid[y][x]))
                elif (x, y) in seen:
                    row.append(chr(65 + lvl.grid[y][x]))
                else:
                    row.append(' ')
            rows.append(''.join(row))

        def in_window(e):
            return x0 <= e.x <= x1 and y0 <= e.y <= y1 and (e.x, e.y) in vis

        ents = [{
            'id': self.entity_target_id(lvl, e),
            'x': e.x, 'y': e.y, 'ch': e.char, 'name': e.name,
            'hp': e.hp, 'maxhp': e.maxhp, 'kind': e.kind,
            'att': ('owned' if e.kind == 'livestock' and getattr(e, 'owner_account', None) == s.name
                    else 'neutral' if e.kind == 'livestock' else e.attitude),
            'mine': bool(e.kind == 'livestock' and getattr(e, 'owner_account', None) == s.name),
            'job': getattr(e, 'profession', None),
            'profession_name': getattr(e, 'profession_name', None),
            'current_task': getattr(e, 'current_task', None),
            'elder': bool(getattr(e, 'elder', False)),
            'angry': bool(getattr(e, 'angry', False)),
            'owner': getattr(e, 'owner', None),
            'owner_name': getattr(e, 'owner_name', None),
            'owner_account': getattr(e, 'owner_account', None),
            'livestock_type': getattr(e, 'livestock_type', None),
            'fed': bool(getattr(e, 'fed', False)),
            'product_ready': bool(getattr(e, 'product_ready', False)),
            'product_progress': int(getattr(e, 'product_progress', 0)),
            'village': getattr(e, 'village', -1),
            'settlement_id': getattr(e, 'settlement_id', None),
            'caravan_active': bool(getattr(e, 'caravan_active', False)),
            'caravan_status': getattr(e, 'caravan_status', None),
            'caravan_destination': getattr(e, 'caravan_destination', None),
            'cargo': dict(getattr(e, 'cargo', {}) or {}),
            'work_pos': list(getattr(e, 'work_pos', (e.x, e.y))),
            'schedule_target': list(getattr(e, 'schedule_target', (e.x, e.y))),
            'status': (livestock_status(e) if e.kind == 'livestock' else None),
        } for e in lvl.entities if e.hp > 0 and in_window(e)]
        crops = []
        # Передаём и запомненные грядки: оригинальный рендер сохраняет их
        # внешний вид в тумане войны после ухода игрока.
        for (cx, cy), value in lvl.crops.items():
            if (cx, cy) in seen and x0 <= cx <= x1 and y0 <= cy <= y1:
                c = _normalize_crop_state(value)
                limit = c.get('grow_ticks_override', CROPS[c['crop_id']]['grow_ticks'])
                crops.append({'x': cx, 'y': cy, 'crop': c['crop_id'],
                              'growth': c['growth'], 'limit': limit,
                              'ready': c['growth'] >= limit})
        structures = []
        for structure in getattr(lvl, 'structures', ()) or ():
            if isinstance(structure, dict):
                station_id, sx, sy = structure.get('type'), structure.get('x'), structure.get('y')
            else:
                station_id = getattr(structure, 'type', None)
                sx, sy = getattr(structure, 'x', None), getattr(structure, 'y', None)
            station = CRAFTING_STATIONS.get(station_id)
            if (not isinstance(station, dict) or type(sx) is not int
                    or type(sy) is not int or (sx, sy) not in seen
                    or not (x0 <= sx <= x1 and y0 <= sy <= y1)):
                continue
            structures.append({
                'type': station_id, 'x': sx, 'y': sy,
                'name': station['name'],
                'glyph': station.get('glyph', '?'),
            })
        others = [{'id': o.id, 'name': o.name, 'x': o.player.x, 'y': o.player.y,
                   'hp': o.player.hp, 'maxhp': o.player.maxhp,
                   'level': o.player.level}
                  for o in self.players_on(lvl)
                  if o is not s and (o.player.x, o.player.y) in vis]
        biome = lvl.biomes[p.y][p.x] if lvl.biomes else None
        settlement = next((
            village for village in getattr(lvl, "settlements", ())
            if (village.bounds[0] <= p.x <= village.bounds[2]
                and village.bounds[1] <= p.y <= village.bounds[3])
        ), None)
        if lvl.is_dungeon:
            place_name = f"{lvl.name} · глубина {lvl.depth}"
        elif settlement is not None:
            place_name = settlement.name
        elif isinstance(biome, int) and 0 <= biome < len(BIOME_NAME):
            place_name = BIOME_NAME[biome]
        else:
            place_name = lvl.name

        quest = None
        if p.quest in QUESTS:
            sync_quest_progress(p)
            q = QUESTS[p.quest]
            quest = {'id': p.quest, 'text': q['text'], 'target': q['target'],
                     'progress': min(p.quest_progress, q['target'])}
        # Story progress has its own wire field below. Never encode a story
        # quest ID in the ordinary QUESTS-backed "quest" field.
        return {
            't': 'state',
            'tick': self.shared.get('clock', 0),
            'mode': s.view['mode'],
            'combat_turn': s.view['combat_turn'],
            'day': {'number': self.shared['day_number'],
                    'tick': self.shared['day_tick'],
                    'phase': self.shared['day_phase']},
            'level': {'name': lvl.name, 'place_name': place_name,
                      'depth': lvl.depth, 'dungeon': lvl.is_dungeon,
                      'w': lvl.w, 'h': lvl.h,
                      'view_radius': lvl.view_radius,
                      'biome': (lvl.biomes[p.y][p.x] if lvl.biomes else 0),
                      'villages': [list(v) for v in lvl.villages],
                      'structures': structures},
            'view': {'x0': x0, 'y0': y0, 'rows': rows},
            'entities': ents,
            'crops': crops,
            'players': others,
            'dead': p.hp <= 0,
            'me': {
                'id': s.id, 'name': s.name, 'x': p.x, 'y': p.y,
                'hp': p.hp, 'maxhp': p.maxhp,
                'level': p.level, 'xp': p.xp, 'xp_next': xp_to_next(p.level),
                'skill_points': p.skill_points, 'skills': dict(p.skills),
                'gold': p.gold, 'kills': p.kills,
                'weapon_bonus': p.weapon, 'armor_bonus': p.armor,
                'weapon': p.equipped_weapon, 'tool': p.equipped_tool,
                'crop': p.selected_crop, 'water': p.watering_can_uses,
                'quest': quest,
                'quests_done': sorted(p.quests_done),
                'story_quest': (
                    {'id': p.story_quest['id'], 'stage': p.story_quest['stage'],
                     'text': ('Поговорить с торговцем' if p.story_quest['stage'] == 'find_trader'
                              else 'Вернуться к Старейшине')}
                    if p.story_quest else None
                ),
                'story_quests_done': sorted(p.story_quests_done),
                'inventory': [[i, n] for i, n in p.inventory.stacks()],
            },
        }

    def flush(self, s, ack=None, result_text=None):
        """Отправляет журнал/состояние и request-correlated результат действия."""
        lines = s.view['log']
        if lines:
            s.send({'t': 'log', 'lines': lines[:]})
            lines.clear()
        if ack is not None and result_text:
            s.send({'t': 'result', 'req_id': ack, 'text': str(result_text)})
        if s.dirty:
            if s.profiler:
                started = time.perf_counter()
                try:
                    packet = self.build_state(s)
                finally:
                    s.profiler.observe('snapshot_build', time.perf_counter() - started)
                s.profiler.increment('snapshots')
            else:
                packet = self.build_state(s)
            if ack is not None:
                packet['ack'] = ack
            s.send(packet)
            s.dirty = False
        elif ack is not None:
            s.send({'t': 'ack', 'req_id': ack})

    # ---------- Действия игроков ----------
    def handle(self, s, msg):
        kind = msg.get('t')
        handler = getattr(self, f'act_{kind}', None) if isinstance(kind, str) else None
        req_id = msg.get('req_id')
        now = time.monotonic()
        if now - s.message_window >= 1.0:
            s.message_window = now
            s.message_count = 0
        s.message_count += 1
        if s.message_count > 40:
            if req_id is not None:
                s.send({'t': 'error', 'code': 'rate_limit', 'req_id': req_id,
                        'text': 'Слишком много команд. Подожди секунду.'})
                s.send({'t': 'ack', 'req_id': req_id})
            return
        if handler is None:
            s.send({'t': 'error', 'code': 'unknown_command', 'req_id': req_id,
                    'text': f'Неизвестная команда: {kind!r}'})
            if req_id is not None:
                s.send({'t': 'ack', 'req_id': req_id})
            return
        if s.player.hp <= 0 and kind not in ('chat', 'respawn', 'ping', 'resize'):
            if req_id is not None:
                s.send({'t': 'error', 'code': 'player_dead', 'req_id': req_id,
                        'text': 'Нельзя выполнить действие, пока персонаж погиб.'})
                s.send({'t': 'ack', 'req_id': req_id})
            return
        wait = COOLDOWN.get(kind, DEFAULT_COOLDOWN)
        elapsed = now - s.last_action.get(kind, 0)
        if kind not in ('chat', 'ping', 'resize') and elapsed < wait:
            if req_id is not None:
                retry_after = round(wait - elapsed, 2)
                s.send({
                    't': 'error', 'code': 'cooldown', 'req_id': req_id,
                    'retry_after': retry_after,
                    'text': f'Подожди ещё {retry_after:.2f} с. перед следующим действием.',
                })
                s.send({'t': 'ack', 'req_id': req_id})
            return
        s.last_action[kind] = now
        log_start = len(s.view['log'])
        handler(s, msg)
        action_lines = s.view['log'][log_start:]
        result_text = action_lines[-1] if action_lines else None
        if kind not in ('ping', 'chat'):
            s.dirty = True
            self.flush(s, ack=req_id, result_text=result_text)
        elif req_id is not None:
            s.send({'t': 'ack', 'req_id': req_id})

    @staticmethod
    def _dir(msg):
        dx, dy = msg.get('dx'), msg.get('dy')
        if (isinstance(dx, int) and isinstance(dy, int)
                and not isinstance(dx, bool) and not isinstance(dy, bool)
                and max(abs(dx), abs(dy)) == 1):
            return dx, dy
        return None

    def act_ping(self, s, msg):
        s.send({'t': 'pong'})

    def act_resize(self, s, msg):
        """Update the per-session map window after a terminal resize."""
        half_w = msg.get('half_w')
        half_h = msg.get('half_h')
        if type(half_w) is int:
            s.half_w = max(5, min(MAX_HALF_W, half_w))
        if type(half_h) is int:
            s.half_h = max(5, min(MAX_HALF_H, half_h))

    def act_chat(self, s, msg):
        text = ''.join(ch for ch in str(msg.get('text', ''))
                       if ch.isprintable()).strip()[:200]
        if text:
            self.broadcast({'t': 'chat', 'from': s.name, 'text': text})

    def act_respawn(self, s, msg):
        if s.player.hp <= 0:
            self.respawn(s)

    def act_move(self, s, msg):
        d = self._dir(msg)
        if not d:
            return
        p, lvl = s.player, s.level
        nx, ny = p.x + d[0], p.y + d[1]
        target = entity_at(lvl.entities, nx, ny)
        if target:
            if target.kind == 'chest':
                s.say('Клетка занята сундуком. Используй interact, чтобы открыть.')
            else:
                s.say(f'Путь занят: {target.name}.')
            return
        if any(o is not s and o.player.hp > 0 and (o.player.x, o.player.y) == (nx, ny)
               for o in self.players_on(lvl)):
            return
        if not walkable(lvl.grid, nx, ny):
            return
        p.x, p.y = nx, ny
        tile = lvl.grid[ny][nx]
        if tile == STAIRS_DOWN:
            s.say('Ты у лестницы вниз. Используй interact, чтобы спуститься.')
        elif tile == STAIRS_UP:
            s.say('Ты у лестницы вверх. Используй interact, чтобы подняться.')

    def act_attack(self, s, msg):
        if 'angle' in msg:
            raw_angle = msg['angle']
            if (isinstance(raw_angle, bool)
                    or not isinstance(raw_angle, (int, float))):
                return
            try:
                angle = float(raw_angle)
                if not math.isfinite(angle):
                    return
                angle %= 360
            except (TypeError, ValueError, OverflowError):
                return
        else:
            d = self._dir(msg)
            if not d:
                return
            angle = angle_of(*d)
        target = aim_preview(s.view, angle)[1]
        if target is None:
            s.say('В той стороне никого.')
            return
        locked_target_id = msg.get('target_id')
        if (locked_target_id is not None
                and self.entity_target_id(s.level, target) != str(locked_target_id)):
            s.say('Захваченная цель больше не находится на линии атаки.')
            return
        if target.kind == 'livestock' or getattr(target, 'owner', None) == 'player':
            s.say('Это домашнее животное — его нельзя бить.')
            return
        dmg = player_attack(s.view, target)
        if dmg is None:
            return
        s.say(f'Ты бьёшь: {target.name} -{dmg}')
        if target.kind != 'enemy':
            bystanders = [e for e in s.level.entities
                          if e.kind != 'livestock'
                          and getattr(e, 'owner', None) != 'player']
            if provoke(bystanders, target):
                s.say('Окрестные жители встревожены!')
        if target.hp <= 0:
            handle_kill(s.view, target)

    def act_wait(self, s, msg):
        pass

    def act_use(self, s, msg):
        item = msg.get('item')
        if item in ITEMS:
            use_item(s.view, item)

    def act_equip(self, s, msg):
        item, p = msg.get('item'), s.player
        if item not in ITEMS or not p.inventory.has(item):
            s.say('Такого предмета нет.')
            return
        info = ITEMS[item]
        if info['kind'] == 'weapon':
            p.equipped_weapon = item
            s.say(f'Экипировано оружие: {info["name"]}.')
        elif info['kind'] == 'tool':
            p.equipped_tool = item
            s.say(f'Экипирован инструмент: {info["name"]}.')
        elif item in CROP_SEED_TO_ID:
            p.selected_crop = CROP_SEED_TO_ID[item]
            s.say(f'Выбрана культура: {CROPS[p.selected_crop]["name"]}.')
        elif info.get('heal'):
            use_item(s.view, item)
        else:
            s.say(f'{info["name"]}: с этим ничего не сделать.')

    def invalidate_visibility(self, lvl):
        for session in self.sessions.values():
            if session.level is lvl:
                session.vis_cache = None

    def act_tool(self, s, msg):
        d = self._dir(msg)
        if d:
            lvl = s.level
            x, y = s.player.x + d[0], s.player.y + d[1]
            before = lvl.grid[y][x] if 0 <= y < lvl.h and 0 <= x < lvl.w else None
            use_tool(s.view, *d)
            after = lvl.grid[y][x] if before is not None else None
            if before != after:
                self.invalidate_visibility(lvl)

    def act_farm(self, s, msg):
        d = self._dir(msg)
        if d:
            farm_plot(s.view, *d)

    def act_fertilize(self, s, msg):
        d = self._dir(msg)
        if d:
            fertilize_plot(s.view, *d)

    def act_craft(self, s, msg):
        """Единая команда изготовления предметов по любому рецепту."""
        s.say(craft_recipe(s.view, msg.get('recipe')))

    def act_cook(self, s, msg):
        """Старая команда остаётся совместимой и делегирует общий крафт."""
        self.act_craft(s, msg)

    def act_build(self, s, msg):
        """Размещает станцию на соседней клетке с серверной проверкой."""
        direction = self._dir(msg)
        if direction is None:
            s.say('Для установки станции укажи соседнее направление.')
            return
        occupied_players = {
            (other.player.x, other.player.y)
            for other in self.players_on(s.level)
            if other is not s and other.player.hp > 0
        }
        s.say(place_station(
            s.view, msg.get('station'), *direction,
            occupied=occupied_players,
        ))

    def act_skill(self, s, msg):
        skill = msg.get('id')
        if skill in SKILLS:
            success, message = spend_skill_point(s.view, skill)
            if not success:
                s.say(message)

    def act_interact(self, s, msg):
        """Лестницы, сундуки; у жителей — их описание. Торговля — отдельные команды."""
        p, lvl = s.player, s.level
        tile = lvl.grid[p.y][p.x]
        if tile == STAIRS_DOWN:
            if lvl.is_dungeon and lvl.depth >= config.DUNGEON_DEPTH:
                s.say('Ниже лестницы нет.')
            else:
                descend(s.view)
                p.x, p.y = self.free_cell_near(s.level, p.x, p.y, exclude=s)
            return
        if tile == STAIRS_UP:
            ascend(s.view)
            p.x, p.y = self.free_cell_near(s.level, p.x, p.y, exclude=s)
            return
        near = self.adjacent_entities(s)
        if not near:
            s.say('Рядом нет объектов или существ для взаимодействия.')
            return
        index = msg.get('index', 0)
        if isinstance(index, bool) or not isinstance(index, int):
            index = 0
        if not 0 <= index < len(near):
            index = 0
        target = near[index]
        job = getattr(target, 'profession', None)
        if target.kind == 'chest':
            open_chest(s.view, target)
        elif (job == 'elder' or getattr(target, 'elder', False)) \
                and target.attitude != 'hostile':
            self.start_npc_dialogue(s, target, 'elder')
        elif target.kind == 'peaceful' and not target.angry and job == 'trader':
            if self.trader_open(target) and self.shared['day_phase'] == 'day':
                quest = s.player.story_quest
                if quest and quest.get('id') == 'lost_caravan' and quest.get('stage') == 'find_trader':
                    quest['stage'] = 'report'
                    s.say('Торговец рассказал: караван задержался у разбитого моста к северу от деревни. Вернись к Старейшине.')
                s.send({'t': 'dialog', 'kind': 'trader', 'name': target.name})
            else:
                task = getattr(target, 'current_task', None) or 'отдыхает'
                s.say(f'{target.name} сейчас не принимает посетителей: {task}.')
                self.send_entity_info(s, target)
        elif (target.kind == 'peaceful' and not target.angry
              and job in ('guard', 'crop_farmer', 'herder', 'resident')):
            self.start_npc_dialogue(s, target, job)
        else:
            self.send_entity_info(s, target)

    def start_npc_dialogue(self, s, npc, dialogue_id):
        """Open a server-controlled dialogue with a nearby living NPC."""
        node = dialogue_engine.start(dialogue_id, self.dialogue_context(s))
        s.dialogue_id = dialogue_id
        s.dialogue_node = node['node']
        s.dialogue_npc = npc
        s.send({
            't': 'dialog', 'kind': 'npc', 'dialogue_id': dialogue_id,
            'name': npc.name, 'node': node['node'],
            'text': node['text'], 'choices': node['choices'],
        })

    @staticmethod
    def dialogue_context(s):
        quest = s.player.story_quest
        return {
            'caravan_available': quest is None and 'lost_caravan' not in s.player.story_quests_done,
            'caravan_active': bool(quest and quest['stage'] == 'find_trader'),
            'caravan_ready': bool(quest and quest['stage'] == 'report'),
        }

    def apply_dialogue_effect(self, s, effect):
        """Apply trusted effects attached to a validated dialogue choice."""
        if effect == 'accept_caravan':
            if s.player.story_quest is not None or 'lost_caravan' in s.player.story_quests_done:
                return False
            s.player.story_quest = {'id': 'lost_caravan', 'stage': 'find_trader'}
            s.say('Сюжетное задание принято: расспроси торговца о пропавшем караване.')
            return True
        if effect == 'complete_caravan':
            quest = s.player.story_quest
            if not quest or quest.get('id') != 'lost_caravan' or quest.get('stage') != 'report':
                return False
            s.player.gold += 50
            levels = gain_xp(s.view, 30)
            s.player.story_quests_done.add('lost_caravan')
            s.player.story_quest = None
            s.say('Сюжетное задание выполнено: +50 золота, +30 опыта.')
            if levels:
                s.say(f'Новый уровень: {s.player.level}!')
            return True
        return True

    def act_dialogue(self, s, msg):
        """Advance or close the active dialogue; choices are validated server-side."""
        npc = s.dialogue_npc
        if (s.dialogue_id is None or npc is None or npc.hp <= 0
                or npc not in s.level.entities
                or max(abs(npc.x - s.player.x), abs(npc.y - s.player.y)) > 1):
            s.dialogue_id = s.dialogue_node = s.dialogue_npc = None
            s.send({'t': 'dialog_end', 'reason': 'conversation_unavailable'})
            return

        choice_id = msg.get('choice')
        if choice_id == '__close__':
            s.dialogue_id = s.dialogue_node = s.dialogue_npc = None
            s.send({'t': 'dialog_end', 'reason': 'closed'})
            return
        if not isinstance(choice_id, str):
            s.send({'t': 'error', 'code': 'invalid_dialogue_choice',
                    'text': 'Некорректный вариант ответа.'})
            return
        context = self.dialogue_context(s)
        try:
            choice = dialogue_engine.get_choice(
                s.dialogue_id, s.dialogue_node, choice_id, context)
            next_node = dialogue_engine.choose(
                s.dialogue_id, s.dialogue_node, choice_id, context)
        except ValueError:
            # A bad choice is a rejected input, not a reason to end the dialogue.
            s.send({'t': 'error', 'code': 'invalid_dialogue_choice',
                    'text': 'Этот вариант ответа недоступен.'})
            return
        except OSError:
            log.exception('failed to load dialogue %s', s.dialogue_id)
            s.dialogue_id = s.dialogue_node = s.dialogue_npc = None
            s.send({'t': 'error', 'code': 'invalid_dialogue_choice',
                    'text': 'Не удалось загрузить диалог.'})
            return
        if not self.apply_dialogue_effect(s, choice.get('effect')):
            s.send({'t': 'error', 'code': 'dialogue_effect_rejected',
                    'text': 'Это действие сейчас недоступно.'})
            return
        if next_node is None:
            s.dialogue_id = s.dialogue_node = s.dialogue_npc = None
            s.send({'t': 'dialog_end', 'reason': 'finished'})
            return
        try:
            node = dialogue_engine.get_node(
                s.dialogue_id, next_node, self.dialogue_context(s))
        except OSError:
            log.exception('failed to load dialogue %s', s.dialogue_id)
            node = None
        except ValueError:
            node = None
        if node is None:
            s.dialogue_id = s.dialogue_node = s.dialogue_npc = None
            s.send({'t': 'error', 'code': 'invalid_dialogue_node',
                    'text': 'Не удалось продолжить разговор.'})
            return
        s.dialogue_node = node['node']
        s.send({
            't': 'dialog', 'kind': 'npc', 'dialogue_id': s.dialogue_id,
            'name': npc.name, 'node': node['node'],
            'text': node['text'], 'choices': node['choices'],
        })

    @staticmethod
    def send_entity_info(s, target):
        s.send({'t': 'entity', 'name': target.name, 'hp': target.hp,
                'maxhp': target.maxhp, 'att': target.attitude,
                'job': getattr(target, 'profession_name', None),
                'task': getattr(target, 'current_task', None),
                'cargo': dict(target.cargo) if target.cargo else None})

    # ---------- Ферма ----------
    def livestock_data(self, s):
        animals = husbandry.owned_livestock(s.view, account=s.name)
        return {'t': 'livestock', 'max': MAX_LIVESTOCK,
                'gold': s.player.gold, 'hay': s.player.inventory.count('hay'),
                'prices': {k: {'name': v['name'], 'price': v['price']}
                           for k, v in LIVESTOCK.items()},
                'animals': [{'kind': a.livestock_type,
                             'name': LIVESTOCK[a.livestock_type]['name'],
                             'x': a.x, 'y': a.y, 'ready': a.product_ready,
                             'fed': a.fed, 'product_progress': a.product_progress,
                             'status': livestock_status(a)} for a in animals]}

    def act_livestock(self, s, msg):
        """Ферма игрока: action = list | buy | feed | feed_all | collect | collect_all."""
        if s.level is not self.world:
            s.say('Животными можно управлять только на поверхности.')
            return
        action = msg.get('action', 'list')
        animals = husbandry.owned_livestock(s.view, account=s.name)
        index = msg.get('index')
        animal = (animals[index] if isinstance(index, int) and not isinstance(index, bool)
                  and 0 <= index < len(animals) else None)
        result = None
        if action == 'buy':
            kind = msg.get('kind')
            if kind in LIVESTOCK:
                other_players = [other.player for other in self.players_on(self.world)
                                 if other is not s and other.player.hp > 0]
                result = husbandry.buy_livestock(
                    s.view, kind, other_players=other_players, account=s.name)
        elif action == 'feed' and animal:
            result = husbandry.feed_livestock(s.view, animal)
        elif action == 'feed_all':
            result = husbandry.feed_all_livestock(s.view, account=s.name)
        elif action == 'collect' and animal:
            result = husbandry.collect_livestock(s.view, animal)
        elif action == 'collect_all':
            result = husbandry.collect_all_livestock(s.view, account=s.name)
        if result:
            s.say(result)
        s.send(self.livestock_data(s))

    # ---------- Деревня ----------
    def act_village(self, s, msg):
        """Обзор деревни — у Старейшины, в любое время суток."""
        elder = next((e for e in self.adjacent_entities(s)
                      if (getattr(e, 'profession', None) == 'elder' or getattr(e, 'elder', False))
                      and e.attitude != 'hostile'), None)
        if elder is None:
            s.say('Обзор деревни доступен рядом со Старейшиной.')
            return
        raw = getattr(elder, 'settlement_id', None)
        if raw is None or raw < 0:
            raw = getattr(elder, 'village', 0)
        village_id = int(raw)
        settlements = getattr(self.world, 'settlements', [])
        if not 0 <= village_id < len(settlements):
            s.say('Для этой деревни пока нет экономических данных.')
            return
        st = settlements[village_id]
        counts = {}
        for e in self.world.entities:
            if (e.kind == 'animal' and getattr(e, 'village', -1) == village_id
                    and getattr(e, 'owner', None) == 'local'):
                species = getattr(e, 'pen_species', None)
                if species in LIVESTOCK:
                    name = LIVESTOCK[species]['name']
                    counts[name] = counts.get(name, 0) + 1
        trader = next((e for e in self.world.entities
                       if getattr(e, 'settlement_id', None) == village_id
                       and getattr(e, 'profession', None) == 'trader'), None)
        trader_text = None
        if trader is not None:
            status = getattr(trader, 'caravan_status', None)
            if status:
                dest = getattr(trader, 'caravan_destination', None)
                dest_name = (settlements[dest].name if isinstance(dest, int)
                             and 0 <= dest < len(settlements) else 'неизвестное поселение')
                trader_text = ('Караван: ' + ('везёт груз' if status == 'outbound'
                                              else 'возвращается') + f' → {dest_name}')
            else:
                trader_text = 'Торговец: ' + str(getattr(trader, 'current_task', None) or 'на рынке')
        items = lambda d: {k: v for k, v in sorted(d.items())}
        trader_details = None
        if trader is not None:
            trader_details = {
                'name': trader.name, 'x': trader.x, 'y': trader.y,
                'profession_name': getattr(trader, 'profession_name', None),
                'current_task': getattr(trader, 'current_task', None),
                'caravan_status': getattr(trader, 'caravan_status', None),
                'caravan_destination': getattr(trader, 'caravan_destination', None),
                'cargo': dict(getattr(trader, 'cargo', {}) or {}),
            }
        s.send({
            't': 'village', 'name': st.name, 'population': st.population,
            'treasury': st.treasury, 'specialty': st.specialty,
            'houses': st.buildings.get('houses', 0), 'fields': len(st.farm_plots),
            'pens': [LIVESTOCK[k]['name'].lower() for k in getattr(st, 'pens', {})
                     if k in LIVESTOCK],
            'animals': counts,
            'professions': {PROFESSION_NAMES.get(r, r): n
                            for r, n in sorted(st.profession_counts.items())},
            'stock': items(st.stockpile), 'cargo': items(st.trader_cargo or {}),
            'trader': trader_text, 'trader_details': trader_details,
            'settlement_names': [settlement.name for settlement in settlements],
        })

    def adjacent_entities(self, s):
        p = s.player
        near = [e for e in s.level.entities if e.hp > 0
                and max(abs(e.x - p.x), abs(e.y - p.y)) <= 1]
        near.sort(key=lambda e: (max(abs(e.x - p.x), abs(e.y - p.y)),
                                 e.y, e.x, e.name))
        return near

    # ---------- Торговля ----------
    @staticmethod
    def trader_open(e):
        return (getattr(e, 'current_task', None) == 'торгует на рынке'
                and (e.x, e.y) == getattr(e, 'schedule_target', (e.x, e.y)))

    def trade_partner(self, s, need_elder=False, ignore_time=False):
        """Ближайший открытый для торговли житель (торговец или Старейшина)."""
        if not ignore_time and self.shared['day_phase'] != 'day':
            s.say('Торговля идёт только днём.')
            return None
        for e in self.adjacent_entities(s):
            job = getattr(e, 'profession', None)
            if e.kind != 'peaceful' or e.angry or job not in ('trader', 'elder'):
                continue
            if need_elder and job != 'elder':
                continue
            if job == 'trader' and not self.trader_open(e):
                continue
            return e
        s.say('Рядом нет торговца' + (' или Старейшины.' if not need_elder else '-Старейшины.'))
        return None

    def act_trade(self, s, msg):
        action = msg.get('action')
        simple = {'buy_potion': buy_potion, 'upgrade_weapon': upgrade_weapon,
                  'upgrade_armor': upgrade_armor, 'sell_meat': sell_meat}
        if action == 'quest':
            if self.trade_partner(s, need_elder=True, ignore_time=True):
                s.say(quest_action(s.view))
            return
        npc = self.trade_partner(s)
        if npc is None:
            return
        if action in simple:
            s.say(simple[action](s.view))
        elif action == 'sell':
            item, amount = msg.get('item'), msg.get('amount', 1)
            if amount == 'all' and item in ITEMS:
                amount = s.player.inventory.count(item)
            if isinstance(amount, int) and not isinstance(amount, bool):
                s.say(sell_item(s.view, item, amount))
        elif action == 'shop_buy':
            tier = min(getattr(npc, 'village', 0), 2)
            item = msg.get('item')
            info = ITEMS.get(item)
            if not info or 'price' not in info or info.get('shop_tier', 99) > tier:
                s.say('Этого здесь не продают.')
            elif s.player.gold < info['price']:
                s.say('Не хватает золота.')
            else:
                s.player.gold -= info['price']
                s.player.inventory.add(item)
                s.say(f'Куплено: {info["name"]}.')
        elif action == 'shop':
            tier = min(getattr(npc, 'village', 0), 2)
            s.send({'t': 'shop', 'items': [
                {'id': i, 'name': info['name'], 'price': info['price']}
                for i, info in ITEMS.items()
                if info.get('shop_tier', 99) <= tier and 'price' in info]})

    # ---------- Игровой тик ----------
    def _profile_call(self, name, callback, *args):
        if self.profiler is None:
            return callback(*args)
        started = time.perf_counter()
        try:
            return callback(*args)
        finally:
            self.profiler.observe(name, time.perf_counter() - started)

    def tick(self):
        if not self.sessions:
            return
        tick_started = time.perf_counter() if self.profiler else None
        sh = self.shared
        sh['clock'] = sh.get('clock', 0) + 1
        # Все активные игроки поверхности должны блокировать клетки для NPC.
        sh['player_cells'] = {
            (s.player.x, s.player.y)
            for s in self.sessions.values()
            if s.level is self.world and s.player.hp > 0
        }
        try:
            for name, callback, args in (
                ('day_clock', advance_day_clock, (sh,)),
                ('crops', _advance_crops, (sh,)),
                ('livestock', advance_livestock, (sh,)),
                ('villagers', update_villagers, (sh, self.profiler)),
                ('village_production', advance_village_production, (sh,)),
            ):
                try:
                    self._profile_call(name, callback, *args)
                except Exception:
                    log.exception('ошибка подсистемы игрового тика: %s', name)

            levels = {}
            for session in list(self.sessions.values()):
                levels.setdefault(id(session.level), (session.level, []))[1].append(session)
            for lvl, group in levels.values():
                try:
                    self._profile_call('step_level', self.step_level, lvl, group)
                    if self.profiler:
                        self.profiler.increment('level_steps')
                except Exception:
                    log.exception('ошибка AI уровня %s', getattr(lvl, 'name', '?'))

            now = time.monotonic()
            for session in list(self.sessions.values()):
                try:
                    if session.player.hp <= 0:
                        if session.dead_at is None:
                            session.dead_at = now
                            session.say(f'Ты погибаешь... Возрождение через {int(RESPAWN_SECONDS)} с.')
                        elif now - session.dead_at >= RESPAWN_SECONDS:
                            self.respawn(session)
                except Exception:
                    log.exception('ошибка обработки смерти игрока %s', session.name)
        finally:
            global_lines, sh['log'] = sh['log'][:], []
            private_livestock = sh.pop('_livestock_notifications', [])
            for owner, message in private_livestock:
                recipient = self.sessions.get(owner)
                if recipient is not None:
                    recipient.view['log'].append(message)
            for session in list(self.sessions.values()):
                try:
                    if global_lines:
                        session.view['log'].extend(global_lines)
                    session.dirty = True
                    self.flush(session)
                except Exception:
                    log.exception('ошибка отправки состояния игроку %s', session.name)
            if self.profiler:
                self.profiler.increment('ticks')
                self.profiler.increment('sessions_ticked', len(self.sessions))
                self.profiler.observe('tick_total', time.perf_counter() - tick_started)
                self.profiler.report_if_due()

    def step_level(self, lvl, group):
        """Один шаг существ уровня: срочные цели обрабатываются сразу, фоновые — по расписанию."""
        grid = lvl.grid
        alive = [s for s in group if s.player.hp > 0]
        occupied = self.occupied(lvl)
        tick = self.shared.get('clock', 0)
        players = tuple(session.player for session in alive)
        _share_wildlife_alarm(lvl.entities, players, grid, tick)
        path_budget = PathfindingBudget(
            bfs_step,
            max_requests=max(16, min(64, 8 + len(lvl.entities) // 8 + len(alive) * 4)),
            bfs_path=bfs_path,
        )
        actor = lambda session: session.player

        for m in rotated_entities(lvl.entities, tick):
            try:
                if m.hp <= 0 or m.kind == 'chest':
                    continue
                if getattr(m, 'profession', None) and not m.angry:
                    continue   # мирные жители живут по расписанию (update_villagers)
                if getattr(m, 'stunned', 0) > 0:
                    m.stunned -= 1
                    continue

                if m.kind != 'livestock':
                    nearest_distance = min(
                        (max(abs(m.x - s.player.x), abs(m.y - s.player.y))
                         for s in alive),
                        default=10 ** 9,
                    )
                    urgent_alarm = (
                        m.kind == 'animal'
                        and getattr(m, 'wildlife_profile', None) is not None
                        and getattr(m, 'ai_last_seen_tick', None) == tick
                    )
                    if not should_update_npc(
                        m, tick, nearest_distance, SIGHT, urgent=urgent_alarm,
                    ):
                        path_budget.decision_skips += 1
                        step = path_budget.cached_step(
                            m, grid, (m.x, m.y), occupied, walkable,
                        )
                        if step:
                            occupied.discard((m.x, m.y))
                            m.x += step[0]
                            m.y += step[1]
                            occupied.add((m.x, m.y))
                        continue
                path_budget.decisions += 1

                # Perception is shared with the single-player simulation.
                target, _best = perceive_target(
                    m, alive, grid, SIGHT, has_los, actor=actor,
                )
                visible_player = target.player if target else None
                hostile = m.kind == 'enemy' or (m.kind == 'peaceful' and m.angry)
                profile = WILDLIFE_PROFILES.get(getattr(m, 'wildlife_profile', None))

                if m.kind == 'livestock':
                    step = _livestock_ai_step(
                        m, lvl, occupied, players, tick, path_budget,
                    )
                elif (hostile or profile is not None
                      or (getattr(m, 'skittish', False) and visible_player is not None and _best <= 4)
                      or (m.kind == 'animal' and m.angry and visible_player is not None)):
                    decision = decide_npc_action(
                        m, visible_player, grid, occupied, tick,
                        hostile=hostile, wildlife_profile=profile,
                        forage_tiles=(GRASS,), walkable=walkable,
                        bfs_step=path_budget.for_npc(m, walkable),
                        has_los=has_los, in_reach=in_reach,
                        sight=SIGHT, memory_ticks=5,
                        flee_radius=SIGHT if m.kind == 'animal' and m.angry else 4,
                    )
                    if decision.should_attack:
                        dmg = hit(m, decision.target)
                        target.say(f'{m.name} {m.verb} тебя: -{dmg}')
                        continue
                    step = decision.step
                elif m.kind == 'animal' and getattr(m, 'pen_bounds', None):
                    step = _penned_animal_ai_step(m, lvl, occupied, tick, path_budget)
                else:
                    chance = PATROL_CHANCE if m.kind == 'enemy' else PATROL_CHANCE * 1.4
                    if RNG.random() > chance:
                        continue
                    step = _ambient_step(m, grid, occupied)

                if step:
                    occupied.discard((m.x, m.y))
                    m.x += step[0]
                    m.y += step[1]
                    occupied.add((m.x, m.y))

            except Exception:
                log.exception('ошибка обновления NPC %s на уровне %s',
                              getattr(m, 'name', '?'), getattr(lvl, 'name', '?'))
        path_budget.record(profiler=self.profiler)

    # ---------- Сеть ----------
    def welcome(self, s):
        tiles = [{'id': t, 'glyph': GLYPH[t], 'walkable': t in WALKABLE,
                  'opaque': t in OPAQUE}
                 for t in sorted(GLYPH)]
        s.send({
            't': 'welcome', 'version': PROTOCOL_VERSION, 'id': s.id,
            'name': s.name, 'tick_seconds': self.tick_seconds,
            'tiles': tiles,
            'tile_encoding': 'visible tile = chr(97+id), remembered = chr(65+id), unknown = space',
            'items': {i: {'name': v['name'], 'kind': v['kind']} for i, v in ITEMS.items()},
            'crops': {c: v['name'] for c, v in CROPS.items()},
            'recipes': {
                r: {
                    'name': v['name'],
                    'category': v.get('category', 'general'),
                    'ingredients': dict(v['ingredients']),
                    'result': v['result'],
                    'amount': v.get('amount', 1),
                    'station': v.get('station'),
                }
                for r, v in RECIPES.items()
            },
            'stations': {station_id: cfg['name']
                         for station_id, cfg in CRAFTING_STATIONS.items()},
            'station_details': {
                station_id: {
                    'name': cfg['name'],
                    'range': cfg.get('range', 1),
                    'glyph': cfg.get('glyph', '?'),
                    'cost': dict(cfg.get('cost') or {}),
                }
                for station_id, cfg in CRAFTING_STATIONS.items()
            },
            'skills': {k: v['name'] for k, v in SKILLS.items()},
        })
        self.flush(s)

    async def client(self, reader, writer):
        peer = writer.get_extra_info('peername')
        session = None
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=15)
            hello = json.loads(line)
            if not isinstance(hello, dict):
                raise ValueError('hello должен быть JSON-объектом')
            if hello.get('t') != 'hello':
                raise ValueError('ожидался hello')
            name = ''.join(ch for ch in str(hello.get('name', '')).strip()
                           if ch.isprintable())[:MAX_NAME]
            if not name:
                raise ValueError('пустое имя')
            if name in self.sessions:
                writer.write((json.dumps({'t': 'error', 'text': 'Это имя уже в игре.'},
                                         ensure_ascii=False) + '\n').encode())
                return
            try:
                half_w = max(5, min(MAX_HALF_W, int(hello.get('half_w', 30))))
                half_h = max(5, min(MAX_HALF_H, int(hello.get('half_h', 12))))
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError('некорректный размер окна') from exc
            session = self.join(name, writer, half_w, half_h)
            log.info('%s подключился (%s)', name, peer)
            self.welcome(session)
            self.broadcast({'t': 'info', 'text': f'{name} вошёл в игру.'})
            while not session.closed:
                # The client sends a lightweight ping every 30 seconds.
                # Drop half-open connections that stop sending keepalives.
                line = await asyncio.wait_for(reader.readline(), timeout=90)
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    session.send({'t': 'error', 'text': 'Некорректный JSON.'})
                    continue
                if isinstance(msg, dict):
                    try:
                        self.handle(session, msg)
                    except Exception:
                        log.exception('ошибка в команде %r от %s', msg.get('t'), name)
                        req_id = msg.get('req_id')
                        session.send({'t': 'error', 'req_id': req_id,
                                      'text': 'Ошибка сервера при выполнении команды.'})
                        if req_id is not None:
                            session.send({'t': 'ack', 'req_id': req_id})
        except (asyncio.TimeoutError, ValueError, TypeError, json.JSONDecodeError,
                ConnectionError, asyncio.LimitOverrunError) as exc:
            log.info('отключение %s: %s', peer, exc)
        finally:
            if session:
                session.closed = True
                self.leave(session)
            writer.close()

    async def ticker(self):
        while True:
            await asyncio.sleep(self.tick_seconds)
            try:
                self.tick()
            except Exception:
                log.exception('ошибка в игровом тике')

    async def run(self, host, port):
        server = await asyncio.start_server(self.client, host, port, limit=MAX_LINE)
        log.info('Сервер слушает %s:%s', host, port)
        async with server:
            await asyncio.gather(server.serve_forever(), self.ticker())


def main():
    ap = argparse.ArgumentParser(description='Сервер сетевой игры')
    ap.add_argument('--host', default='0.0.0.0')
    ap.add_argument('--port', type=int, default=7777)
    ap.add_argument('--seed', default=None, help='seed мира (по умолчанию случайный)')
    ap.add_argument('--tick', type=float, default=0.6, help='длина игрового тика, сек')
    ap.add_argument('--profile', action='store_true',
                    help='периодически выводить метрики производительности')
    ap.add_argument('--profile-interval', type=float, default=60.0,
                    help='интервал сводки профилирования в секундах')
    ap.add_argument('--creative', action='store_true',
                    help='выдать каждому игроку все предметы по 999 шт. для тестирования')
    ap.add_argument('--game-dir', default=GAME_DIR, help='папка с файлами игры')
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s')
    if args.profile_interval <= 0:
        ap.error('--profile-interval должен быть больше нуля')
    seed = args.seed if args.seed is not None else random.randint(1, 10 ** 9)
    try:
        seed = int(seed)
    except ValueError:
        pass
    RNG.seed(seed)
    log.info('Seed мира: %s', seed)
    game = GameServer(tick=args.tick, profile=args.profile,
                      profile_interval=args.profile_interval,
                      creative=args.creative)
    if args.creative:
        log.info('Творческий режим включён: каждому игроку выдан полный набор предметов.')
    if args.profile:
        log.info('Профилирование включено (интервал %.1f с).', args.profile_interval)
    try:
        asyncio.run(game.run(args.host, args.port))
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    sys.exit(main())
