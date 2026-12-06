#!/usr/bin/env python3
"""Graphical Pygame client for Everwild's v3 network protocol.

The client handles input and presentation; movement, combat, crafting, AI and
world state remain authoritative on the server.
"""
from __future__ import annotations

import argparse
from array import array
import json
import math
import queue
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pygame

from pixel_assets import entity_sprite_key, make_sprite
from pixel_ui import CROPS, ITEMS, PixelUI
from keymap import (
    HOTKEYS, direction_for_char, normalize_pygame_event,
    pygame_hud_controls,
)

# Reuse shared combat geometry for local targeting previews; the server remains authoritative.
from game_support.data import TYPES
from game_support.logic import aim_preview as game_aim_preview
from game_support.logic import auto_aim_angle as game_auto_aim_angle
from game_support.logic import is_ranged as game_is_ranged
from game_support.logic import reach_ring as game_reach_ring

PROTOCOL_VERSION = 3
TILE_SIZE = 28

# The server enforces a 120 ms movement cooldown; a slightly longer client
# repeat interval avoids sending commands that are guaranteed to be rejected.
MOVE_REPEAT_INTERVAL = 0.15
# Server attack cooldown is 0.45s; the small margin absorbs network jitter.
AUTO_ATTACK_INTERVAL = 0.50
WALK_ANIMATION_DURATION = 0.36
WALK_ANIMATION_FRAME_INTERVAL = 0.12
CAMERA_SMOOTHING = 12.0
CAMERA_SNAP_DISTANCE = TILE_SIZE * 3
MAP_BG = (35, 51, 40)
HUD_BG = (31, 43, 37)
TEXT = (246, 235, 207)
MUTED = (185, 178, 151)
ACCENT = (241, 190, 91)
TILE_NAMES = {
    0: "grass", 1: "tree", 2: "rock", 3: "cave", 4: "water",
    5: "house", 6: "door", 7: "road", 8: "floor",
    9: "stairs_down", 10: "stairs_up", 11: "dirt",
    12: "farmland", 13: "fence", 14: "fence_gate",
}


class Network:
    """Thread-safe JSON-lines socket with a single reader thread."""

    def __init__(self, host: str, port: int, name: str):
        self.sock = socket.create_connection((host, port), timeout=10)
        self.sock.settimeout(None)
        self.inbox: queue.Queue[dict] = queue.Queue()
        self.lock = threading.Lock()
        self.closed = False
        self.last_ping = time.monotonic()
        threading.Thread(target=self._reader, daemon=True).start()
        self.send(t="hello", name=name, half_w=20, half_h=12)

    def _reader(self):
        try:
            with self.sock.makefile("r", encoding="utf-8") as stream:
                for line in stream:
                    try:
                        packet = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(packet, dict):
                        self.inbox.put(packet)
        except (OSError, UnicodeError, ValueError):
            pass
        finally:
            self.inbox.put({"t": "_closed"})

    def send(self, **message):
        payload = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            with self.lock:
                if not self.closed:
                    self.sock.sendall(payload)
        except OSError:
            self.inbox.put({"t": "_closed"})

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass


