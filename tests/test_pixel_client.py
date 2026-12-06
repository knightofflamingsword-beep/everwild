"""Regression tests for the Pygame game client."""
from __future__ import annotations

import queue
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import pygame
CLIENT_DIR = Path(__file__).resolve().parents[1] / "client"
if str(CLIENT_DIR) not in sys.path:
    sys.path.insert(0, str(CLIENT_DIR))

from pixel_client import Network, PixelGame, PROTOCOL_VERSION, TILE_SIZE
from pixel_ui import PixelUI
from keymap import normalize_pygame_event, pygame_hud_controls


@pytest.mark.parametrize(
    ("raw_char", "expected_char"),
    [
        ("н", "y"), ("Н", "Y"),
        ("г", "u"), ("А", "F"), ("Ф", "A"),
        ("ё", "`"),
    ],
)


def test_pygame_key_normalization_uses_sdl_ascii_codes_without_init(
    raw_char, expected_char,
):
    event = SimpleNamespace(unicode=raw_char, key=pygame.K_UNKNOWN)

    key, char = normalize_pygame_event(event)

    assert key == ord(expected_char.lower())
    assert char == expected_char


def _welcome_game(version):
    closed = []
    inbox = queue.Queue()
    inbox.put({"t": "welcome", "version": version})
    game = object.__new__(PixelGame)
    game.welcome = None
    game.protocol_error = None
    game.closed = False
    game.logs = []
    game.state = None
    game.auto_attack = None
    game.sound_enabled = False
    game._audio_ready = False
    game._ping_sent_at = None
    game.net = SimpleNamespace(
        inbox=inbox,
        last_ping=time.monotonic(),
        send=lambda **_message: None,
        close=lambda: closed.append(True),
    )
    game.ui = SimpleNamespace(
        notify=lambda *_args: None,
        update_entity_index=lambda: None,
        on_message=lambda *_args: None,
    )
    return game, closed


def test_client_accepts_matching_protocol_version():
    game, closed = _welcome_game(PROTOCOL_VERSION)

    game.pump()

    assert game.welcome["version"] == PROTOCOL_VERSION
    assert game.protocol_error is None
    assert game.closed is False
    assert closed == []


def test_client_rejects_mismatched_protocol_version():
    game, closed = _welcome_game(PROTOCOL_VERSION + 1)

    game.pump()

    assert "Несовместимая версия протокола" in game.protocol_error
    assert game.closed is True
    assert closed == [True]


def test_network_close_shuts_down_socket_once():
    calls = []

    class FakeSocket:
        def shutdown(self, how):
            calls.append(("shutdown", how))

        def close(self):
            calls.append(("close",))

    net = object.__new__(Network)
    net.sock = FakeSocket()
    net.lock = threading.Lock()
    net.closed = False

    net.close()
    net.close()

    assert calls == [
        ("shutdown", socket.SHUT_RDWR),
        ("close",),
    ]


def test_client_game_support_modules_are_package_scoped():
    import game_support.config as client_config
    import game_support.data as client_data
    import game_support.logic as client_logic
    import game_support.mechanics as client_mechanics

    support_dir = CLIENT_DIR / "game_support"
    assert Path(client_config.__file__).parent == support_dir
    assert Path(client_data.__file__).parent == support_dir
    assert Path(client_logic.__file__).parent == support_dir
    assert Path(client_mechanics.__file__).parent == support_dir
    import config as server_config

    assert server_config is not client_config
    assert server_config.RNG is not client_config.RNG
    assert sys.modules.get("data") is not client_data
    assert sys.modules.get("logic") is not client_logic
    assert sys.modules.get("mechanics") is not client_mechanics


def test_pixel_map_decoder_preserves_coordinates_and_fog_state():
    state = {
        "level": {"w": 20, "h": 20},
        "view": {"x0": 7, "y0": 9, "rows": ["aB ", " cD"]},
    }

    _level, cells = PixelGame._map_data(state)

    assert cells == [
        (7, 9, 0, "visible"),
        (8, 9, 1, "remembered"),
        (8, 10, 2, "visible"),
        (9, 10, 3, "remembered"),
    ]


def test_main_keyboard_direction_mapping_is_vim_only():
    game = object.__new__(PixelGame)
    expected = {
        "h": (-1, 0), "j": (0, 1),
        "k": (0, -1), "l": (1, 0),
    }
    for char, direction in expected.items():
        assert game._direction(SimpleNamespace(
            key=getattr(pygame, f"K_{char}"), unicode=char,
        )) == direction

    russian = {"р": (-1, 0), "о": (0, 1), "л": (0, -1), "д": (1, 0)}
    for char, direction in russian.items():
        assert game._direction(SimpleNamespace(
            key=pygame.K_UNKNOWN, unicode=char,
        )) == direction

    for key, char in (
        (pygame.K_w, "w"), (pygame.K_a, "a"),
        (pygame.K_s, "s"), (pygame.K_d, "d"),
        (pygame.K_UP, ""), (pygame.K_DOWN, ""),
        (pygame.K_LEFT, ""), (pygame.K_RIGHT, ""),
        (pygame.K_HOME, ""), (pygame.K_END, ""),
        (pygame.K_PAGEUP, ""), (pygame.K_PAGEDOWN, ""),
    ):
        event = SimpleNamespace(key=key, unicode=char)
        assert game._direction(event) is None

    for char in "yubn":
        assert game._direction(SimpleNamespace(
            key=getattr(pygame, f"K_{char}"), unicode=char,
        )) is None


def test_crafting_direction_accepts_only_cardinal_vim_keys():
    ui = PixelUI(SimpleNamespace(state={}))
    expected = {
        "h": (-1, 0), "р": (-1, 0),
        "j": (0, 1), "о": (0, 1),
        "k": (0, -1), "л": (0, -1),
        "l": (1, 0), "д": (1, 0),
    }
    for char, direction in expected.items():
        assert ui._direction(SimpleNamespace(
            key=pygame.K_UNKNOWN, unicode=char,
        )) == direction

    for char in "yubnнгит":
        assert ui._direction(SimpleNamespace(
            key=pygame.K_UNKNOWN, unicode=char,
        )) is None


def test_pixel_q_does_not_exit_while_pending_direction_is_active():
    commands = []
    game = object.__new__(PixelGame)
    game.ui = SimpleNamespace(modal=False, side_panel=None)
    game.chat = None
    game.aim_angle = None
    game.pending_action = "tool"
    game.closed = False
    game.net = SimpleNamespace(send=lambda **message: commands.append(message))

    game.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_q, unicode="q", mod=0,
    ))

    assert game.pending_action == "tool"
    assert game.closed is False
    assert commands == []


def test_pixel_pending_action_survives_unrelated_shortcut():
    commands = []
    game = object.__new__(PixelGame)
    game.ui = SimpleNamespace(
        modal=False, side_panel=None,
        open_inventory=lambda: None, open_crafting=lambda: None,
        open_skills=lambda: None, open_livestock=lambda: None,
        open_interaction=lambda: None,
    )
    game.chat = None
    game.aim_angle = None
    game.pending_action = "tool"
    game.net = SimpleNamespace(send=lambda **message: commands.append(message))

    game.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_r, unicode="r", mod=0,
    ))

    assert commands == [{"t": "respawn"}]
    assert game.pending_action == "tool"


def test_removed_p_and_e_shortcuts_are_inert_in_both_layouts():
    commands = []
    game = object.__new__(PixelGame)
    game.ui = SimpleNamespace(modal=False, side_panel=None)
    game.chat = None
    game.aim_angle = None
    game.pending_action = None
    game.closed = False
    game.net = SimpleNamespace(send=lambda **message: commands.append(message))

    for key, char in (
        (pygame.K_p, "p"), (pygame.K_e, "e"),
        (pygame.K_UNKNOWN, "з"), (pygame.K_UNKNOWN, "у"),
    ):
        game.handle_key(SimpleNamespace(
            type=pygame.KEYDOWN, key=key, unicode=char, mod=0,
        ))

    assert commands == []
    assert game.closed is False


def test_pixel_pending_action_rejects_diagonal_keys():
    for key, char in (
        (pygame.K_y, "y"), (pygame.K_u, "u"),
        (pygame.K_b, "b"), (pygame.K_n, "n"),
        (pygame.K_UNKNOWN, "н"), (pygame.K_UNKNOWN, "г"),
        (pygame.K_UNKNOWN, "и"), (pygame.K_UNKNOWN, "т"),
    ):
        commands = []
        game = object.__new__(PixelGame)
        game.ui = SimpleNamespace(modal=False, side_panel=None)
        game.chat = None
        game.aim_angle = None
        game.pending_action = "tool"
        game.state = {"me": {"tool": "pickaxe"}}
        game.net = SimpleNamespace(send=lambda **message: commands.append(message))
        game.handle_key(SimpleNamespace(
            type=pygame.KEYDOWN, key=key, unicode=char, mod=0,
        ))
        assert commands == []
        assert game.pending_action == "tool"


def test_pixel_livestock_shortcuts_use_f_and_c_in_russian_layout():
    sent = []
    game = SimpleNamespace(
        state={},
        send_action=lambda command, **payload: sent.append((command, payload)),
    )
    ui = PixelUI(game)
    ui.open("livestock", cursor=2)

    ui._handle_modal_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_f, unicode="а", mod=0,
    ))
    ui._handle_modal_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_f, unicode="А", mod=pygame.KMOD_SHIFT,
    ))
    ui._handle_modal_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_s, unicode="с", mod=0,
    ))

    assert sent == [
        ("livestock", {"action": "feed", "index": 2}),
        ("livestock", {"action": "feed_all"}),
        ("livestock", {"action": "collect_all"}),
    ]

    ui._handle_modal_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_f, unicode="ф", mod=0,
    ))
    assert len(sent) == 3


def test_pixel_modal_close_shortcut_works_in_russian_layout():
    ui = PixelUI(SimpleNamespace(state={}, send_action=lambda *_args, **_kwargs: None))
    ui.open_inventory()

    ui._handle_modal_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_i, unicode="ш", mod=0,
    ))

    assert ui.modal is None


def test_pixel_hud_hints_are_generated_from_current_hotkey_table():
    first, second = pygame_hud_controls()

    assert "HJKL" in first
    assert "WASD" not in first + second
    assert "P/E" not in first + second
    assert "HJKL" in second
    assert "YUBN" not in first + second
    assert "Shift+F" in first
    assert "V:" not in first + second
    assert "Tab/1/2" in second
    assert "O:" in second


def test_crafting_status_checks_server_snapshot_inventory_and_station_range():
    state = {
        "me": {
            "x": 10, "y": 10,
            "inventory": [["wood", 3]],
            "gold": 0,
        },
        "level": {
            "structures": [{"type": "workbench", "x": 11, "y": 10}],
        },
    }
    ui = PixelUI(SimpleNamespace(state=state))

    status, allowed = ui._recipe_status(
        {"station": "workbench", "ingredients": {"wood": 2}}
    )

    assert allowed is True
    assert status == "Можно изготовить"


def test_crafting_status_rejects_missing_station_or_materials():
    state = {
        "me": {"x": 10, "y": 10, "inventory": [], "gold": 0},
        "level": {"structures": []},
    }
    ui = PixelUI(SimpleNamespace(state=state))

    station_status, station_allowed = ui._recipe_status(
        {"station": "forge", "ingredients": {"iron_ore": 3}}
    )
    material_status, material_allowed = ui._recipe_status(
        {"station": None, "ingredients": {"iron_ore": 3}}
    )

    assert station_allowed is False
    assert station_status.startswith("Нужна станция:")
    assert material_allowed is False
    assert material_status.startswith("Не хватает:")



def test_trade_b_and_x_shortcuts_open_shop_and_sell_screens():
    class DummyGame:
        state = {"me": {"inventory": [], "gold": 0}}

        def __init__(self):
            self.actions = []

        def send_action(self, kind, **payload):
            self.actions.append((kind, payload))

    game = DummyGame()
    ui = PixelUI(game)
    ui.push("trade", name="Торговец")

    for key, char in (
        (pygame.K_w, "w"), (pygame.K_a, "a"),
        (pygame.K_s, "s"), (pygame.K_d, "d"),
    ):
        ui.handle_key(SimpleNamespace(
            type=pygame.KEYDOWN, key=key, unicode=char, mod=0,
        ))
        assert ui.modal["kind"] == "trade"

    ui.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_x, unicode="x", mod=0,
    ))
    assert ui.modal["kind"] == "sell"

    ui.close()
    ui.push("trade", name="Торговец")
    ui.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_b, unicode="b", mod=0,
    ))
    assert ui.modal["kind"] == "shop"


def test_original_modal_close_shortcuts_are_preserved():
    game = SimpleNamespace(state=None, send_action=lambda *args, **kwargs: None)
    ui = PixelUI(game)
    event = lambda key, char: SimpleNamespace(
        type=pygame.KEYDOWN, key=key, unicode=char, mod=0,
    )

    for kind, key, char in (
        ("inventory", pygame.K_i, "i"),
        ("crafting", pygame.K_c, "c"),
        ("skills", pygame.K_b, "b"),
    ):
        ui.open(kind)
        ui.handle_key(event(key, char))
        assert ui.modal is None


def test_elder_dialogue_can_open_and_return_from_village_overview():
    class DummyGame:
        state = {"me": {"inventory": [], "gold": 0}}

        def __init__(self):
            self.actions = []

        def send_action(self, kind, **payload):
            self.actions.append((kind, payload))

    game = DummyGame()
    ui = PixelUI(game)
    ui.push("dialogue", event={"dialogue_id": "elder", "choices": []})
    ui.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_v, unicode="v", mod=0,
    ))

    assert ui.modal["kind"] == "village"
    assert game.actions == [("village", {})]
    ui.close()
    assert ui.modal["kind"] == "dialogue"



def test_entity_sprite_key_uses_server_role_and_entity_metadata():
    from pixel_assets import entity_sprite_key

    assert entity_sprite_key({"ch": "v"}) == "npc_resident"
    assert entity_sprite_key({"ch": "f"}) == "npc_farmer"
    assert entity_sprite_key({"ch": "v", "job": "guard"}) == "npc_guard"
    assert entity_sprite_key({"ch": "v", "job": "crop_farmer"}) == "npc_farmer"
    assert entity_sprite_key({"ch": "v", "elder": True}) == "npc_elder"
    assert entity_sprite_key({"ch": "v", "caravan_active": True}) == "entity_caravan"
    assert entity_sprite_key({"ch": "c"}) == "entity_c"
    assert entity_sprite_key({"ch": "G"}) == "entity_G"


def test_character_and_creature_sprites_have_distinct_pixel_art():
    from pixel_assets import make_sprite

    variants = [
        "player", "npc_resident", "npc_farmer", "npc_herder",
        "npc_trader", "npc_guard", "npc_elder",
        "entity_r", "entity_g", "entity_b", "entity_w",
        "entity_c", "entity_o", "entity_h", "entity_k",
        "entity_d", "entity_e", "entity_p", "entity_z",
        "entity_s", "entity_G", "entity_C", "entity_caravan",
    ]
    rendered = [pygame.image.tostring(make_sprite(key), "RGBA")
                for key in variants]

    assert len(set(rendered)) == len(variants)
    assert all(make_sprite(key).get_size() == (16, 16) for key in variants)
    assert all(make_sprite(key).get_bounding_rect().width > 0 for key in variants)



def _aim_test_state(weapon, entities):
    return {
        "level": {"w": 12, "h": 5},
        "me": {"x": 1, "y": 2, "weapon": weapon},
        "view": {
            "x0": 0, "y0": 0,
            "rows": ["a" * 12 for _ in range(5)],
        },
        "entities": entities,
    }