class PixelGame:
    def __init__(
        self, host: str, port: int, name: str, *, fullscreen: bool = True,
    ):
        self.name = name
        self.fullscreen = bool(fullscreen)
        self.window_size = (1280, 820)
        self.net = Network(host, port, name)
        self.welcome = None
        self.state = None
        self.logs: list[str] = ["Добро пожаловать в Everwild!"]
        self.closed = False
        self.protocol_error = None
        self.pending_action = None
        self.held_move_keys: dict[int, tuple[int, int]] = {}
        self.next_move_at = 0.0
        self.aim_angle: float | None = None
        self.last_angle = 0.0
        self.auto_attack = None
        self.auto_attack_retry_at = 0.0
        self.chat: str | None = None
        self.request_seq = 0
        self.font = None
        self.small_font = None
        self.tiny_font = None
        self.bold_tiny_font = None
        self.sprites = {}
        # Visual-only movement history; server snapshots remain authoritative.
        self._movement_tracks = {}
        # Remember terrain explored on this level, including tiles that later
        # fall outside the server's current view window.
        self.seen: set[tuple[int, int]] = set()
        self._seen_tiles: dict[tuple[int, int], int] = {}
        self._seen_level_key: tuple[str, int, int, int] | None = None
        self._map_hit_test = None
        self.mouse_pos = None
        self._ping_sent_at = None
        self.ping_ms: int | None = None
        self.sound_enabled = True
        self._audio_ready = False
        self.sounds = {}
        self.facing_angle = 45.0
        self.action_animation = None
        self._held_sprite_cache = {}
        self.screen = None
        self._targeting_source = None
        self._targeting_cache = None
        self.ui = PixelUI(self)

    def send_action(self, kind: str, **payload):
        """Send a server action using the server request/ack protocol."""
        self.request_seq += 1
        request_id = f"{self.name}:{self.request_seq}"
        self.net.send(t=kind, req_id=request_id, **payload)
        return request_id

    @staticmethod
    def _sound_kind_for_log(value):
        """Classify important journal messages for short optional sound cues."""
        line = str(value).lower()
        if "[бой]" in line or "тебя: -" in line or "погибаешь" in line:
            return "combat"
        if "добыча" in line or "сундук" in line or "получено:" in line:
            return "loot"
        if "задание" in line or "новый уровень" in line or "квест" in line:
            return "quest"
        if any(word in line for word in (
            "урожай собран", "посадил", "срубаешь дерево", "киркой",
            "перекапываешь", "удобрил", "поливаешь", "продукция готова",
        )):
            return "work"
        return None

    @staticmethod
    def _log_color(value):
        """Map journal categories to the consistent semantic colors in the event journal."""
        line = str(value).lower()
        if line.startswith("!") or "[бой]" in line or "тебя: -" in line or "погибаешь" in line:
            return (235, 103, 89)
        if "новый уровень" in line or "победил" in line or "король" in line:
            return (112, 194, 213)
        if "добыча" in line or "сундук" in line or "ты крепнешь" in line:
            return (133, 200, 119)
        if "задание" in line or "квест" in line:
            return (112, 194, 213)
        if any(word in line for word in (
            "киркой", "срубаешь дерево", "перекапываешь", "посадил",
            "урожай собран", "созрела", "поливаешь", "удобрил",
            "накормлено", "продукция готова", "получено:",
        )):
            return (133, 200, 119)
        if "ты бьёшь" in line or "оглушён" in line:
            return (241, 190, 91)
        return TEXT

    @staticmethod
    def _log_bold(value):
        """Highlight work and production events in the event journal."""
        line = str(value).lower()
        return any(word in line for word in (
            "киркой", "срубаешь дерево", "перекапываешь", "посадил",
            "урожай собран", "созрела", "поливаешь", "удобрил",
            "накормлено", "продукция готова", "получено:",
        ))

    @staticmethod
    def _crop_sprite_key(crop):
        """Choose one of three crop silhouettes from authoritative growth data."""
        growth = max(0, int(crop.get("growth", 0)))
        limit = max(1, int(crop.get("limit", 1)))
        if crop.get("ready") or growth >= limit:
            return "crop_mature"
        if growth < limit // 2:
            return "crop_young"
        return "crop_growing"

    @staticmethod
    def _place_name(state):
        """Prefer the server's descriptive place name, with safe legacy fallbacks."""
        level = state.get("level", {})
        explicit = state.get("place_name") or level.get("place_name")
        if explicit:
            return str(explicit)
        name = str(level.get("name") or "Неизвестная местность")
        depth = int(level.get("depth", 0))
        if level.get("dungeon"):
            return f"{name} · глубина {depth}"
        biome_names = {0: "Поля", 1: "Лес", 2: "Горы"}
        biome_name = biome_names.get(level.get("biome"))
        return f"{biome_name} · {name}" if biome_name else name

    def add_log(self, value):
        line = str(value)
        self.logs.append(line)
        self.logs = self.logs[-80:]
        sound_kind = self._sound_kind_for_log(line)
        if sound_kind:
            self._play_sound(sound_kind)

    def _setup_audio(self):
        """Create small procedural sound cues; continue silently if audio is unavailable."""
        try:
            if pygame.mixer.get_init() is None:
                pygame.mixer.init(frequency=22050, size=-16, channels=1)
            mixer_info = pygame.mixer.get_init()
            if not mixer_info:
                return
            sample_rate = int(mixer_info[0])
            tones = {
                "combat": (150, 0.10),
                "loot": (740, 0.12),
                "quest": (560, 0.18),
                "work": (320, 0.07),
                "attack": (230, 0.08),
                "tool": (390, 0.09),
            }
            for name, (frequency, duration) in tones.items():
                count = max(1, int(sample_rate * duration))
                samples = array("h")
                for index in range(count):
                    progress = index / count
                    envelope = min(1.0, progress * 14.0) * (1.0 - progress) ** 1.6
                    sample = int(7500 * envelope * math.sin(
                        2.0 * math.pi * frequency * index / sample_rate
                    ))
                    samples.append(sample)
                self.sounds[name] = pygame.mixer.Sound(buffer=samples.tobytes())
            self._audio_ready = True
        except (pygame.error, OSError):
            self.sounds = {}
            self._audio_ready = False

    def _play_sound(self, name):
        if not getattr(self, "sound_enabled", False) or not getattr(self, "_audio_ready", False):
            return
        sound = getattr(self, "sounds", {}).get(name)
        if sound is not None:
            try:
                sound.play()
            except pygame.error:
                pass

    def _toggle_sound(self):
        self.sound_enabled = not getattr(self, "sound_enabled", True)
        return self.sound_enabled

    def _accept_pong(self, now=None):
        sent_at = getattr(self, "_ping_sent_at", None)
        if sent_at is None:
            return None
        now = time.monotonic() if now is None else float(now)
        self.ping_ms = max(0, round((now - sent_at) * 1000))
        self._ping_sent_at = None
        return self.ping_ms

    def pump(self):
        while True:
            try:
                packet = self.net.inbox.get_nowait()
            except queue.Empty:
                break
            kind = packet.get("t")
            if kind == "welcome":
                self.welcome = packet
                version = packet.get("version")
                if version != PROTOCOL_VERSION:
                    self.protocol_error = (
                        f"Несовместимая версия протокола: сервер v{version}, "
                        f"клиент поддерживает v{PROTOCOL_VERSION}."
                    )
                    self.add_log(self.protocol_error)
                    self.closed = True
                    self.net.close()
            elif kind == "state":
                self.state = packet
                attack = getattr(self, "auto_attack", None)
                if (attack is not None
                        and packet.get("ack") == attack.get("pending_req_id")):
                    attack["pending_req_id"] = None
            elif kind == "log":
                for line in packet.get("lines") or []:
                    self.add_log(line)
                    self.ui.notify(line)
            elif kind == "pong":
                self._accept_pong()
            elif kind == "ack":
                attack = getattr(self, "auto_attack", None)
                if (attack is not None
                        and packet.get("req_id") == attack.get("pending_req_id")):
                    attack["pending_req_id"] = None
            elif kind in ("info", "error", "result"):
                message = packet.get("text", "")
                suppress = (
                    self._handle_auto_attack_error(packet)
                    if kind == "error" else False
                )
                if message and not suppress:
                    display_message = (
                        f"! {message}"
                        if kind == "error" and not message.startswith("!")
                        else message
                    )
                    self.add_log(display_message)
                    self.ui.notify(display_message)
            elif kind == "chat":
                self.add_log(f'<{packet.get("from", "?")}> {packet.get("text", "")}')
            elif kind == "entity":
                self.ui.on_message(packet)
            elif kind in ("livestock", "village", "dialog", "dialog_end", "shop"):
                self.ui.on_message(packet)
            elif kind == "_closed":
                self.closed = True
        now = time.monotonic()
        if (getattr(self, "_ping_sent_at", None) is not None
                and now - self._ping_sent_at > 10.0):
            self._ping_sent_at = None
        if (getattr(self, "_ping_sent_at", None) is None
                and now - self.net.last_ping >= 5.0):
            self.net.send(t="ping")
            self.net.last_ping = now
            self._ping_sent_at = now
        self.ui.update_entity_index()

    @staticmethod
    def _map_data(state):
        """Decode lower-case visible tiles and upper-case remembered tiles."""
        level = state.get("level", {})
        view = state.get("view", {})
        x0, y0 = int(view.get("x0", 0)), int(view.get("y0", 0))
        cells = []
        for row_index, row in enumerate(view.get("rows", [])):
            wy = y0 + row_index
            for col_index, char in enumerate(row):
                if char == " ":
                    continue
                wx = x0 + col_index
                status = "visible" if char.islower() else "remembered"
                tile_id = ord(char.lower()) - ord("a")
                if 0 <= tile_id <= 14:
                    cells.append((wx, wy, tile_id, status))
        return level, cells

    @staticmethod
    def _entity_animation_key(entity, group, index):
        """Build a stable-enough visual key without requiring protocol changes."""
        identity = next(
            (entity.get(field) for field in ("id", "eid", "entity_id", "uid")
             if entity.get(field) is not None),
            None,
        )
        if identity is None:
            identity = (
                entity.get("name"), entity.get("job"),
                entity.get("ch"), index,
            )
        return group, identity

    def _movement_frame(self, key, x, y, now=None):
        """Return a two-frame walk cycle only shortly after a real tile change."""
        now = time.monotonic() if now is None else now
        tracks = getattr(self, "_movement_tracks", None)
        if tracks is None:
            tracks = self._movement_tracks = {}

        position = (int(x), int(y))
        track = tracks.get(key)
        if track is None:
            tracks[key] = {
                "position": position,
                "started_at": 0.0,
                "moving_until": 0.0,
            }
            return 0

        if track["position"] != position:
            track["position"] = position
            track["started_at"] = now
            track["moving_until"] = now + WALK_ANIMATION_DURATION

        if now >= track["moving_until"]:
            return 0
        elapsed = max(0.0, now - track["started_at"])
        return int(elapsed / WALK_ANIMATION_FRAME_INTERVAL) % 2

    def _sprite(self, key, frame=0, variant=0):
        cache_key = (key, int(frame) % 2, int(variant) % 4)
        if cache_key not in self.sprites:
            sprite = make_sprite(
                key, frame=cache_key[1], variant=cache_key[2],
            )
            self.sprites[cache_key] = pygame.transform.scale(
                sprite, (TILE_SIZE, TILE_SIZE)
            )
        return self.sprites[cache_key]

    def _camera_position(
        self, player_x, player_y, map_w, map_h, now=None,
        world_w=None, world_h=None,
    ):
        """Ease a world-pixel camera toward the player, clamped to level bounds."""
        now = time.monotonic() if now is None else float(now)
        target_x = (float(player_x) + 0.5) * TILE_SIZE - map_w / 2
        target_y = (float(player_y) + 0.5) * TILE_SIZE - map_h / 2

        # The camera's top-left corner cannot leave the world. If a level is
        # smaller than the viewport, center that level instead of exposing void.
        if world_w is not None:
            world_px = max(1, int(world_w)) * TILE_SIZE
            if world_px <= map_w:
                target_x = (world_px - map_w) / 2
            else:
                target_x = min(max(target_x, 0.0), world_px - map_w)
        if world_h is not None:
            world_px = max(1, int(world_h)) * TILE_SIZE
            if world_px <= map_h:
                target_y = (world_px - map_h) / 2
            else:
                target_y = min(max(target_y, 0.0), world_px - map_h)

        viewport_key = (map_w, map_h, world_w, world_h)
        camera = getattr(self, "_camera", None)

        if camera is None or camera["viewport"] != viewport_key:
            self._camera = {
                "x": target_x,
                "y": target_y,
                "last_update": now,
                "viewport": viewport_key,
            }
            return target_x, target_y

        elapsed = max(0.0, now - camera["last_update"])
        dx = target_x - camera["x"]
        dy = target_y - camera["y"]

        # Large discontinuities (e.g. respawn/teleport) should not pan across
        # the entire world. Normal one-cell steps ease smoothly.
        if math.hypot(dx, dy) >= CAMERA_SNAP_DISTANCE:
            camera["x"], camera["y"] = target_x, target_y
        elif elapsed:
            blend = 1.0 - math.exp(-CAMERA_SMOOTHING * elapsed)
            camera["x"] += dx * blend
            camera["y"] += dy * blend

        camera["last_update"] = now
        return camera["x"], camera["y"]

    def _cell_screen_pos(self, x, y, x0, y0, offset_x, offset_y):
        return (
            offset_x + (x - x0) * TILE_SIZE,
            offset_y + (y - y0) * TILE_SIZE,
        )

    def draw_map(self, surface, state):
        level, cells = self._map_data(state)

        # Name/depth identify the current level; dimensions also guard against
        # a same-named replacement map being mistaken for the previous one.
        level_key = (
            str(level.get("name") or ""),
            int(level.get("depth", 0)),
            int(level.get("w", 0)),
            int(level.get("h", 0)),
        )
        if getattr(self, "_seen_level_key", None) != level_key:
            self.seen = set()
            self._seen_tiles = {}
            self._seen_level_key = level_key

        current_status = {}
        for wx, wy, tile_id, status in cells:
            position = (wx, wy)
            self.seen.add(position)
            self._seen_tiles[position] = tile_id
            current_status[position] = status

        view = state.get("view", {})
        me = state.get("me", {})
        player_x, player_y = int(me.get("x", 0)), int(me.get("y", 0))
        rows = view.get("rows", [])
        # Actual server data shrinks at level borders; use the requested
        # viewport dimensions for camera math, clipping and HUD placement.
        view_w = max((len(row) for row in rows), default=1)
        view_h = max(1, len(rows))
        viewport_w = max(view_w, getattr(self, "viewport_tiles_w", view_w))
        viewport_h = max(1, getattr(self, "viewport_tiles_h", view_h))
        x0, y0 = int(view.get("x0", 0)), int(view.get("y0", 0))
        map_w, map_h = viewport_w * TILE_SIZE, viewport_h * TILE_SIZE
        base_offset_x = max(0, (surface.get_width() - map_w) // 2)
        base_offset_y = 12
        camera_x, camera_y = self._camera_position(
            player_x, player_y, map_w, map_h,
            world_w=level.get("w"), world_h=level.get("h"),
        )
        # Convert world-pixel camera coordinates into the same origin used by
        # every tile/entity/overlay renderer, keeping the whole scene aligned.
        offset_x = base_offset_x + x0 * TILE_SIZE - camera_x
        offset_y = base_offset_y + y0 * TILE_SIZE - camera_y
        viewport = pygame.Rect(base_offset_x, base_offset_y, map_w, map_h)
        self._map_hit_test = {
            "x0": x0, "y0": y0, "view_w": view_w, "view_h": view_h,
            "offset_x": offset_x, "offset_y": offset_y,
            "viewport": viewport, "status": current_status,
        }
        previous_clip = surface.get_clip()

        surface.fill(MAP_BG)
        surface.set_clip(previous_clip.clip(viewport))
        water_animation_frame = int(time.monotonic() * 2) % 2
        # Restrict iteration to this viewport instead of scanning the player's
        # entire explored map on every frame.
        first_x = max(0, math.floor(camera_x / TILE_SIZE))
        first_y = max(0, math.floor(camera_y / TILE_SIZE))
        last_x = math.ceil((camera_x + map_w) / TILE_SIZE)
        last_y = math.ceil((camera_y + map_h) / TILE_SIZE)
        if level.get("w") is not None:
            last_x = min(last_x, int(level["w"]))
        if level.get("h") is not None:
            last_y = min(last_y, int(level["h"]))

        cell_ids = self._seen_tiles
        render_cells = []
        for wy in range(first_y, max(first_y, last_y)):
            for wx in range(first_x, max(first_x, last_x)):
                tile_id = cell_ids.get((wx, wy))
                if tile_id is None:
                    continue
                render_cells.append((
                    wx, wy, tile_id,
                    current_status.get((wx, wy), "remembered"),
                ))

        def neighbor_mask(wx, wy, matching_ids):
            mask = 0
            for bit, dx, dy in (
                (1, 0, -1), (2, 1, 0), (4, 0, 1), (8, -1, 0),
            ):
                if cell_ids.get((wx + dx, wy + dy)) in matching_ids:
                    mask |= bit
            return mask

        is_dungeon = bool(level.get("dungeon"))
        remembered_cells = set()
        for wx, wy, tile_id, status in render_cells:
            px, py = self._cell_screen_pos(wx, wy, x0, y0, offset_x, offset_y)
            tile_key = TILE_NAMES.get(tile_id, "grass")

            # Rock and cave cells have different roles on the surface and
            # underground. Render connected cliffs/walls as continuous masses,
            # and render CAVE as a stone walkway/floor rather than a cave icon.
            if tile_id == 2:
                wall_mask = neighbor_mask(wx, wy, {2})
                tile_key = (
                    f"dungeon_wall_{wall_mask}" if is_dungeon
                    else f"mountain_rock_{wall_mask}"
                )
            elif tile_id == 3:
                tile_key = "dungeon_floor" if is_dungeon else "cave_floor"
            elif tile_id == 5:
                wall_mask = neighbor_mask(wx, wy, {5, 6})
                tile_key = f"house_wall_{wall_mask}"
            elif tile_id == 6:
                # The adjacent interior floor tells which side of the wall the
                # doorway opens onto. This keeps all four house orientations right.
                if cell_ids.get((wx, wy - 1)) == 8:
                    door_side = "s"
                elif cell_ids.get((wx, wy + 1)) == 8:
                    door_side = "n"
                elif cell_ids.get((wx - 1, wy)) == 8:
                    door_side = "e"
                elif cell_ids.get((wx + 1, wy)) == 8:
                    door_side = "w"
                else:
                    door_side = "s"
                tile_key = f"house_door_{door_side}"
            elif tile_id == 7:
                # Paths merge through their four cardinal neighbours. A road
                # touching a house entrance extends right up to its threshold.
                path_mask = neighbor_mask(wx, wy, {6, 7})
                tile_key = f"path_{path_mask}"
            elif tile_id in (13, 14):
                fence_mask = neighbor_mask(wx, wy, {13, 14})
                tile_key = (
                    f"fence_gate_{fence_mask}" if tile_id == 14
                    else f"fence_{fence_mask}"
                )
            elif tile_id == 0:
                # Meadow turns into leaf litter where several trees surround it.
                tree_neighbours = sum(
                    cell_ids.get((wx + dx, wy + dy)) == 1
                    for dx, dy in (
                        (-1, -1), (0, -1), (1, -1),
                        (-1, 0),              (1, 0),
                        (-1, 1),  (0, 1),  (1, 1),
                    )
                )
                if tree_neighbours >= 3:
                    tile_key = "forest_floor"

            # Coordinate-seeded variation keeps adjacent tiles from repeating
            # the exact same texture. It remains stable between frames.
            variant = (
                (wx * 73856093) ^ (wy * 19349663) ^ (tile_id * 83492791)
            ) & 3
            tile_frame = water_animation_frame if tile_key == "water" else 0
            surface.blit(self._sprite(tile_key, tile_frame, variant), (px, py))
            if status == "remembered":
                remembered_cells.add((wx, wy))

        for crop in state.get("crops", []):
            cx, cy = int(crop["x"]), int(crop["y"])
            px, py = self._cell_screen_pos(cx, cy, x0, y0, offset_x, offset_y)
            key = self._crop_sprite_key(crop)
            surface.blit(self._sprite(key), (px, py))

        for structure in level.get("structures", []):
            sx, sy = int(structure["x"]), int(structure["y"])
            px, py = self._cell_screen_pos(sx, sy, x0, y0, offset_x, offset_y)
            structure_type = str(structure.get("type", "workbench"))
            structure_frame = (
                int(time.monotonic() * 4) % 2 if structure_type == "campfire" else 0
            )
            surface.blit(self._sprite(structure_type, structure_frame), (px, py))

        # Shade terrain, crops and structures together; live entities are only
        # supplied by the server for currently visible cells.
        if remembered_cells:
            memory_shade = pygame.Surface(
                (TILE_SIZE, TILE_SIZE), pygame.SRCALPHA,
            )
            memory_shade.fill((8, 12, 20, 90))
            for wx, wy in remembered_cells:
                px, py = self._cell_screen_pos(
                    wx, wy, x0, y0, offset_x, offset_y,
                )
                surface.blit(memory_shade, (px, py))

        for index, entity in enumerate(state.get("entities", [])):
            ex, ey = int(entity["x"]), int(entity["y"])
            px, py = self._cell_screen_pos(ex, ey, x0, y0, offset_x, offset_y)
            key = entity_sprite_key(entity)
            animation_key = self._entity_animation_key(entity, "entity", index)
            frame = self._movement_frame(animation_key, ex, ey)
            surface.blit(self._sprite(key, frame), (px, py))

        for index, other in enumerate(state.get("players", [])):
            ox, oy = int(other["x"]), int(other["y"])
            px, py = self._cell_screen_pos(ox, oy, x0, y0, offset_x, offset_y)
            if int(other.get("hp", 1)) <= 0:
                surface.blit(self._sprite("player_dead"), (px, py))
                continue
            animation_key = self._entity_animation_key(other, "player", index)
            frame = self._movement_frame(animation_key, ox, oy)
            surface.blit(self._sprite("player", frame), (px, py))
            self._draw_held_equipment(
                surface, px, py, other.get("weapon") or other.get("tool"),
                float(other.get("facing_angle", 45.0)),
            )

        if x0 <= player_x < x0 + view_w and y0 <= player_y < y0 + view_h:
            px, py = self._cell_screen_pos(player_x, player_y, x0, y0, offset_x, offset_y)
            frame = self._movement_frame(("player", "local"), player_x, player_y)
            surface.blit(self._sprite("player", frame), (px, py))
            self._draw_player_health_bar(surface, px, py, me)

        phase = (state.get("day") or {}).get("phase", "day")
        if phase in ("dusk", "night", "dawn"):
            alpha = {"dusk": 28, "night": 72, "dawn": 42}[phase]
            shade = pygame.Surface((map_w, map_h), pygame.SRCALPHA)
            shade.fill((13, 20, 42, alpha))
            surface.blit(shade, viewport.topleft)

        # Keep gameplay overlays crisp at night, as the original renderer does.
        self._draw_entity_health_bars(
            surface, state, x0, y0, offset_x, offset_y,
        )
        self._draw_world_overlays(
            surface, state, x0, y0, offset_x, offset_y, view_w, view_h,
        )
        if x0 <= player_x < x0 + view_w and y0 <= player_y < y0 + view_h:
            player_px, player_py = self._cell_screen_pos(
                player_x, player_y, x0, y0, offset_x, offset_y,
            )
            self._draw_player_feedback(
                surface, me, player_px, player_py,
            )
        surface.set_clip(previous_clip)
        return base_offset_y + map_h

    @staticmethod
    def _entity_target_id(entity):
        """Return the stable target key sent by the server, with a test fallback."""
        if entity.get("id") is not None:
            return str(entity["id"])
        return (
            f"{entity.get('kind', '')}:{entity.get('ch', '?')}:"
            f"{entity.get('name', '')}:{int(entity.get('x', 0))}:"
            f"{int(entity.get('y', 0))}"
        )

    def _build_targeting_state(self, state=None):
        """Adapt and cache a network snapshot for the original targeting API."""
        if state is None:
            state = self.state or {}
        if getattr(self, "_targeting_source", None) is state:
            return self._targeting_cache

        level_data = state.get("level", {})
        width = max(1, int(level_data.get("w", 1)))
        height = max(1, int(level_data.get("h", 1)))
        grid = [[0 for _ in range(width)] for _ in range(height)]

        _level, cells = self._map_data(state)
        for x, y, tile_id, _status in cells:
            if 0 <= x < width and 0 <= y < height:
                grid[y][x] = tile_id
        # The viewport's memory cache also contains previously explored
        # cells outside the latest network slice. Keep them in local geometry
        # previews instead of silently treating them as default grass.
        for (x, y), tile_id in getattr(self, "_seen_tiles", {}).items():
            if 0 <= x < width and 0 <= y < height:
                grid[y][x] = tile_id

        me = state.get("me", {})
        player = SimpleNamespace(
            x=int(me.get("x", 0)),
            y=int(me.get("y", 0)),
            equipped_weapon=me.get("weapon"),
        )
        entities = [
            SimpleNamespace(
                x=int(entity.get("x", 0)),
                y=int(entity.get("y", 0)),
                char=str(entity.get("ch", "?")),
                kind=entity.get("kind", "peaceful"),
                attitude=entity.get("att", "neutral"),
                owner=entity.get("owner"),
                hp=int(entity.get("hp", 1)),
                target_id=self._entity_target_id(entity),
            )
            for entity in state.get("entities", [])
            if int(entity.get("hp", 1)) > 0
        ]
        visible = {
            (x, y) for x, y, _tile, status in cells if status == "visible"
        }
        level = SimpleNamespace(
            grid=grid, entities=entities, visible=visible,
        )
        self._targeting_cache = {"player": player, "current": level}
        self._targeting_source = state
        return self._targeting_cache

    def _aim_preview(self, state=None):
        """Return the original client's affected cells, target and weapon mode."""
        if self.aim_angle is None:
            return set(), None, False
        targeting_state = self._build_targeting_state(state)
        cells, target = game_aim_preview(targeting_state, self.aim_angle)
        return set(cells), target, game_is_ranged(targeting_state["player"])

    @staticmethod
    def _should_draw_entity_hp(entity, target=None):
        """Mirror SHOW_ENEMY_HP, also showing the currently selected target."""
        if entity.get("kind") == "chest":
            return False
        hp = max(0, int(entity.get("hp", 0)))
        maxhp = max(1, int(entity.get("maxhp", 1)))
        boss = bool(TYPES.get(str(entity.get("ch", "")), {}).get("boss", False))
        selected = (
            target is not None
            and int(entity.get("x", -1)) == int(target.x)
            and int(entity.get("y", -1)) == int(target.y)
        )
        return boss or hp < maxhp or selected

    @staticmethod
    def _draw_player_health_bar(surface, px, py, me):
        """Draw a compact HP bar at the top edge of the local player tile."""
        hp = max(0, int(me.get("hp", 0)))
        maxhp = max(1, int(me.get("maxhp", 1)))
        ratio = min(1.0, hp / maxhp)
        width, height = TILE_SIZE - 8, 4
        bar = pygame.Rect(px + 4, py + 1, width, height)
        pygame.draw.rect(surface, (18, 23, 24), bar)
        inner = bar.inflate(-2, -2)
        fill = inner.copy()
        fill.width = round(inner.width * ratio)
        color = (
            (204, 75, 66) if ratio <= 0.30
            else (220, 166, 70) if ratio <= 0.60
            else (112, 190, 95)
        )
        if fill.width > 0:
            pygame.draw.rect(surface, color, fill)
        pygame.draw.rect(surface, (235, 221, 183), bar, 1)

    @staticmethod
    def _hover_tooltip_data(state, wx, wy):
        """Describe only entities and objects present in the current snapshot."""
        me = state.get("me", {})
        if (int(me.get("x", -1)), int(me.get("y", -1))) == (wx, wy):
            return (
                str(me.get("name", "Вы")),
                f"HP {me.get('hp', 0)}/{me.get('maxhp', 1)}",
            )
        for entity in state.get("entities", []):
            if (int(entity.get("x", -1)), int(entity.get("y", -1))) == (wx, wy):
                detail = f"HP {entity.get('hp', 0)}/{entity.get('maxhp', 1)}"
                if entity.get("att") == "hostile":
                    detail += " · Враждебное"
                return str(entity.get("name") or "Существо"), detail
        for crop in state.get("crops", []):
            if (int(crop.get("x", -1)), int(crop.get("y", -1))) == (wx, wy):
                stage = PixelGame._crop_sprite_key(crop)
                stage_names = {
                    "crop_young": "Молодой росток",
                    "crop_growing": "Растение растёт",
                    "crop_mature": "Урожай созрел",
                }
                crop_id = str(crop.get("crop", ""))
                crop_name = CROPS.get(crop_id, {}).get("name", crop_id or "Растение")
                return crop_name, stage_names[stage]
        level = state.get("level", {})
        for structure in level.get("structures", []):
            if (int(structure.get("x", -1)), int(structure.get("y", -1))) == (wx, wy):
                return (
                    str(structure.get("name") or structure.get("type") or "Постройка"),
                    "Производственная станция",
                )
        cells = {
            (x, y): tile for x, y, tile, _status
            in PixelGame._map_data(state)[1]
        }
        tile_id = cells.get((wx, wy))
        tile_labels = {
            0: "Трава", 1: "Дерево", 2: "Скальная порода",
            3: "Пещера", 4: "Вода", 5: "Стена дома",
            6: "Дверь", 7: "Тропинка", 8: "Пол",
            9: "Лестница вниз", 10: "Лестница вверх",
            11: "Земля", 12: "Вспаханная почва",
            13: "Ограда", 14: "Ворота",
        }
        if tile_id is None:
            return None
        return tile_labels.get(tile_id, "Местность"), "Клетка карты"

    def _draw_hover_tooltip(self, surface, state):
        if ((getattr(self, "ui", None) and (self.ui.modal or self.ui.side_panel))
                or self.chat is not None):
            return
        hit = getattr(self, "_map_hit_test", None)
        mouse = getattr(self, "mouse_pos", None)
        if not hit or mouse is None or not hit["viewport"].collidepoint(mouse):
            return
        wx = int(math.floor((mouse[0] - hit["offset_x"]) / TILE_SIZE))
        wy = int(math.floor((mouse[1] - hit["offset_y"]) / TILE_SIZE))
        status = hit["status"].get((wx, wy))
        if status is None:
            return
        content = self._hover_tooltip_data(state, wx, wy)
        if content is None:
            return
        title, detail = content
        title_surface = self.small_font.render(title[:48], True, TEXT)
        detail_surface = self.tiny_font.render(detail[:64], True, MUTED)
        width = max(title_surface.get_width(), detail_surface.get_width()) + 20
        height = title_surface.get_height() + detail_surface.get_height() + 14
        left = min(max(8, mouse[0] + 16), surface.get_width() - width - 8)
        top = min(max(8, mouse[1] + 18), surface.get_height() - height - 8)
        rect = pygame.Rect(left, top, width, height)
        pygame.draw.rect(surface, (24, 30, 27), rect, border_radius=6)
        pygame.draw.rect(surface, (164, 129, 79), rect, 1, border_radius=6)
        surface.blit(title_surface, (left + 10, top + 5))
        surface.blit(detail_surface, (left + 10, top + 5 + title_surface.get_height()))

    def _draw_entity_health_bars(
        self, surface, state, x0, y0, offset_x, offset_y,
    ):
        entities = state.get("entities", [])
        if not entities:
            return

        target = None
        attack = getattr(self, "auto_attack", None)
        if attack is not None:
            locked = next((
                entity for entity in entities
                if self._entity_target_id(entity) == attack.get("target_id")
            ), None)
            if locked is not None:
                target = SimpleNamespace(
                    x=int(locked.get("x", -1)), y=int(locked.get("y", -1)),
                )
        elif self.aim_angle is not None:
            _cells, target, _ranged = self._aim_preview(state)

        occupied = {
            (int(entity.get("x", -1)), int(entity.get("y", -1)))
            for entity in entities
        }
        player = state.get("me", {})
        player_pos = (int(player.get("x", -1)), int(player.get("y", -1)))
        visible = self._build_targeting_state(state)["current"].visible

        for entity in entities:
            if not self._should_draw_entity_hp(entity, target):
                continue
            ex, ey = int(entity.get("x", -1)), int(entity.get("y", -1))
            screen_y = ey - y0
            above = (ex, ey - 1)

            # Match the original renderer's collision/visibility rules for bars.
            if screen_y <= 0 or above in occupied or above == player_pos:
                continue
            if above not in visible:
                continue

            hp = max(0, int(entity.get("hp", 0)))
            maxhp = max(1, int(entity.get("maxhp", 1)))
            ratio = min(1.0, hp / maxhp)
            if ratio <= 0.30:
                fill_color = (211, 70, 68)
            elif ratio <= 0.60:
                fill_color = (226, 166, 73)
            else:
                fill_color = (91, 190, 104)

            tile_x = offset_x + (ex - x0) * TILE_SIZE
            tile_y = offset_y + (screen_y - 1) * TILE_SIZE
            bar_width, bar_height = TILE_SIZE - 6, 5
            bar_x = tile_x + (TILE_SIZE - bar_width) // 2
            bar_y = tile_y + (TILE_SIZE - bar_height) // 2
            bar = pygame.Rect(bar_x, bar_y, bar_width, bar_height)
            pygame.draw.rect(surface, (20, 24, 29), bar, border_radius=1)
            inner = bar.inflate(-2, -2)
            pygame.draw.rect(surface, (65, 66, 67), inner)
            if ratio > 0:
                fill = inner.copy()
                fill.width = max(1, round(inner.width * ratio))
                pygame.draw.rect(surface, fill_color, fill)
            pygame.draw.rect(surface, (12, 15, 19), bar, 1, border_radius=1)

    def _draw_world_overlays(
        self, surface, state, x0, y0, offset_x, offset_y,
        view_w, view_h,
    ):
        me = state.get("me", {})
        px, py = int(me.get("x", 0)), int(me.get("y", 0))
        targeting_state = self._build_targeting_state(state)
        player = targeting_state["player"]
        # Keep the weapon radius hidden during ordinary movement/combat.
        # It is useful only while the player is manually aiming with Shift+F.
        if self.aim_angle is not None:
            for tx, ty in game_reach_ring(targeting_state):
                if not (x0 <= tx < x0 + view_w and y0 <= ty < y0 + view_h):
                    continue
                rect = pygame.Rect(
                    offset_x + (tx - x0) * TILE_SIZE + 3,
                    offset_y + (ty - y0) * TILE_SIZE + 3,
                    TILE_SIZE - 6, TILE_SIZE - 6,
                )
                pygame.draw.rect(
                    surface, (106, 156, 205), rect, 1, border_radius=4,
                )

        if self.aim_angle is not None:
            aim_cells, target = game_aim_preview(
                targeting_state, self.aim_angle,
            )
            ranged = game_is_ranged(player)
            # The original preview highlights the actual affected cells:
            # a ray that ends at its first hit for ranged weapons, or the
            # melee sector for close combat. No full-range line is drawn.
            shade = pygame.Surface((TILE_SIZE, TILE_SIZE), pygame.SRCALPHA)
            if ranged:
                for tx, ty in aim_cells:
                    if not (x0 <= tx < x0 + view_w and y0 <= ty < y0 + view_h):
                        continue
                    cell_x = offset_x + (tx - x0) * TILE_SIZE
                    cell_y = offset_y + (ty - y0) * TILE_SIZE
                    center = (cell_x + TILE_SIZE // 2, cell_y + TILE_SIZE // 2)
                    pygame.draw.circle(surface, (255, 213, 103), center, 3)
                    pygame.draw.circle(surface, (70, 48, 24), center, 4, 1)
            else:
                shade.fill((232, 190, 104, 48))
                for tx, ty in aim_cells:
                    if not (x0 <= tx < x0 + view_w and y0 <= ty < y0 + view_h):
                        continue
                    cell_x = offset_x + (tx - x0) * TILE_SIZE
                    cell_y = offset_y + (ty - y0) * TILE_SIZE
                    surface.blit(shade, (cell_x, cell_y))
                    pygame.draw.rect(
                        surface, (232, 190, 104),
                        (cell_x + 2, cell_y + 2, TILE_SIZE - 4, TILE_SIZE - 4),
                        1, border_radius=3,
                    )

            if target is not None:
                if x0 <= target.x < x0 + view_w and y0 <= target.y < y0 + view_h:
                    target_x = offset_x + (target.x - x0) * TILE_SIZE
                    target_y = offset_y + (target.y - y0) * TILE_SIZE
                    target_rect = pygame.Rect(
                        target_x + 2, target_y + 2,
                        TILE_SIZE - 4, TILE_SIZE - 4,
                    )
                    pygame.draw.rect(
                        surface, (255, 104, 82), target_rect, 2,
                        border_radius=4,
                    )
                    pygame.draw.circle(
                        surface, (255, 220, 170),
                        target_rect.center, 5, 1,
                    )

        if self.pending_action:
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    tx, ty = px + dx, py + dy
                    if x0 <= tx < x0 + view_w and y0 <= ty < y0 + view_h:
                        rect = pygame.Rect(
                            offset_x + (tx - x0) * TILE_SIZE + 2,
                            offset_y + (ty - y0) * TILE_SIZE + 2,
                            TILE_SIZE - 4, TILE_SIZE - 4,
                        )
                        pygame.draw.rect(surface, ACCENT, rect, 2, border_radius=4)

    def draw_hud(self, surface, map_bottom, state):
        h, w = surface.get_height(), surface.get_width()
        hud_y = min(map_bottom + 10, h - 160)
        hud_h = max(160, h - hud_y)
        pygame.draw.rect(surface, HUD_BG, (0, hud_y, w, hud_h))
        # Warm timber-and-brass frame, kept separate from the moving world.
        pygame.draw.line(surface, (157, 119, 65), (0, hud_y), (w, hud_y), 3)
        pygame.draw.line(surface, (75, 99, 65), (0, hud_y + 4), (w, hud_y + 4), 1)
        pygame.draw.rect(
            surface, (75, 91, 66),
            pygame.Rect(8, hud_y + 8, max(1, w - 16), max(1, hud_h - 16)),
            1, border_radius=7,
        )

        me = state.get("me", {})
        hp, maxhp = max(0, int(me.get("hp", 0))), max(1, int(me.get("maxhp", 1)))
        level = int(me.get("level", 1))
        xp, xp_next = int(me.get("xp", 0)), max(1, int(me.get("xp_next", 20)))
        day = state.get("day") or {}
        phase = day.get("phase", "day")
        phase_names = {"day": "День", "dusk": "Сумерки", "night": "Ночь", "dawn": "Рассвет"}
        title = (
            f"{me.get('name', self.name)}   HP {hp}/{maxhp}   "
            f"Уровень {level}   Опыт {xp}/{xp_next}   "
            f"Золото {me.get('gold', 0)}   День {day.get('number', 1)} · {phase_names.get(phase, phase)}"
        )
        surface.blit(self.font.render(title, True, TEXT), (18, hud_y + 10))
        bar_rect = pygame.Rect(18, hud_y + 42, min(260, w // 3), 14)
        pygame.draw.rect(surface, (24, 31, 29), bar_rect, border_radius=6)
        hp_rect = bar_rect.copy()
        hp_rect.width = int(bar_rect.width * hp / maxhp)
        if hp_rect.width:
            pygame.draw.rect(surface, (174, 70, 62), hp_rect, border_radius=6)
            pygame.draw.line(
                surface, (225, 126, 96),
                (hp_rect.x + 4, hp_rect.y + 2),
                (max(hp_rect.x + 4, hp_rect.right - 4), hp_rect.y + 2), 1,
            )
        pygame.draw.rect(surface, (123, 93, 65), bar_rect, 1, border_radius=6)

        quest = me.get("quest") or {}
        story = me.get("story_quest") or {}
        quest_text = ""
        if quest:
            quest_text = f"Задание: {quest.get('text', quest.get('id', ''))} · {quest.get('progress', 0)}/{quest.get('target', 0)}"
        elif story:
            quest_text = f"Сюжет: {story.get('text', story.get('stage', ''))}"
        surface.blit(self.small_font.render(quest_text or "Нет активного задания", True, MUTED),
                     (300, hud_y + 40))
        controls, controls2 = pygame_hud_controls()
        surface.blit(self.tiny_font.render(controls, True, MUTED), (18, hud_y + 82))
        surface.blit(self.tiny_font.render(controls2, True, MUTED), (18, hud_y + 102))
        location = self._place_name(state)
        location_text = self.small_font.render(f"Локация: {location}", True, ACCENT)
        surface.blit(location_text, (300, hud_y + 60))

        ping = getattr(self, "ping_ms", None)
        ping_label = "PING  —" if ping is None else f"PING  {ping} ms"
        ping_color = (
            MUTED if ping is None else
            (133, 200, 119) if ping < 120 else
            (241, 190, 91) if ping < 250 else (235, 103, 89)
        )
        ping_text = self.small_font.render(ping_label, True, ping_color)
        surface.blit(ping_text, ping_text.get_rect(topright=(w - 20, hud_y + 12)))

        for i, line in enumerate(self.logs[-3:]):
            bold_font = getattr(self, "bold_tiny_font", None)
            log_font = bold_font if self._log_bold(line) and bold_font else self.tiny_font
            surface.blit(log_font.render(line[:180], True, self._log_color(line)),
                         (18, hud_y + 108 + i * 16))

    def _direction(self, event):
        char = getattr(event, "unicode", "") or ""
        direction = direction_for_char(char)
        if direction is not None:
            return direction
        return direction_for_char(
            pygame.key.name(event.key),
        )

    def _aim_rotation_step(self):
        weapon = ITEMS.get((self.state or {}).get("me", {}).get("weapon"), {})
        return 15 if weapon.get("ammo") else 45

    def _nearest_target_angle(self):
        """Return the nearest attackable hostile's angle, or None if no target exists."""
        targeting_state = self._build_targeting_state(self.state or {})
        # None is intentional: F must not enter targeting mode by reusing the
        # previous angle when no hostile is in weapon reach or line of sight.
        angle = game_auto_aim_angle(targeting_state, default=None)
        if angle is None:
            return None
        if not game_is_ranged(targeting_state["player"]):
            angle = round(angle / 45.0) * 45.0 % 360
        return angle

    def _send_attack_angle(self, angle, *, tracked=False, target_id=None):
        """Send one attack and play the matching local animation."""
        angle = float(angle) % 360
        self.last_angle = angle
        me = (self.state or {}).get("me", {})
        weapon_id = me.get("weapon")
        weapon = ITEMS.get(weapon_id, {})
        animation = "shoot" if weapon.get("ammo") else "melee"
        self._start_action_animation(angle, animation, item_id=weapon_id)
        payload = {"angle": round(angle, 2)}
        if tracked:
            if target_id is not None:
                payload["target_id"] = target_id
            return self.send_action("attack", **payload)
        self.net.send(t="attack", **payload)
        return None

    def _fire(self):
        if self.aim_angle is None:
            return
        self._send_attack_angle(self.aim_angle)
        self.aim_angle = None

    def _start_auto_attack(self, now=None):
        """Lock the hostile actually selected by the server-compatible hit preview."""
        now = time.monotonic() if now is None else float(now)
        angle = self._nearest_target_angle()
        if angle is None:
            return False
        targeting_state = self._build_targeting_state(self.state or {})
        target = game_aim_preview(targeting_state, angle)[1]
        if (target is None or getattr(target, "attitude", "neutral") != "hostile"
                or getattr(target, "kind", None) == "livestock"
                or getattr(target, "owner", None) == "player"):
            return False

        target_id = getattr(target, "target_id", None)
        if target_id is None:
            return False
        me = (self.state or {}).get("me", {})
        self.auto_attack = {
            "target_id": target_id,
            "weapon_id": me.get("weapon"),
            "pending_req_id": None,
            "next_attack_at": now + AUTO_ATTACK_INTERVAL,
        }
        self.auto_attack["pending_req_id"] = self._send_attack_angle(
            angle, tracked=True, target_id=target_id,
        )
        return True

    def _locked_target_angle(self, target_id):
        """Aim only at the locked entity; never substitute another enemy."""
        state = self.state or {}
        me = state.get("me", {})
        raw_target = next((
            entity for entity in state.get("entities", [])
            if self._entity_target_id(entity) == target_id
        ), None)
        if raw_target is None or int(raw_target.get("hp", 0)) <= 0:
            return None
        if (raw_target.get("att") != "hostile"
                or raw_target.get("kind") == "livestock"
                or raw_target.get("owner") == "player"):
            return None

        dx = int(raw_target.get("x", 0)) - int(me.get("x", 0))
        dy = int(raw_target.get("y", 0)) - int(me.get("y", 0))
        if not (dx or dy):
            return None
        angle = math.degrees(math.atan2(dy, dx)) % 360
        targeting_state = self._build_targeting_state(state)
        if not game_is_ranged(targeting_state["player"]):
            angle = round(angle / 45.0) * 45.0 % 360

        # The preview mirrors server hit resolution. Stop rather than hit a
        # different creature if the target moved behind a blocker or another foe.
        hit_target = game_aim_preview(targeting_state, angle)[1]
        if hit_target is None or getattr(hit_target, "target_id", None) != target_id:
            return None
        return angle

    def _handle_auto_attack_error(self, packet):
        """Handle a correlated server rejection without creating cooldown spam."""
        attack = getattr(self, "auto_attack", None)
        if (attack is None
                or packet.get("req_id") != attack.get("pending_req_id")):
            return False
        attack["pending_req_id"] = None
        if packet.get("code") == "cooldown":
            try:
                retry_after = max(0.0, float(packet.get("retry_after", 0.0)))
            except (TypeError, ValueError):
                retry_after = 0.0
            attack["next_attack_at"] = time.monotonic() + retry_after + 0.05
            return True
        self.auto_attack = None
        # Avoid retrying a server-rejected target on every render frame.
        self.auto_attack_retry_at = time.monotonic() + AUTO_ATTACK_INTERVAL
        return False

    def update_auto_attack(self, now=None):
        """Automatically attack the nearest reachable hostile while combat is allowed."""
        now = time.monotonic() if now is None else float(now)
        state = self.state or {}
        me = state.get("me", {})

        # Automatic combat pauses for interfaces and explicit manual aiming.
        if (self.closed or getattr(self.ui, "modal", None)
                or self.chat is not None or self.aim_angle is not None
                or self.pending_action is not None):
            self.auto_attack = None
            return
        if not me or int(me.get("hp", 1)) <= 0:
            self.auto_attack = None
            return

        attack = getattr(self, "auto_attack", None)
        if attack is not None and me.get("weapon") != attack.get("weapon_id"):
            self.auto_attack = None
            attack = None

        # No keypress is required: acquire a target as soon as a hostile is
        # visible, in weapon reach and reachable by the weapon's attack path.
        if attack is None:
            if now < getattr(self, "auto_attack_retry_at", 0.0):
                return
            self._start_auto_attack(now=now)
            return

        angle = self._locked_target_angle(attack["target_id"])
        if angle is None:
            # The current target died, moved out of reach, or became blocked.
            # Immediately look for another eligible hostile instead of stopping
            # automatic combat entirely.
            self.auto_attack = None
            self._start_auto_attack(now=now)
            return
        if attack.get("pending_req_id") is not None or now < attack["next_attack_at"]:
            return

        attack["pending_req_id"] = self._send_attack_angle(
            angle, tracked=True, target_id=attack["target_id"],
        )
        attack["next_attack_at"] = now + AUTO_ATTACK_INTERVAL

    def cancel_auto_attack(self):
        self.auto_attack = None

    def _start_action_animation(self, angle, kind, *, item_id=None, now=None):
        """Start a brief visual-only swing, shot or tool-use animation."""
        now = time.monotonic() if now is None else float(now)
        duration = {"shoot": 0.22, "melee": 0.34, "tool": 0.32}.get(kind, 0.30)
        self.facing_angle = float(angle) % 360
        self.action_animation = {
            "kind": kind,
            "item_id": item_id,
            "angle": self.facing_angle,
            "started_at": now,
            "duration": duration,
        }
        self._play_sound("tool" if kind == "tool" else "attack")

    def _draw_held_equipment(self, surface, px, py, item_id, angle=45.0):
        """Draw the equipped 16x16 item sprite rotated toward the facing direction."""
        if not item_id:
            return
        direction = int(round(float(angle) / 15.0)) % 24
        cache = getattr(self, "_held_sprite_cache", None)
        if cache is None:
            cache = self._held_sprite_cache = {}
        key = (str(item_id), direction)
        sprite = cache.get(key)
        if sprite is None:
            base = self._sprite(f"held_{item_id}")
            sprite = pygame.transform.rotate(base, -(direction * 15))
            cache[key] = sprite
        radians = math.radians(direction * 15)
        center = (
            px + TILE_SIZE // 2 + round(math.cos(radians) * 5),
            py + TILE_SIZE // 2 + round(math.sin(radians) * 5),
        )
        surface.blit(sprite, sprite.get_rect(center=center))

    def _draw_player_feedback(self, surface, me, px, py, now=None):
        """Draw the current loadout plus an expiring local action effect."""
        now = time.monotonic() if now is None else float(now)
        animation = getattr(self, "action_animation", None)
        progress = 0.0
        if animation is not None:
            duration = max(0.001, float(animation.get("duration", 0.30)))
            elapsed = max(0.0, now - float(animation.get("started_at", now)))
            if elapsed >= duration:
                self.action_animation = None
                animation = None
            else:
                progress = elapsed / duration

        item_id = me.get("weapon") or me.get("tool")
        if animation and animation.get("kind") == "tool":
            item_id = me.get("tool") or item_id
        angle = animation.get("angle") if animation else getattr(self, "facing_angle", 45.0)
        self._draw_held_equipment(surface, px, py, item_id, angle)

        if animation is None:
            return
        center = (px + TILE_SIZE // 2, py + TILE_SIZE // 2)
        radians = math.radians(float(animation.get("angle", angle)))
        dx, dy = math.cos(radians), math.sin(radians)
        if animation.get("kind") == "shoot":
            muzzle = (round(center[0] + dx * 11), round(center[1] + dy * 11))
            trail = 7 + round(5 * progress)
            end = (round(muzzle[0] + dx * trail), round(muzzle[1] + dy * trail))
            pygame.draw.line(surface, (244, 169, 74), muzzle, end, 3)
            pygame.draw.line(surface, (255, 232, 155), muzzle, end, 1)
            pygame.draw.circle(surface, (255, 241, 184), muzzle, max(1, 3 - round(progress * 2)))
            pygame.draw.circle(surface, (239, 126, 52), muzzle, 4, 1)
            return

        # A short, bright arc sweeps across the facing direction. Tool swings
        # use a cooler steel glint while swords and axes use a warm blade flash.
        sweep = -52 + 104 * min(1.0, progress * 1.35)
        color = (204, 190, 151) if animation.get("kind") == "tool" else (247, 210, 126)
        highlight = (243, 230, 190) if animation.get("kind") == "tool" else (255, 239, 184)
        for spread in (-13, 0, 13):
            theta = math.radians(float(animation.get("angle", angle)) + sweep + spread)
            vx, vy = math.cos(theta), math.sin(theta)
            start = (round(center[0] + vx * 8), round(center[1] + vy * 8))
            end = (round(center[0] + vx * 21), round(center[1] + vy * 21))
            pygame.draw.line(surface, color, start, end, 3 if spread == 0 else 2)
            if spread == 0:
                inner = (round(center[0] + vx * 10), round(center[1] + vy * 10))
                pygame.draw.line(surface, highlight, inner, end, 1)

    def _open_chat(self):
        self.chat = ""
        try:
            pygame.key.start_text_input()
        except pygame.error:
            pass

    def _close_chat(self):
        self.chat = None
        try:
            pygame.key.stop_text_input()
        except pygame.error:
            pass

    def _held_move_direction(self):
        """Return the most recently pressed movement direction, if any."""
        if not self.held_move_keys:
            return None
        last_key = next(reversed(self.held_move_keys))
        return self.held_move_keys[last_key]

    def _send_move(self, direction):
        dx, dy = direction
        self.net.send(t="move", dx=dx, dy=dy)

    def _start_held_movement(self, key, direction):
        """Move immediately, then repeat while this physical key stays down."""
        if key in self.held_move_keys:
            # Ignore OS-generated repeated KEYDOWN events for an already-held key.
            return

        previous_direction = self._held_move_direction()
        self.facing_angle = math.degrees(math.atan2(direction[1], direction[0])) % 360
        self.held_move_keys[key] = direction
        if direction != previous_direction:
            self._send_move(direction)
        self.next_move_at = time.monotonic() + MOVE_REPEAT_INTERVAL

    def handle_key_up(self, event):
        """Stop repeating the physical key that started the movement."""
        # Keep the original SDL key symbol here: KEYUP must match the exact
        # identity stored by KEYDOWN, even when the active layout is Cyrillic.
        key = event.key
        previous_direction = self._held_move_direction()
        self.held_move_keys.pop(key, None)
        current_direction = self._held_move_direction()
        if current_direction is None:
            self.next_move_at = 0.0
        elif current_direction != previous_direction:
            self.next_move_at = time.monotonic() + MOVE_REPEAT_INTERVAL

    def clear_held_movement(self):
        self.held_move_keys.clear()
        self.next_move_at = 0.0

    def update_held_movement(self, now=None):
        """Send fixed-rate movement repeats without depending on OS key repeat."""
        if (self.ui.modal or self.chat is not None or self.aim_angle is not None
                or self.pending_action is not None or self.closed):
            self.clear_held_movement()
            return
        direction = self._held_move_direction()
        if direction is None:
            return
        now = time.monotonic() if now is None else now
        if now >= self.next_move_at:
            self._send_move(direction)
            self.next_move_at = now + MOVE_REPEAT_INTERVAL

    def handle_key(self, event):
        if self.ui.modal:
            self.ui.handle_key(event)
            return
        if self.chat is not None:
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                if self.chat.strip():
                    self.net.send(t="chat", text=self.chat[:200])
                self._close_chat()
            elif event.key == pygame.K_ESCAPE:
                self._close_chat()
            elif event.key == pygame.K_BACKSPACE:
                self.chat = self.chat[:-1]
            return

        if event.key == pygame.K_ESCAPE and getattr(self.ui, "side_panel", None):
            self.ui.side_panel = None
            return

        key, char = normalize_pygame_event(event)
        lower = char.lower()
        direction = self._direction(
            event,
        )

        if self.aim_angle is not None:
            if key in (pygame.K_ESCAPE, pygame.K_q, pygame.K_x) or lower in ("q", "x"):
                self.aim_angle = None
            elif lower == "h":
                step = self._aim_rotation_step()
                self.aim_angle = (self.aim_angle - step) % 360
            elif lower == "l":
                step = self._aim_rotation_step()
                self.aim_angle = (self.aim_angle + step) % 360
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE, pygame.K_f) or lower == "f":
                self._fire()
            return

        if self.pending_action:
            if key == pygame.K_ESCAPE:
                self.pending_action = None
                return
            if direction:
                action, self.pending_action = self.pending_action, None
                dx, dy = direction
                self.net.send(t=action, dx=dx, dy=dy)
                if action == "tool":
                    me = (self.state or {}).get("me", {})
                    angle = math.degrees(math.atan2(dy, dx)) % 360
                    self._start_action_animation(
                        angle, "tool", item_id=me.get("tool"),
                    )
                return
            # Escape cancels; Q is intentionally unavailable until the
            # pending mode is cancelled so a stray key cannot close the game.
            if lower == HOTKEYS["quit"].lower():
                return
            # Other keys retain their normal shortcuts while the requested
            # direction remains pending.

        if direction:
            self._start_held_movement(event.key, direction)
        elif key == pygame.K_PERIOD or char == ".":
            self.net.send(t="wait")
        elif lower == HOTKEYS["interact"].lower():
            self.ui.open_interaction()
        elif lower == HOTKEYS["respawn"].lower():
            self.net.send(t="respawn")
        elif lower == HOTKEYS["inventory"].lower():
            self.ui.open_inventory()
        elif lower == HOTKEYS["crafting"].lower():
            self.ui.open_crafting()
        elif lower == HOTKEYS["skills"].lower():
            self.ui.open_skills()
        elif lower == HOTKEYS["livestock"].lower():
            self.ui.open_livestock()
        elif ((key == pygame.K_f or lower in ("f", "а"))
              and getattr(event, "mod", 0) & pygame.KMOD_SHIFT):
            self.cancel_auto_attack()
            self.aim_angle = self._nearest_target_angle()
            if self.aim_angle is None:
                self.aim_angle = float(getattr(self, "last_angle", 0.0)) % 360
        elif lower == HOTKEYS["journal"].lower():
            self.ui.open_journal()
        elif lower == "g":
            self.pending_action = "tool"
        elif lower == "z":
            self.pending_action = "farm"
        elif lower == "n":
            self.pending_action = "fertilize"
        elif key == pygame.K_TAB:
            self.ui.toggle_side_panel()
        elif key == pygame.K_1:
            self.ui.toggle_side_panel("stats")
        elif key == pygame.K_2:
            self.ui.toggle_side_panel("quests")
        elif key in (pygame.K_ESCAPE, pygame.K_SPACE):
            self.ui.open_pause()
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._open_chat()
        elif key == pygame.K_q or lower == HOTKEYS["quit"].lower():
            self.closed = True

    def toggle_fullscreen(self):
        """Switch display mode while preserving the last user-sized window."""
        if self.screen is not None and not self.fullscreen:
            self.window_size = self.screen.get_size()
        self.fullscreen = not self.fullscreen
        if self.screen is not None:
            self._set_display_mode(
                None if self.fullscreen else self.window_size,
            )
            self.resize_viewport(*self.screen.get_size())
        return self.fullscreen

    def resize_viewport(self, width: int, height: int):
        """Keep the server's transmitted tile window sized to the Pygame viewport."""
        visible_w = max(1, width // TILE_SIZE)
        render_h = max(1, (height - 182) // TILE_SIZE)
        server_visible_h = max(11, render_h)
        half_w = max(5, min(40, (visible_w - 1) // 2))
        half_h = max(5, min(40, (server_visible_h - 1) // 2))

        # The server clips returned rows/columns at level borders. Keep the
        # client viewport at the requested size so the HUD does not move when
        # the visible world slice becomes smaller near an edge.
        self.viewport_tiles_w = half_w * 2 + 1
        self.viewport_tiles_h = min(half_h * 2 + 1, render_h)
        self.net.send(t="resize", half_w=half_w, half_h=half_h)

    def _set_display_mode(self, window_size=None):
        """Create the display in fullscreen by default, preserving windowed mode on request."""
        if self.fullscreen:
            self.screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        else:
            size = window_size or getattr(self, "window_size", (1280, 820))
            self.screen = pygame.display.set_mode(size, pygame.RESIZABLE)
            self.window_size = self.screen.get_size()
        return self.screen

    def draw(self):
        if not self.state or not self.welcome:
            self.screen.fill(MAP_BG)
            message = self.font.render("Подключение к игровому серверу…", True, TEXT)
            self.screen.blit(message, (30, 30))
            for i, line in enumerate(self.logs[-6:]):
                self.screen.blit(self.small_font.render(line, True, MUTED),
                                 (30, 76 + i * 24))
        else:
            map_bottom = self.draw_map(self.screen, self.state)
            self.draw_hud(self.screen, map_bottom, self.state)
        if self.chat is not None:
            h = self.screen.get_height()
            pygame.draw.rect(self.screen, HUD_BG, (0, h - 40, self.screen.get_width(), 40))
            prompt = self.font.render("> " + self.chat + "▏", True, TEXT)
            self.screen.blit(prompt, (16, h - 34))
        if self.pending_action:
            hint = f"Выбери направление для {self.pending_action.upper()} · HJKL · Esc отмена"
            rendered = self.small_font.render(hint, True, ACCENT)
            self.screen.blit(rendered, (18, 8))
        if self.aim_angle is not None:
            hint = "Прицел · H/L повернуть · Enter/F выстрелить · Esc отмена"
            rendered = self.small_font.render(hint, True, ACCENT)
            self.screen.blit(rendered, (18, 8))
        self.ui.draw(self.screen)
        # Draw last so a tooltip near the map's lower edge remains above HUD.
        self._draw_hover_tooltip(self.screen, self.state or {})

    def run(self):
        pygame.init()
        self.font = pygame.font.Font(None, 28)
        self.small_font = pygame.font.Font(None, 21)
        self.tiny_font = pygame.font.Font(None, 17)
        self.bold_tiny_font = pygame.font.Font(None, 17)
        self.bold_tiny_font.set_bold(True)
        self._setup_audio()
        self._set_display_mode()
        pygame.display.set_caption("Everwild — Pixel Client")
        clock = pygame.time.Clock()
        self.resize_viewport(*self.screen.get_size())
        try:
            while not self.closed:
                self.pump()
                for event in pygame.event.get():
                    if event.type == pygame.QUIT:
                        self.closed = True
                    elif event.type == pygame.VIDEORESIZE:
                        # A resize notification must never silently turn a
                        # fullscreen display back into a decorated window.
                        self._set_display_mode(event.size)
                        self.resize_viewport(*self.screen.get_size())
                    elif event.type == pygame.MOUSEMOTION:
                        width, height = self.screen.get_size()
                        self.mouse_pos = (
                            event.pos if 0 <= event.pos[0] < width
                            and 0 <= event.pos[1] < height else None
                        )
                    elif event.type == pygame.WINDOWLEAVE:
                        self.mouse_pos = None
                    elif event.type == pygame.MOUSEBUTTONDOWN or event.type == pygame.MOUSEWHEEL:
                        self.ui.handle_mouse(event)
                    elif event.type == pygame.TEXTINPUT and self.chat is not None:
                        remaining = max(0, 200 - len(self.chat))
                        self.chat += event.text[:remaining]
                    elif event.type == pygame.KEYDOWN:
                        self.handle_key(event)
                    elif event.type == pygame.KEYUP:
                        self.handle_key_up(event)
                    elif event.type == pygame.WINDOWFOCUSLOST:
                        self.clear_held_movement()
                        self.cancel_auto_attack()
                        self.mouse_pos = None
                self.update_held_movement()
                self.update_auto_attack()
                self.draw()
                pygame.display.flip()
                clock.tick(60)
        finally:
            self.net.close()
            pygame.quit()


def main():
    parser = argparse.ArgumentParser(description="Everwild Pygame pixel client")
    parser.add_argument("host", nargs="?", default="127.0.0.1")
    parser.add_argument("port", nargs="?", type=int, default=7777)
    parser.add_argument("--name", default=None)
    parser.add_argument(
        "--windowed", action="store_true",
        help="Запустить в обычном изменяемом окне вместо полноэкранного режима",
    )
    args = parser.parse_args()
    name = args.name or input("Имя персонажа: ").strip()
    if not name:
        parser.error("Имя не может быть пустым")
    try:
        PixelGame(args.host, args.port, name, fullscreen=not args.windowed).run()
    except OSError as exc:
        sys.exit(f"Не удалось подключиться к {args.host}:{args.port}: {exc}")


if __name__ == "__main__":
    main()