def test_ranged_aim_preview_stops_at_the_first_entity():
    game = object.__new__(PixelGame)
    game.state = _aim_test_state("bow", [
        {"x": 4, "y": 2, "ch": "g", "kind": "enemy",
         "att": "hostile", "hp": 8},
        {"x": 6, "y": 2, "ch": "g", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ])
    game.aim_angle = 0

    cells, target, ranged = game._aim_preview()

    assert ranged is True
    assert (target.x, target.y) == (4, 2)
    assert cells == {(2, 2), (3, 2), (4, 2)}
    assert (5, 2) not in cells


def test_auto_aim_uses_original_game_geometry_and_weapon_snapping():
    game = object.__new__(PixelGame)
    game.state = _aim_test_state("sword", [
        {"x": 2, "y": 1, "ch": "g", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ])
    game.last_angle = 0.0

    assert game._nearest_target_angle() == 315.0


def _aim_input_game(state):
    class DummyNetwork:
        def __init__(self):
            self.commands = []

        def send(self, **message):
            self.commands.append(message)

    game = object.__new__(PixelGame)
    game.state = state
    game.last_angle = 0.0
    game.aim_angle = None
    game.pending_action = None
    game.chat = None
    game.auto_attack = None
    game.name = "TestPlayer"
    game.request_seq = 0
    game.closed = False
    game.held_move_keys = {}
    game.next_move_at = 0.0
    game.ui = SimpleNamespace(modal=None)
    game.net = DummyNetwork()
    return game


def test_auto_attack_acquires_the_nearest_hostile_without_a_keypress():
    state = _aim_test_state("sword", [
        {"id": "enemy:g:Training Goblin:2:1",
         "x": 2, "y": 1, "ch": "g", "name": "Training Goblin",
         "kind": "enemy", "att": "hostile", "hp": 8},
    ])
    game = _aim_input_game(state)

    game.update_auto_attack(now=10.0)

    assert game.aim_angle is None
    assert game.auto_attack["target_id"] == "enemy:g:Training Goblin:2:1"
    assert game.net.commands == [{
        "t": "attack", "angle": 315.0,
        "target_id": "enemy:g:Training Goblin:2:1",
        "req_id": "TestPlayer:1",
    }]


@pytest.mark.parametrize(
    "entities",
    [
        [],
        [{"x": 5, "y": 2, "ch": "g", "kind": "enemy",
          "att": "hostile", "hp": 8}],  # outside sword reach
        [{"x": 2, "y": 1, "ch": "g", "kind": "enemy",
          "att": "neutral", "hp": 8}],  # nearby, but not hostile
        [{"x": 2, "y": 1, "ch": "l", "kind": "livestock",
          "att": "hostile", "hp": 8}],  # livestock is never an auto-attack target
        [{"x": 2, "y": 1, "ch": "g", "kind": "enemy",
          "att": "hostile", "owner": "player", "hp": 8}],
    ],
)


def test_auto_attack_waits_when_there_is_no_attackable_enemy(entities):
    game = _aim_input_game(_aim_test_state("sword", entities))

    game.update_auto_attack(now=10.0)

    assert game.auto_attack is None
    assert game.net.commands == []


def test_auto_attack_does_not_target_an_enemy_blocked_by_terrain():
    state = _aim_test_state("bow", [
        {"x": 4, "y": 2, "ch": "g", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ])
    rows = list(state["view"]["rows"])
    row = list(rows[2])
    row[3] = "b"  # Tree blocks line of sight to the enemy.
    rows[2] = "".join(row)
    state["view"]["rows"] = rows
    game = _aim_input_game(state)

    game.update_auto_attack(now=10.0)

    assert game.auto_attack is None
    assert game.net.commands == []


def test_auto_attack_retargets_another_hostile_when_the_current_target_dies():
    state = _aim_test_state("sword", [
        {"id": "enemy:g:TargetA:2:1", "x": 2, "y": 1,
         "ch": "g", "name": "TargetA", "kind": "enemy",
         "att": "hostile", "hp": 8},
        {"id": "enemy:g:TargetB:2:3", "x": 2, "y": 3,
         "ch": "g", "name": "TargetB", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ])
    game = _aim_input_game(state)
    game.update_auto_attack(now=10.0)
    assert game.auto_attack["target_id"] == "enemy:g:TargetA:2:1"

    game.auto_attack["pending_req_id"] = None
    game.state = {**state, "entities": [state["entities"][1]]}
    game._targeting_source = None
    game.update_auto_attack(now=10.6)

    assert game.auto_attack["target_id"] == "enemy:g:TargetB:2:3"
    assert len(game.net.commands) == 2


def test_auto_attack_pauses_during_manual_aim_and_resumes_afterward():
    state = _aim_test_state("bow", [
        {"id": "enemy:g:TargetA:4:2", "x": 4, "y": 2,
         "ch": "g", "name": "TargetA", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ])
    game = _aim_input_game(state)
    game.aim_angle = 90.0

    game.update_auto_attack(now=10.0)
    assert game.auto_attack is None
    assert game.net.commands == []

    game.aim_angle = None
    game.update_auto_attack(now=10.1)
    assert game.auto_attack["target_id"] == "enemy:g:TargetA:4:2"
    assert len(game.net.commands) == 1



def test_auto_attack_backs_off_after_non_cooldown_server_rejection():
    game = _aim_input_game(_aim_test_state("sword", [
        {"id": "enemy:g:TargetA:2:1", "x": 2, "y": 1,
         "ch": "g", "name": "TargetA", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ]))
    game.update_auto_attack(now=50.0)
    pending = game.auto_attack["pending_req_id"]

    game._handle_auto_attack_error({
        "req_id": pending, "code": "invalid_target", "text": "invalid target",
    })
    assert game.auto_attack is None

    retry_at = game.auto_attack_retry_at
    game.update_auto_attack(now=retry_at - 0.01)
    assert len(game.net.commands) == 1

    game.update_auto_attack(now=retry_at + 0.01)
    assert len(game.net.commands) == 2


def test_enemy_health_bar_visibility_matches_original_and_selected_target():
    healthy = {"x": 4, "y": 2, "ch": "g", "kind": "enemy",
               "hp": 8, "maxhp": 8}
    damaged = {**healthy, "hp": 3}
    boss = {"x": 4, "y": 2, "ch": "G", "kind": "enemy",
            "hp": 35, "maxhp": 35}
    chest = {"x": 4, "y": 2, "ch": "C", "kind": "chest",
             "hp": 1, "maxhp": 1}

    assert PixelGame._should_draw_entity_hp(healthy) is False
    assert PixelGame._should_draw_entity_hp(
        healthy, SimpleNamespace(x=4, y=2)
    ) is True
    assert PixelGame._should_draw_entity_hp(damaged) is True
    assert PixelGame._should_draw_entity_hp(boss) is True
    assert PixelGame._should_draw_entity_hp(chest) is False



def test_ranged_aim_preview_stops_before_opaque_tiles():
    game = object.__new__(PixelGame)
    state = _aim_test_state("bow", [
        {"x": 4, "y": 2, "ch": "g", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ])
    rows = list(state["view"]["rows"])
    row = list(rows[2])
    row[3] = "b"  # tile id 1: tree, opaque to the original targeting code
    rows[2] = "".join(row)
    state["view"]["rows"] = rows
    game.state = state
    game.aim_angle = 0

    cells, target, ranged = game._aim_preview()

    assert ranged is True
    assert target is None
    assert cells == {(2, 2)}



def test_draw_world_overlays_unpacks_original_two_value_aim_preview():
    game = object.__new__(PixelGame)
    game.state = _aim_test_state("bow", [
        {"x": 4, "y": 2, "ch": "g", "kind": "enemy",
         "att": "hostile", "hp": 8, "maxhp": 8},
    ])
    game.aim_angle = 0
    game.pending_action = None
    surface = pygame.Surface((12 * 28, 5 * 28))

    # This exercises the actual map rendering path, not only _aim_preview().
    # The original logic helper returns exactly (affected_cells, target).
    game._draw_world_overlays(
        surface, game.state,
        x0=0, y0=0, offset_x=0, offset_y=0,
        view_w=12, view_h=5,
    )



def test_weapon_radius_is_hidden_normally_and_visible_during_manual_aim(monkeypatch):
    import pixel_client

    game = object.__new__(PixelGame)
    game.state = _aim_test_state("bow", [])
    game.aim_angle = None
    game.pending_action = None
    surface = pygame.Surface((12 * 28, 5 * 28))
    ring_calls = []
    monkeypatch.setattr(
        pixel_client, "game_reach_ring",
        lambda _state: ring_calls.append(True) or {(2, 2)},
    )

    game._draw_world_overlays(
        surface, game.state,
        x0=0, y0=0, offset_x=0, offset_y=0,
        view_w=12, view_h=5,
    )
    assert ring_calls == []

    game.aim_angle = 0
    game._draw_world_overlays(
        surface, game.state,
        x0=0, y0=0, offset_x=0, offset_y=0,
        view_w=12, view_h=5,
    )
    assert ring_calls == [True]


def test_v_no_longer_toggles_or_displays_the_weapon_radius():
    game = _aim_input_game(_aim_test_state("bow", []))

    game.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_v, unicode="v", mod=0,
    ))

    assert not hasattr(game, "show_range")
    assert game.aim_angle is None
    assert game.net.commands == []



@pytest.mark.parametrize(
    ("fullscreen", "window_size", "expected_size", "expected_flags"),
    [
        (True, (900, 700), (0, 0), pygame.FULLSCREEN),
        (False, (900, 700), (900, 700), pygame.RESIZABLE),
    ],
)


def test_display_mode_keeps_fullscreen_as_the_default(
    monkeypatch, fullscreen, window_size, expected_size, expected_flags,
):
    game = object.__new__(PixelGame)
    game.fullscreen = fullscreen
    expected_surface = pygame.Surface(window_size)
    calls = []

    def fake_set_mode(size, flags):
        calls.append((size, flags))
        return expected_surface

    monkeypatch.setattr(pygame.display, "set_mode", fake_set_mode)

    assert game._set_display_mode(window_size) is expected_surface
    assert game.screen is expected_surface
    assert calls == [(expected_size, expected_flags)]
    if not fullscreen:
        assert game.window_size == window_size



def _held_movement_game():
    class DummyNetwork:
        def __init__(self):
            self.commands = []

        def send(self, **message):
            self.commands.append(message)

    game = object.__new__(PixelGame)
    game.held_move_keys = {}
    game.next_move_at = 0.0
    game.net = DummyNetwork()
    game.ui = SimpleNamespace(modal=None)
    game.chat = None
    game.aim_angle = None
    game.pending_action = None
    game.closed = False
    return game


@pytest.mark.parametrize(
    ("key", "char", "direction"),
    [
        (pygame.K_h, "h", (-1, 0)),
        (pygame.K_j, "j", (0, 1)),
        (pygame.K_k, "k", (0, -1)),
        (pygame.K_l, "l", (1, 0)),
    ],
)


def test_shift_hjkl_no_longer_sends_directional_attack(key, char, direction):
    game = _held_movement_game()

    game.handle_key(SimpleNamespace(
        key=key, unicode=char.upper(), mod=pygame.KMOD_SHIFT,
    ))

    dx, dy = direction
    assert game.net.commands == [{"t": "move", "dx": dx, "dy": dy}]
    assert all(command["t"] != "attack" for command in game.net.commands)


def test_hjk_movement_repeats_while_key_is_held_and_stops_on_release():
    game = _held_movement_game()
    event = SimpleNamespace(
        key=pygame.K_h, unicode="h", mod=0,
    )

    game.handle_key(event)
    assert game.net.commands == [{"t": "move", "dx": -1, "dy": 0}]

    next_move = game.next_move_at
    game.handle_key(event)  # OS key-repeat must not send a duplicate move.
    game.update_held_movement(now=next_move - 0.001)
    assert len(game.net.commands) == 1

    game.update_held_movement(now=next_move)
    assert game.net.commands[-1] == {"t": "move", "dx": -1, "dy": 0}
    assert len(game.net.commands) == 2

    game.handle_key_up(SimpleNamespace(key=pygame.K_h))
    game.update_held_movement(now=next_move + 1.0)
    assert len(game.net.commands) == 2
    assert game.held_move_keys == {}


def test_russian_layout_held_movement_releases_same_sdl_key_that_started_it():
    game = _held_movement_game()
    # Pygame reports the layout's logical key symbol (L) while unicode
    # identifies the physical K key under the Russian layout.
    game.handle_key(SimpleNamespace(
        key=pygame.K_l, unicode="л", mod=0,
    ))

    assert game.net.commands == [{"t": "move", "dx": 0, "dy": -1}]
    assert game.held_move_keys == {pygame.K_l: (0, -1)}

    game.handle_key_up(SimpleNamespace(key=pygame.K_l, unicode=""))
    assert game.held_move_keys == {}
    game.update_held_movement(now=game.next_move_at + 1.0)
    assert len(game.net.commands) == 1


def test_held_movement_uses_latest_direction_and_restores_previous_on_keyup():
    game = _held_movement_game()
    game.handle_key(SimpleNamespace(
        key=pygame.K_h, unicode="h", mod=0,
    ))
    game.handle_key(SimpleNamespace(
        key=pygame.K_k, unicode="k", mod=0,
    ))

    assert game.net.commands == [
        {"t": "move", "dx": -1, "dy": 0},
        {"t": "move", "dx": 0, "dy": -1},
    ]

    game.handle_key_up(SimpleNamespace(key=pygame.K_k))
    next_move = game.next_move_at
    game.update_held_movement(now=next_move)
    assert game.net.commands[-1] == {"t": "move", "dx": -1, "dy": 0}


def test_held_movement_clears_when_modal_or_focus_blocks_game_input():
    game = _held_movement_game()
    game.handle_key(SimpleNamespace(
        key=pygame.K_l, unicode="l", mod=0,
    ))
    game.ui.modal = {"kind": "inventory"}

    game.update_held_movement(now=game.next_move_at + 1.0)

    assert len(game.net.commands) == 1
    assert game.held_move_keys == {}
    assert game.next_move_at == 0.0

    game.ui.modal = None
    game.handle_key(SimpleNamespace(
        key=pygame.K_j, unicode="j", mod=0,
    ))
    game.clear_held_movement()  # Also used for WINDOWFOCUSLOST.
    game.update_held_movement(now=game.next_move_at + 1.0)
    assert len(game.net.commands) == 2
    assert game.held_move_keys == {}



def test_walk_animation_activates_on_position_change_then_returns_to_idle():
    game = object.__new__(PixelGame)
    game._movement_tracks = {}

    # Initial snapshots and unchanged positions do not animate.
    assert game._movement_frame(("entity", "wolf"), 4, 5, now=1.00) == 0
    assert game._movement_frame(("entity", "wolf"), 4, 5, now=1.15) == 0

    # A changed server position starts a short two-frame walk cycle.
    assert game._movement_frame(("entity", "wolf"), 5, 5, now=2.00) == 0
    assert game._movement_frame(("entity", "wolf"), 5, 5, now=2.13) == 1
    assert game._movement_frame(("entity", "wolf"), 5, 5, now=2.25) == 0

    # Once the movement window expires, the sprite stays in its idle pose.
    assert game._movement_frame(("entity", "wolf"), 5, 5, now=2.40) == 0


def test_walk_sprite_frames_are_distinct_and_keep_pixel_art_dimensions():
    from pixel_assets import make_sprite

    idle = make_sprite("player", frame=0)
    walking = make_sprite("player", frame=1)

    assert idle.get_size() == walking.get_size() == (16, 16)
    assert pygame.image.tostring(idle, "RGBA") != pygame.image.tostring(
        walking, "RGBA"
    )




def test_held_equipment_sprites_cover_weapons_and_tools_with_pixel_art():
    from pixel_assets import make_sprite

    item_ids = (
        "sword", "king_blade", "spear", "axe", "hammer",
        "bow", "crossbow", "stone_weapon",
        "pickaxe", "hatchet", "shovel", "rake",
    )
    sprites = [make_sprite(f"held_{item_id}") for item_id in item_ids]

    assert all(sprite.get_size() == (16, 16) for sprite in sprites)
    assert all(sprite.get_bounding_rect().width > 0 for sprite in sprites)
    assert pygame.image.tostring(sprites[0], "RGBA") != pygame.image.tostring(
        sprites[5], "RGBA"
    )
    assert pygame.image.tostring(sprites[8], "RGBA") != pygame.image.tostring(
        sprites[10], "RGBA"
    )


def test_automatic_melee_and_ranged_attacks_start_matching_animations():
    melee = _aim_input_game(_aim_test_state("sword", [
        {"x": 2, "y": 1, "ch": "g", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ]))
    melee.update_auto_attack(now=1.0)

    assert melee.action_animation["kind"] == "melee"
    assert melee.action_animation["item_id"] == "sword"
    assert melee.facing_angle == 315.0

    ranged = _aim_input_game(_aim_test_state("bow", [
        {"x": 4, "y": 2, "ch": "g", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ]))
    ranged.update_auto_attack(now=1.0)

    assert ranged.action_animation["kind"] == "shoot"
    assert ranged.action_animation["item_id"] == "bow"
    assert ranged.facing_angle == 0.0


def test_tool_direction_starts_a_tool_swing_and_faces_the_target():
    state = _aim_test_state("sword", [])
    state["me"]["tool"] = "pickaxe"
    game = _aim_input_game(state)
    game.pending_action = "tool"

    game.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_l, unicode="l", mod=0,
    ))

    assert game.net.commands == [{"t": "tool", "dx": 1, "dy": 0}]
    assert game.action_animation["kind"] == "tool"
    assert game.action_animation["item_id"] == "pickaxe"
    assert game.facing_angle == 0.0


def test_player_feedback_draws_equipment_and_expires_action_animation():
    game = object.__new__(PixelGame)
    game.sprites = {}
    game._held_sprite_cache = {}
    game.facing_angle = 90.0
    game.action_animation = {
        "kind": "tool", "item_id": "pickaxe", "angle": 90.0,
        "started_at": 1.0, "duration": 0.32,
    }
    surface = pygame.Surface((80, 80), pygame.SRCALPHA)

    game._draw_player_feedback(
        surface, {"weapon": "sword", "tool": "pickaxe"},
        20, 20, now=1.10,
    )
    assert surface.get_bounding_rect().width > 0

    game._draw_player_feedback(
        surface, {"weapon": "sword", "tool": "pickaxe"},
        20, 20, now=1.50,
    )
    assert game.action_animation is None



def test_auto_attack_repeats_after_server_ack_and_keeps_the_locked_target():
    state = _aim_test_state("sword", [
        {"id": "enemy:g:TargetA:2:1", "x": 2, "y": 1,
         "ch": "g", "name": "TargetA", "kind": "enemy",
         "att": "hostile", "hp": 8},
        {"id": "enemy:g:TargetB:4:2", "x": 4, "y": 2,
         "ch": "g", "name": "TargetB", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ])
    game = _aim_input_game(state)

    assert game._start_auto_attack(now=10.0) is True
    assert game.net.commands[0]["angle"] == 315.0
    assert game.auto_attack["target_id"] == "enemy:g:TargetA:2:1"

    # No second command before the server cooldown window.
    game.auto_attack["pending_req_id"] = None  # simulate server ACK
    game.update_auto_attack(now=10.49)
    assert len(game.net.commands) == 1

    # The lock survives a moving target and adjusts the angle, but never
    # jumps to the nearer/other hostile.
    moved_state = {
        **state,
        "entities": [
            {**state["entities"][0], "x": 2, "y": 2, "hp": 5},
            state["entities"][1],
        ],
    }
    game.state = moved_state
    game._targeting_source = None
    game.update_auto_attack(now=10.51)
    assert len(game.net.commands) == 2
    assert game.net.commands[-1]["angle"] == 0.0
    assert game.auto_attack["target_id"] == "enemy:g:TargetA:2:1"


def test_auto_attack_stops_when_locked_target_dies_or_disappears():
    state = _aim_test_state("sword", [
        {"id": "enemy:g:TargetA:2:1", "x": 2, "y": 1,
         "ch": "g", "name": "TargetA", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ])
    game = _aim_input_game(state)
    assert game._start_auto_attack(now=20.0) is True
    game.auto_attack["pending_req_id"] = None

    game.state = {**state, "entities": []}
    game._targeting_source = None
    game.update_auto_attack(now=20.6)

    assert game.auto_attack is None
    assert len(game.net.commands) == 1


def test_auto_attack_never_switches_to_another_enemy_when_locked_target_is_blocked():
    state = _aim_test_state("bow", [
        {"id": "enemy:g:TargetA:4:2", "x": 4, "y": 2,
         "ch": "g", "name": "TargetA", "kind": "enemy",
         "att": "hostile", "hp": 8},
        {"id": "enemy:g:TargetB:6:2", "x": 6, "y": 2,
         "ch": "g", "name": "TargetB", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ])
    game = _aim_input_game(state)
    assert game._start_auto_attack(now=30.0) is True
    game.auto_attack["pending_req_id"] = None

    rows = list(state["view"]["rows"])
    row = list(rows[2])
    row[3] = "b"  # Tree blocks the locked target and everything behind it.
    rows[2] = "".join(row)
    game.state = {**state, "view": {**state["view"], "rows": rows}}
    game._targeting_source = None
    game.update_auto_attack(now=30.6)

    assert game.auto_attack is None
    assert len(game.net.commands) == 1


def test_plain_f_does_not_toggle_auto_combat_and_movement_does_not_cancel_it():
    state = _aim_test_state("sword", [
        {"id": "enemy:g:TargetA:2:1", "x": 2, "y": 1,
         "ch": "g", "name": "TargetA", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ])
    game = _aim_input_game(state)

    game.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_f, unicode="f", mod=0,
    ))
    assert game.auto_attack is None
    assert game.net.commands == []

    game.update_auto_attack(now=50.0)
    assert game.auto_attack is not None

    game.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_f, unicode="f", mod=0,
    ))
    assert game.auto_attack is not None

    game._start_held_movement(pygame.K_l, (1, 0))
    assert game.auto_attack is not None


def test_auto_attack_waits_for_ack_and_respects_server_cooldown_response():
    state = _aim_test_state("sword", [
        {"id": "enemy:g:TargetA:2:1", "x": 2, "y": 1,
         "ch": "g", "name": "TargetA", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ])
    game = _aim_input_game(state)
    assert game._start_auto_attack(now=40.0) is True
    original_count = len(game.net.commands)
    pending = game.auto_attack["pending_req_id"]

    game.update_auto_attack(now=41.0)
    assert len(game.net.commands) == original_count

    suppressed = game._handle_auto_attack_error({
        "req_id": pending, "code": "cooldown", "retry_after": 0.2,
        "text": "cooldown",
    })
    assert suppressed is True
    assert game.auto_attack["pending_req_id"] is None
    assert game.auto_attack["next_attack_at"] >= time.monotonic() + 0.19


def test_camera_eases_world_scroll_for_single_tile_movement():
    game = object.__new__(PixelGame)
    tile = 28
    map_w, map_h = 40 * tile, 24 * tile

    start_x, start_y = game._camera_position(10, 10, map_w, map_h, now=1.0)
    target_x = (11 + 0.5) * tile - map_w / 2
    target_y = (10 + 0.5) * tile - map_h / 2

    mid_x, mid_y = game._camera_position(11, 10, map_w, map_h, now=1.05)
    later_x, later_y = game._camera_position(11, 10, map_w, map_h, now=1.15)

    assert start_x < mid_x < later_x < target_x
    assert mid_y == later_y == start_y == target_y


def test_camera_snaps_after_large_discontinuity_and_resets_on_viewport_resize():
    game = object.__new__(PixelGame)
    tile = 28
    map_w, map_h = 40 * tile, 24 * tile

    game._camera_position(10, 10, map_w, map_h, now=1.0)
    teleported_x, teleported_y = game._camera_position(
        20, 10, map_w, map_h, now=1.05,
    )
    expected_x = (20 + 0.5) * tile - map_w / 2
    expected_y = (10 + 0.5) * tile - map_h / 2
    assert (teleported_x, teleported_y) == (expected_x, expected_y)

    resized_x, resized_y = game._camera_position(
        20, 10, map_w - tile, map_h, now=1.10,
    )
    assert resized_x == (20 + 0.5) * tile - (map_w - tile) / 2
    assert resized_y == expected_y



def test_camera_clamps_smoothly_at_world_edges():
    game = object.__new__(PixelGame)
    tile = 28
    map_w, map_h = 20 * tile, 12 * tile
    world_w, world_h = 60, 40

    # Start near the boundary without crossing the intentional camera snap threshold.
    game._camera_position(
        11, 7, map_w, map_h, now=1.0,
        world_w=world_w, world_h=world_h,
    )
    near_edge_x, near_edge_y = game._camera_position(
        0, 0, map_w, map_h, now=1.1,
        world_w=world_w, world_h=world_h,
    )
    assert near_edge_x > 0
    assert near_edge_y > 0

    # After enough time, camera reaches the boundary but never crosses it.
    edge_x, edge_y = game._camera_position(
        0, 0, map_w, map_h, now=3.0,
        world_w=world_w, world_h=world_h,
    )
    assert abs(edge_x) < 0.01
    assert abs(edge_y) < 0.01

    # Moving along the boundary moves the player within the viewport;
    # the camera remains clamped and does not expose out-of-world space.
    still_x, still_y = game._camera_position(
        1, 1, map_w, map_h, now=3.2,
        world_w=world_w, world_h=world_h,
    )
    assert 0.0 <= still_x <= edge_x
    assert 0.0 <= still_y <= edge_y
    assert still_x < 0.01
    assert still_y < 0.01


def test_camera_centers_levels_smaller_than_viewport():
    game = object.__new__(PixelGame)
    tile = 28
    map_w, map_h = 40 * tile, 24 * tile
    world_w, world_h = 12, 8

    camera_x, camera_y = game._camera_position(
        5, 4, map_w, map_h, now=1.0,
        world_w=world_w, world_h=world_h,
    )

    assert camera_x == (world_w * tile - map_w) / 2
    assert camera_y == (world_h * tile - map_h) / 2



def test_resize_viewport_remembers_requested_tile_dimensions():
    class DummyNetwork:
        def __init__(self):
            self.messages = []

        def send(self, **message):
            self.messages.append(message)

    game = object.__new__(PixelGame)
    game.net = DummyNetwork()

    game.resize_viewport(1280, 720)

    assert game.viewport_tiles_w == 45
    assert game.viewport_tiles_h == 19
    assert game.net.messages == [{
        "t": "resize", "half_w": 22, "half_h": 9,
    }]


def test_draw_map_keeps_bottom_anchor_fixed_when_server_view_shrinks_at_edges():
    game = object.__new__(PixelGame)
    game.viewport_tiles_w = 45
    game.viewport_tiles_h = 19
    tile_surface = pygame.Surface((28, 28))
    game._sprite = lambda *args, **kwargs: tile_surface
    game._movement_frame = lambda *args, **kwargs: 0
    game._draw_entity_health_bars = lambda *args, **kwargs: None
    game._draw_world_overlays = lambda *args, **kwargs: None

    def state(y0, row_count, player_y):
        return {
            "level": {"w": 80, "h": 40, "structures": []},
            "view": {
                "x0": 0,
                "y0": y0,
                "rows": ["a" * 45 for _ in range(row_count)],
            },
            "me": {"x": 20, "y": player_y},
            "entities": [],
            "players": [],
            "crops": [],
            "day": {"phase": "day"},
        }

    surface = pygame.Surface((1280, 720))
    full_view_bottom = game.draw_map(surface, state(8, 19, 12))
    clipped_view_bottom = game.draw_map(surface, state(0, 10, 4))

    expected_bottom = 12 + 19 * 28
    assert full_view_bottom == expected_bottom
    assert clipped_view_bottom == expected_bottom



def test_terrain_tiles_have_coherent_variants_and_animated_water():
    from pixel_assets import make_sprite

    grass = [
        pygame.image.tostring(make_sprite("grass", variant=index), "RGBA")
        for index in range(4)
    ]
    assert len(set(grass)) == 4

    water_still = make_sprite("water", frame=0, variant=0)
    water_ripple = make_sprite("water", frame=1, variant=0)
    assert pygame.image.tostring(water_still, "RGBA") != pygame.image.tostring(
        water_ripple, "RGBA"
    )
    assert all(sprite.get_size() == (16, 16) for sprite in (
        make_sprite("grass", variant=0),
        make_sprite("tree", variant=1),
        make_sprite("rock", variant=2),
        water_still,
        water_ripple,
    ))


def test_pixel_game_sprite_cache_keeps_terrain_variants_separate():
    game = object.__new__(PixelGame)
    game.sprites = {}

    meadow_a = game._sprite("grass", variant=0)
    meadow_b = game._sprite("grass", variant=1)

    assert meadow_a is not meadow_b
    assert pygame.image.tostring(meadow_a, "RGBA") != pygame.image.tostring(
        meadow_b, "RGBA"
    )
    assert len(game.sprites) == 2



def test_cave_and_dungeon_surfaces_are_stone_not_grass():
    from pixel_assets import make_sprite

    sprites = [
        make_sprite("cave_floor", variant=0),
        make_sprite("dungeon_floor", variant=1),
        make_sprite("mountain_rock_15", variant=2),
        make_sprite("dungeon_wall_15", variant=3),
    ]
    assert all(sprite.get_size() == (16, 16) for sprite in sprites)

    for sprite in sprites:
        red, green, blue, _alpha = sprite.get_at((0, 0))
        # These surfaces must never inherit the grassy green underlay.
        assert not (green > red * 1.15 and green > blue * 1.12)

    assert pygame.image.tostring(sprites[0], "RGBA") != pygame.image.tostring(
        sprites[1], "RGBA"
    )
    assert pygame.image.tostring(sprites[2], "RGBA") != pygame.image.tostring(
        sprites[3], "RGBA"
    )


def test_connected_rock_walls_and_house_walls_have_directional_variants():
    from pixel_assets import make_sprite

    mountain_open = make_sprite("mountain_rock_0", variant=1)
    mountain_connected = make_sprite("mountain_rock_15", variant=1)
    cave_open = make_sprite("dungeon_wall_0", variant=1)
    cave_connected = make_sprite("dungeon_wall_15", variant=1)
    assert pygame.image.tostring(mountain_open, "RGBA") != pygame.image.tostring(
        mountain_connected, "RGBA"
    )
    assert pygame.image.tostring(cave_open, "RGBA") != pygame.image.tostring(
        cave_connected, "RGBA"
    )

    horizontal = make_sprite("house_wall_10", variant=0)
    vertical = make_sprite("house_wall_5", variant=0)
    corner = make_sprite("house_wall_6", variant=0)
    assert len({
        pygame.image.tostring(sprite, "RGBA")
        for sprite in (horizontal, vertical, corner)
    }) == 3

    doors = [
        pygame.image.tostring(make_sprite(f"house_door_{side}"), "RGBA")
        for side in ("n", "e", "s", "w")
    ]
    assert len(set(doors)) == 4


def _render_map_tile_keys(state):
    game = object.__new__(PixelGame)
    rendered_keys = []
    tile = pygame.Surface((28, 28))

    def sprite(key, frame=0, variant=0):
        rendered_keys.append(key)
        return tile

    game._sprite = sprite
    game._camera_position = lambda *args, **kwargs: (0.0, 0.0)
    game._movement_frame = lambda *args, **kwargs: 0
    game._draw_entity_health_bars = lambda *args, **kwargs: None
    game._draw_world_overlays = lambda *args, **kwargs: None
    surface = pygame.Surface((256, 192))
    game.draw_map(surface, state)
    return rendered_keys


def test_draw_map_selects_real_cave_floor_and_connected_dungeon_walls():
    state = {
        "level": {"w": 3, "h": 3, "dungeon": True, "structures": []},
        "view": {"x0": 0, "y0": 0, "rows": ["ccc", "cdc", "ccc"]},
        "me": {"x": 1, "y": 1},
        "entities": [], "players": [], "crops": [],
        "day": {"phase": "day"},
    }

    keys = _render_map_tile_keys(state)

    assert "dungeon_floor" in keys
    assert any(key.startswith("dungeon_wall_") for key in keys)
    assert "grass" not in keys
    assert "rock" not in keys
    assert "cave" not in keys


def test_draw_map_builds_house_walls_and_places_door_on_exterior_side():
    state = {
        "level": {"w": 4, "h": 3, "dungeon": False, "structures": []},
        # HOUSE=f, FLOOR=i, DOOR=g. Interior floor north of the door means
        # the doorway opens to the south edge of its wall tile.
        "view": {"x0": 0, "y0": 0, "rows": ["ffff", "fiif", "fgff"]},
        "me": {"x": 1, "y": 1},
        "entities": [], "players": [], "crops": [],
        "day": {"phase": "day"},
    }

    keys = _render_map_tile_keys(state)

    assert "house_door_s" in keys
    assert any(key.startswith("house_wall_") for key in keys)
    assert "house" not in keys
    assert "door" not in keys



def test_draw_map_replaces_grass_backed_mountain_rocks_with_connected_cliffs():
    state = {
        "level": {"w": 3, "h": 3, "dungeon": False, "structures": []},
        "view": {"x0": 0, "y0": 0, "rows": ["ccc", "cdc", "ccc"]},
        "me": {"x": 1, "y": 1},
        "entities": [], "players": [], "crops": [],
        "day": {"phase": "day"},
    }

    keys = _render_map_tile_keys(state)

    assert "cave_floor" in keys
    assert any(key.startswith("mountain_rock_") for key in keys)
    assert "grass" not in keys
    assert "rock" not in keys



def test_forest_ground_and_tree_species_have_distinct_pixel_art():
    from pixel_assets import make_sprite

    meadow = make_sprite("grass", variant=0)
    forest_floor = make_sprite("forest_floor", variant=0)
    trees = [make_sprite("tree", variant=index) for index in range(4)]

    assert meadow.get_size() == forest_floor.get_size() == (16, 16)
    assert pygame.image.tostring(meadow, "RGBA") != pygame.image.tostring(
        forest_floor, "RGBA"
    )
    assert len({
        pygame.image.tostring(tree, "RGBA") for tree in trees
    }) == 4
    assert all(tree.get_bounding_rect().width > 0 for tree in trees)


def test_connected_trails_and_fences_have_directional_shapes():
    from pixel_assets import make_sprite

    path_caps = make_sprite("path_0", variant=1)
    path_vertical = make_sprite("path_5", variant=1)
    path_horizontal = make_sprite("path_10", variant=1)
    path_cross = make_sprite("path_15", variant=1)
    assert len({
        pygame.image.tostring(sprite, "RGBA")
        for sprite in (path_caps, path_vertical, path_horizontal, path_cross)
    }) == 4

    fence_vertical = make_sprite("fence_5", variant=0)
    fence_horizontal = make_sprite("fence_10", variant=0)
    gate_horizontal = make_sprite("fence_gate_10", variant=0)
    assert len({
        pygame.image.tostring(sprite, "RGBA")
        for sprite in (fence_vertical, fence_horizontal, gate_horizontal)
    }) == 3


def test_draw_map_uses_forest_floor_and_connects_road_segments():
    state = {
        "level": {"w": 3, "h": 3, "dungeon": False, "structures": []},
        # b=tree, a=grass, h=road; the central meadow tile is enclosed by trees.
        "view": {"x0": 0, "y0": 0, "rows": ["bbb", "bab", "hhh"]},
        "me": {"x": 1, "y": 1},
        "entities": [], "players": [], "crops": [],
        "day": {"phase": "day"},
    }

    keys = _render_map_tile_keys(state)

    assert "forest_floor" in keys
    assert "path_10" in keys
    assert "road" not in keys


def test_draw_map_connects_fence_segments_and_animates_campfire_only():
    state = {
        "level": {"w": 3, "h": 2, "dungeon": False, "structures": [
            {"type": "campfire", "x": 1, "y": 1},
            {"type": "workbench", "x": 2, "y": 1},
        ]},
        "view": {"x0": 0, "y0": 0, "rows": ["nnn", "aaa"]},
        "me": {"x": 1, "y": 1},
        "entities": [], "players": [], "crops": [],
        "day": {"phase": "day"},
    }

    keys = _render_map_tile_keys(state)

    assert "fence_10" in keys
    assert "fence" not in keys
    from pixel_assets import make_sprite
    assert pygame.image.tostring(
        make_sprite("campfire", frame=0), "RGBA"
    ) != pygame.image.tostring(make_sprite("campfire", frame=1), "RGBA")
    assert pygame.image.tostring(
        make_sprite("workbench"), "RGBA"
    ) != pygame.image.tostring(make_sprite("forge"), "RGBA")



def _inventory_test_ui(inventory):
    ui = object.__new__(PixelUI)
    ui.game = SimpleNamespace(state={"me": {
        "inventory": inventory,
        "gold": 0,
        "weapon": "sword",
        "tool": "pickaxe",
    }})
    ui.stack = [{
        "kind": "inventory",
        "inventory_category": "all",
        "cursor": 0,
        "scroll": 0,
    }]
    ui.hitboxes = []
    return ui


def test_backpack_categories_separate_weapons_tools_food_materials_and_ammo():
    ui = _inventory_test_ui([
        ["sword", 1],
        ["pickaxe", 1],
        ["meat", 3],
        ["potion", 2],
        ["wood", 12],
        ["wheat_seed", 4],
        ["arrow", 8],
        ["bolt", 5],
        ["stone", 6],
        ["bread", 1],
    ])

    expected = {
        "weapon": {"sword"},
        "tool": {"pickaxe"},
        "food": {"meat", "potion", "bread"},
        "material": {"wood", "wheat_seed"},
        "ammo": {"arrow", "bolt", "stone"},
        "all": {
            "sword", "pickaxe", "meat", "potion", "wood",
            "wheat_seed", "arrow", "bolt", "stone", "bread",
        },
    }
    for category, item_ids in expected.items():
        assert {
            item_id for item_id, _amount in ui._inventory_items(category)
        } == item_ids

    tabs = {category: count for category, _label, count in ui._inventory_tabs()}
    assert tabs == {
        "all": 10,
        "weapon": 1,
        "tool": 1,
        "food": 3,
        "material": 2,
        "ammo": 3,
    }


def test_backpack_category_switching_uses_only_h_and_l():
    ui = _inventory_test_ui([
        ["sword", 1], ["pickaxe", 1], ["meat", 1],
        ["wood", 2], ["arrow", 5],
    ])

    def press(key, char=""):
        event = SimpleNamespace(type=pygame.KEYDOWN, key=key, unicode=char)
        assert ui.handle_key(event)

    press(pygame.K_RIGHT)
    assert ui.modal["inventory_category"] == "all"
    press(pygame.K_LEFT)
    assert ui.modal["inventory_category"] == "all"

    press(pygame.K_l, "l")
    assert ui.modal["inventory_category"] == "weapon"

    press(pygame.K_h, "р")
    assert ui.modal["inventory_category"] == "all"


def test_backpack_mouse_tabs_and_filtered_selection_stay_in_sync():
    sent = []
    ui = _inventory_test_ui([
        ["sword", 1], ["potion", 2], ["arrow", 6],
    ])
    ui.game.send_action = lambda command, **payload: sent.append((command, payload))
    ui.hitboxes = [
        (pygame.Rect(10, 10, 100, 32), "inventory_category", "food"),
    ]

    event = SimpleNamespace(
        type=pygame.MOUSEBUTTONDOWN, button=1, pos=(20, 20),
    )
    assert ui.handle_mouse(event)
    assert ui.modal["inventory_category"] == "food"
    assert ui.modal["cursor"] == 0

    ui._item_action()
    assert sent == [("use", {"item": "potion"})]


def test_backpack_shows_miscellaneous_tab_only_when_needed(monkeypatch):
    import pixel_ui

    monkeypatch.setitem(
        pixel_ui.ITEMS, "amulet", {"name": "Амулет", "kind": "trinket"},
    )
    ui = _inventory_test_ui([["amulet", 1], ["sword", 1]])

    tabs = {category for category, _label, _count in ui._inventory_tabs()}
    assert "other" in tabs
    assert ui._inventory_items("other") == [("amulet", 1)]

    normal_ui = _inventory_test_ui([["sword", 1]])
    assert "other" not in {
        category for category, _label, _count in normal_ui._inventory_tabs()
    }



def _fog_render_game():
    game = object.__new__(PixelGame)
    game.viewport_tiles_w = 5
    game.viewport_tiles_h = 1
    tile = pygame.Surface((28, 28))
    tile.fill((120, 140, 160))
    game._sprite = lambda *args, **kwargs: tile
    game._movement_frame = lambda *args, **kwargs: 0
    game._draw_entity_health_bars = lambda *args, **kwargs: None
    game._draw_world_overlays = lambda *args, **kwargs: None
    game._draw_player_feedback = lambda *args, **kwargs: None
    return game


def _fog_state(*, level_name="Field", x0=0, player_x=1, rows=("aaaa",)):
    return {
        "level": {
            "name": level_name, "depth": 0, "w": 10, "h": 1,
            "structures": [],
        },
        "view": {"x0": x0, "y0": 0, "rows": list(rows)},
        "me": {"x": player_x, "y": 0},
        "entities": [],
        "players": [],
        "crops": [],
        "day": {"phase": "day"},
    }


def test_draw_map_remembers_explored_tiles_outside_the_current_server_view():
    game = _fog_render_game()
    surface = pygame.Surface((5 * 28, 40))

    # At x=6 the server sends the five-cell window x=4..8.
    game.draw_map(
        surface,
        _fog_state(x0=4, player_x=6, rows=("aaaaa",)),
    )
    assert (4, 0) in game.seen
    explored_pixel = surface.get_at((10, 22))[:3]
    assert explored_pixel == (120, 140, 160)

    # At x=1 the server window shrinks against the left edge to x=0..3.
    # The previously explored x=4 tile is outside view.rows, but still inside
    # the Pygame viewport and must be shown as dimmed memory.
    game.draw_map(
        surface,
        _fog_state(x0=0, player_x=1, rows=("aaaa",)),
    )
    remembered_pixel = surface.get_at((4 * 28 + 10, 22))[:3]

    assert remembered_pixel != (120, 140, 160)
    assert remembered_pixel != (35, 51, 40)
    assert all(after < before for after, before in zip(
        remembered_pixel, (120, 140, 160)
    ))


def test_draw_map_clears_exploration_memory_when_level_changes():
    game = _fog_render_game()
    surface = pygame.Surface((5 * 28, 40))

    game.draw_map(
        surface,
        _fog_state(x0=4, player_x=6, rows=("aaaaa",)),
    )
    assert (4, 0) in game.seen

    game.draw_map(
        surface,
        _fog_state(level_name="Cave", x0=0, player_x=1, rows=("aaaa",)),
    )

    assert (4, 0) not in game.seen
    assert surface.get_at((4 * 28 + 10, 22))[:3] == (35, 51, 40)


def test_draw_map_leaves_never_seen_tiles_as_map_background():
    game = _fog_render_game()
    surface = pygame.Surface((5 * 28, 40))

    game.draw_map(
        surface,
        _fog_state(x0=0, player_x=0, rows=("a  ",)),
    )

    assert surface.get_at((28 + 10, 22))[:3] == (35, 51, 40)
    assert (1, 0) not in game.seen


def test_crop_sprite_key_selects_three_growth_stages():
    assert PixelGame._crop_sprite_key({
        "growth": 0, "limit": 90, "ready": False,
    }) == "crop_young"
    assert PixelGame._crop_sprite_key({
        "growth": 44, "limit": 90, "ready": False,
    }) == "crop_young"
    assert PixelGame._crop_sprite_key({
        "growth": 45, "limit": 90, "ready": False,
    }) == "crop_growing"
    assert PixelGame._crop_sprite_key({
        "growth": 90, "limit": 90, "ready": True,
    }) == "crop_mature"


def test_crop_growth_stages_use_three_distinct_pixel_art_sprites():
    from pixel_assets import make_sprite

    sprites = [
        pygame.image.tostring(make_sprite(name), "RGBA")
        for name in ("crop_young", "crop_growing", "crop_mature")
    ]

    assert len(set(sprites)) == 3


def test_event_journal_uses_semantic_colors_and_sound_categories():
    combat = "[БОЙ] Гоблин ударил тебя: -3"
    loot = "Добыча: найдено 5 дерева"
    quest = "Задание выполнено"

    assert PixelGame._log_color(combat) != PixelGame._log_color(loot)
    assert PixelGame._log_color(loot) != PixelGame._log_color(quest)
    assert PixelGame._sound_kind_for_log(combat) == "combat"
    assert PixelGame._sound_kind_for_log(loot) == "loot"
    assert PixelGame._sound_kind_for_log(quest) == "quest"


def test_place_name_prefers_server_value_and_falls_back_to_biome_or_depth():
    assert PixelGame._place_name({
        "level": {"name": "Мир", "place_name": "Деревня 2", "biome": 1},
    }) == "Деревня 2"
    assert PixelGame._place_name({
        "level": {"name": "Мир", "biome": 1},
    }) == "Лес · Мир"
    assert PixelGame._place_name({
        "level": {"name": "Пещера", "depth": 2, "dungeon": True},
    }) == "Пещера · глубина 2"


def test_pong_records_round_trip_latency():
    game = object.__new__(PixelGame)
    game._ping_sent_at = 10.0

    assert game._accept_pong(now=10.042) == 42
    assert game.ping_ms == 42
    assert game._ping_sent_at is None
    assert game._accept_pong(now=10.100) is None


def test_hover_tooltip_reports_entity_name_health_and_attitude():
    state = {
        "me": {"x": 0, "y": 0, "name": "Игрок"},
        "entities": [{
            "x": 2, "y": 1, "name": "Гоблин",
            "hp": 4, "maxhp": 10, "att": "hostile",
        }],
        "crops": [],
        "level": {"structures": []},
        "view": {"x0": 0, "y0": 0, "rows": ["aaa", "aaa"]},
    }

    assert PixelGame._hover_tooltip_data(state, 2, 1) == (
        "Гоблин", "HP 4/10 · Враждебное",
    )


def test_player_health_bar_draws_a_compact_ratio_indicator():
    surface = pygame.Surface((40, 40), pygame.SRCALPHA)

    PixelGame._draw_player_health_bar(
        surface, 0, 0, {"hp": 50, "maxhp": 100},
    )

    assert surface.get_at((6, 2))[:3] == (220, 166, 70)
    assert surface.get_at((18, 2))[:3] != (220, 166, 70)


def test_targeting_state_does_not_treat_remembered_tiles_as_visible():
    game = object.__new__(PixelGame)
    state = {
        "level": {"w": 3, "h": 1},
        "view": {"x0": 0, "y0": 0, "rows": ["aB "]},
        "me": {"x": 0, "y": 0, "weapon": "sword"},
        "entities": [],
    }

    targeting = game._build_targeting_state(state)

    assert targeting["current"].visible == {(0, 0)}


def test_pixel_ui_side_panels_switch_between_stats_and_quests():
    game = SimpleNamespace(
        state={"me": {}}, name="Tester",
        sound_enabled=True, fullscreen=False, closed=False,
    )
    ui = PixelUI(game)

    assert ui.toggle_side_panel() == "stats"
    assert ui.toggle_side_panel("quests") == "quests"
    assert ui.toggle_side_panel("quests") is None


def test_pause_menu_supports_keyboard_close_and_sound_toggle(monkeypatch):
    game = SimpleNamespace(
        state={"me": {}}, name="Tester",
        sound_enabled=True, fullscreen=False, closed=False,
    )
    game._toggle_sound = lambda: setattr(
        game, "sound_enabled", not game.sound_enabled,
    ) or game.sound_enabled
    ui = PixelUI(game)
    ui.notify = lambda _message: None

    ui.open_pause()
    assert ui.modal["kind"] == "pause"

    ui._pause_action("sound")
    assert game.sound_enabled is False

    event = SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_ESCAPE, unicode="", mod=0,
    )
    assert ui.handle_key(event) is True
    assert ui.modal is None



def test_shift_f_restores_manual_aim_without_a_target():
    game = _aim_input_game(_aim_test_state("bow", []))
    game.last_angle = 123.0

    game.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_f, unicode="f",
        mod=pygame.KMOD_SHIFT,
    ))

    assert game.aim_angle == 123.0
    assert game.auto_attack is None
    assert game.net.commands == []


def test_shift_f_can_rotate_and_fire_manually():
    state = _aim_test_state("bow", [
        {"x": 4, "y": 2, "ch": "g", "kind": "enemy",
         "att": "hostile", "hp": 8},
    ])
    game = _aim_input_game(state)

    game.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_f, unicode="f",
        mod=pygame.KMOD_SHIFT,
    ))
    assert game.aim_angle == 0.0

    game.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_l, unicode="l", mod=0,
    ))
    assert game.aim_angle == 15.0

    game.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_RETURN, unicode="",
        mod=0,
    ))
    assert game.aim_angle is None
    assert game.net.commands == [{"t": "attack", "angle": 15.0}]


def test_tooltip_is_drawn_after_hud_and_modal_ui():
    game = object.__new__(PixelGame)
    game.screen = pygame.Surface((320, 240))
    game.state = {"players": []}
    game.welcome = {"version": 3}
    game.chat = None
    game.pending_action = None
    game.aim_angle = None
    events = []
    game.draw_map = lambda _surface, _state: events.append("map") or 100
    game.draw_hud = lambda *_args: events.append("hud")
    game._draw_hover_tooltip = lambda *_args: events.append("tooltip")
    game.ui = SimpleNamespace(
        draw=lambda _surface: events.append("ui"),
    )

    game.draw()

    assert events == ["map", "hud", "ui", "tooltip"]


def test_remote_player_renderer_uses_equipment_and_dead_sprite():
    game = _fog_render_game()
    surface = pygame.Surface((5 * 28, 40))
    sprites = []
    equipment = []
    tile = pygame.Surface((28, 28))
    game._sprite = lambda key, *args, **kwargs: sprites.append(key) or tile
    game._draw_held_equipment = (
        lambda _surface, _x, _y, item, angle: equipment.append((item, angle))
    )
    state = _fog_state(rows=("aaaaa",))
    state["players"] = [{
        "id": 2, "x": 2, "y": 0, "hp": 5, "maxhp": 10,
        "weapon": "bow", "tool": "pickaxe", "facing_angle": 90.0,
    }]

    game.draw_map(surface, state)

    assert ("bow", 90.0) in equipment
    assert "player" in sprites
    assert "player_dead" not in sprites

    sprites.clear()
    equipment.clear()
    state["players"][0]["hp"] = 0
    game.draw_map(surface, state)

    assert "player_dead" in sprites
    assert equipment == []


def test_dead_player_sprite_is_distinct_from_living_player():
    from pixel_assets import make_sprite

    alive = pygame.image.tostring(make_sprite("player"), "RGBA")
    dead = pygame.image.tostring(make_sprite("player_dead"), "RGBA")

    assert alive != dead
    assert make_sprite("player_dead").get_size() == (16, 16)


def test_fullscreen_toggle_restores_the_previous_window_size(monkeypatch):
    class FakeScreen:
        def __init__(self, size):
            self.size = size

        def get_size(self):
            return self.size

    calls = []

    def fake_set_mode(size, flags):
        calls.append((size, flags))
        actual = (1600, 900) if flags & pygame.FULLSCREEN else size
        return FakeScreen(actual)

    monkeypatch.setattr(pygame.display, "set_mode", fake_set_mode)
    game = object.__new__(PixelGame)
    game.screen = FakeScreen((960, 720))
    game.fullscreen = False
    game.window_size = (1280, 820)
    game.resize_viewport = lambda *_args: None

    assert game.toggle_fullscreen() is True
    assert game.window_size == (960, 720)
    assert game.toggle_fullscreen() is False
    assert calls[-1] == ((960, 720), pygame.RESIZABLE)
    assert game.screen.get_size() == (960, 720)


def test_small_window_keeps_hud_below_the_rendered_map():
    class DummyNetwork:
        def send(self, **_message):
            pass

    game = object.__new__(PixelGame)
    game.net = DummyNetwork()

    game.resize_viewport(1280, 430)

    map_bottom = 12 + game.viewport_tiles_h * TILE_SIZE
    assert map_bottom + 10 <= 430 - 160
    assert game.viewport_tiles_h <= (430 - 182) // TILE_SIZE


def test_targeting_preview_uses_remembered_tiles_outside_current_view():
    game = object.__new__(PixelGame)
    game._seen_tiles = {(2, 0): 4}
    state = {
        "level": {"w": 3, "h": 1},
        "view": {"x0": 0, "y0": 0, "rows": ["a"]},
        "me": {"x": 0, "y": 0, "weapon": "bow"},
        "entities": [],
    }

    targeting = game._build_targeting_state(state)

    assert targeting["current"].grid[0][2] == 4


def test_journal_keeps_eighty_entries_and_scrolls():
    game = object.__new__(PixelGame)
    game.logs = []
    game.sound_enabled = False
    game._audio_ready = False
    for index in range(100):
        game.add_log(f"Событие {index}")

    assert len(game.logs) == 80
    assert game.logs[0] == "Событие 20"

    ui = PixelUI(SimpleNamespace(state={"me": {}}, name="Tester"))
    ui.open_journal()
    ui.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_k, unicode="k", mod=0,
    ))
    assert ui.modal["scroll"] == 1
    ui.handle_mouse(SimpleNamespace(type=pygame.MOUSEWHEEL, y=2))
    assert ui.modal["scroll"] == 3
    ui.handle_key(SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_ESCAPE, unicode="", mod=0,
    ))
    assert ui.modal is None


def test_error_messages_keep_marker_and_get_warning_color():
    game = object.__new__(PixelGame)
    game.logs = []
    game.sound_enabled = False
    game._audio_ready = False
    notifications = []
    inbox = queue.Queue()
    inbox.put({"t": "error", "text": "Недостаточно ресурсов."})
    game.net = SimpleNamespace(inbox=inbox, last_ping=time.monotonic())
    game.ui = SimpleNamespace(
        notify=notifications.append,
        update_entity_index=lambda: None,
    )
    game.auto_attack = None
    game.closed = False

    game.pump()

    assert game.logs == ["! Недостаточно ресурсов."]
    assert notifications == ["! Недостаточно ресурсов."]
    assert PixelGame._log_color(game.logs[0]) == (235, 103, 89)


def test_work_events_and_attack_events_use_different_journal_colors():
    work = PixelGame._log_color("Ты срубаешь дерево.")
    attack = PixelGame._log_color("Ты бьёшь гоблина.")
    assert work == (133, 200, 119)
    assert attack == (241, 190, 91)
    assert PixelGame._log_bold("Ты срубаешь дерево.")
    assert not PixelGame._log_bold("Ты бьёшь гоблина.")


def test_o_opens_journal_without_conflicting_with_hjkl_movement():
    opened = []
    game = object.__new__(PixelGame)
    game.ui = SimpleNamespace(
        modal=None, side_panel=None,
        open_journal=lambda: opened.append(True),
    )
    game.chat = None
    game.auto_attack = None
    game.aim_angle = None
    game.pending_action = None
    game.closed = False

    event = SimpleNamespace(
        type=pygame.KEYDOWN, key=pygame.K_o, unicode="o", mod=0,
    )
    assert game._direction(event) is None

    game.handle_key(event)

    assert opened == [True]
