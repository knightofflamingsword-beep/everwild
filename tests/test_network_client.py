"""Regression tests for the terminal network client and UI adapters."""
import curses
import importlib
import importlib.util
import queue
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
CLIENT_DIR = ROOT / "client"
UI_DIR = CLIENT_DIR / "client_ui"

# client.py only imports the UI bridge when Client is instantiated. Loading it
# under a private module name lets keyboard handling be tested without curses UI.
_CLIENT_SPEC = importlib.util.spec_from_file_location(
    "everwild_test_network_client", CLIENT_DIR / "client.py"
)
CLIENT_MODULE = importlib.util.module_from_spec(_CLIENT_SPEC)
_CLIENT_SPEC.loader.exec_module(CLIENT_MODULE)

_UI_MODULE_NAMES = (
    "config", "data", "entities", "inventory", "leveling", "logic",
    "mechanics", "render", "screens", "theme", "ui", "village_sim",
    "network_render", "network_screens",
)


@pytest.fixture
def ui_modules(monkeypatch):
    """Load the bundled client UI without reusing server/game module aliases.

    The game tests import similarly named top-level modules (config, data,
    logic, etc.). Save and restore those aliases so these tests remain isolated
    regardless of pytest collection order.
    """
    previous = {name: sys.modules.get(name) for name in _UI_MODULE_NAMES}
    for name in _UI_MODULE_NAMES:
        sys.modules.pop(name, None)
    # Adapter modules live in client/, while their original UI dependencies
    # live in client/client_ui/. Keep UI_DIR first so imports such as "render"
    # resolve to the bundled UI package rather than unrelated top-level modules.
    monkeypatch.syspath_prepend(str(CLIENT_DIR))
    monkeypatch.syspath_prepend(str(UI_DIR))
    try:
        network_render = importlib.import_module("network_render")
        network_screens = importlib.import_module("network_screens")
        modules = SimpleNamespace(
            network_render=network_render,
            network_screens=network_screens,
            config=importlib.import_module("config"),
            data=importlib.import_module("data"),
            entities=importlib.import_module("entities"),
            inventory=importlib.import_module("inventory"),
            render=importlib.import_module("render"),
        )
        yield modules
    finally:
        for name in _UI_MODULE_NAMES:
            sys.modules.pop(name, None)
        for name, module in previous.items():
            if module is not None:
                sys.modules[name] = module


def make_chat_client():
    sent = []
    client = CLIENT_MODULE.Client.__new__(CLIENT_MODULE.Client)
    client.net = SimpleNamespace(send=lambda **message: sent.append(message))
    client.chat = ""
    return client, sent


@pytest.mark.parametrize(
    "key",
    [curses.KEY_UP, curses.KEY_DOWN, curses.KEY_LEFT, curses.KEY_RIGHT],
)
def test_chat_ignores_arrow_key_codes(key):
    client, sent = make_chat_client()
    client.chat = "hello"

    client.key(key)

    assert client.chat == "hello"
    assert sent == []


def test_move_keys_do_not_shadow_hotkeys():
    hotkeys = {ord(char) for char in "tpercibmfvgzn.q"}

    assert not set(CLIENT_MODULE.MOVES) & hotkeys


def test_pump_messages_sends_keepalive_during_modal_ui(monkeypatch):
    sent = []
    client = CLIENT_MODULE.Client.__new__(CLIENT_MODULE.Client)
    client.net = SimpleNamespace(send=lambda **message: sent.append(message),
                                 inbox=queue.Queue())
    client._last_ping = 0.0
    monkeypatch.setattr(CLIENT_MODULE.time, "monotonic", lambda: 31.0)

    client.pump_messages()

    assert sent == [{"t": "ping"}]
    assert client._last_ping == 31.0


def test_client_ignores_result_for_another_request():
    client = CLIENT_MODULE.Client.__new__(CLIENT_MODULE.Client)
    client._action_events = []
    client._active_req_id = "Tester:2"

    client.on_message({"t": "result", "req_id": "Tester:1", "text": "stale"})
    client.on_message({"t": "result", "req_id": "Tester:2", "text": "current"})

    assert client._action_events == [
        {"t": "result", "req_id": "Tester:2", "text": "current"}
    ]


def test_chat_accepts_ascii_and_unicode_text():
    client, _sent = make_chat_client()

    client.key(ord("A"))
    client.key("я")

    assert client.chat == "Aя"


def test_chat_ignores_non_printable_integer_key_codes():
    client, _sent = make_chat_client()
    client.chat = "hello"

    client.key(0x00E9)  # Wide characters arrive from get_wch() as strings.

    assert client.chat == "hello"


def test_chat_limit_matches_server_limit():
    client, _sent = make_chat_client()
    client.chat = "x" * 199

    client.key("я")
    client.key("z")

    assert len(client.chat) == 200
    assert client.chat.endswith("я")


def test_network_inventory_parser_drops_unknown_item_ids(ui_modules):
    inventory = ui_modules.network_render._inventory_from_wire([
        ("potion", 2),
        ("future_item_from_new_server", 7),
        ("sword", 1),
        ("meat", -3),
        ("gold", True),
    ])

    assert inventory.count("potion") == 2
    assert inventory.count("sword") == 1
    assert inventory.count("future_item_from_new_server") == 0
    assert inventory.count("meat") == 0
    assert inventory.stacks()


def test_network_screen_inventory_update_drops_unknown_item_ids(ui_modules):
    screens = ui_modules.network_screens.NetworkScreens.__new__(
        ui_modules.network_screens.NetworkScreens
    )
    screens.data = ui_modules.data
    # _update_player mirrors a real NetworkScreens instance: the client
    # supplies the account name copied into the remote player snapshot.
    screens.client = SimpleNamespace(name="Test Player")
    player = ui_modules.entities.Player(0, 0)

    screens._update_player(player, {
        "inventory": [
            ["potion", 3],
            ["unknown_modded_item", 5],
            ["sword", 1],
            ["meat", True],
        ],
        "gold": 17,
        "x": 4,
        "y": 5,
        "hp": 12,
        "maxhp": 20,
    })

    assert player.inventory.count("potion") == 3
    assert player.inventory.count("sword") == 1
    assert player.inventory.count("unknown_modded_item") == 0
    assert player.inventory.count("meat") == 0
    assert player.gold == 17
    assert player.inventory.stacks()


def test_network_attack_range_is_visible_in_explore_state(ui_modules):
    player = SimpleNamespace(
        x=4, y=4, hp=10, equipped_weapon="sword",
    )
    level = SimpleNamespace(
        grid=[[ui_modules.config.GRASS for _ in range(9)] for _ in range(9)],
        entities=[],
    )
    state = {"player": player, "current": level, "mode": "explore"}

    overlay = ui_modules.network_render.make_overlay(state, show_range=True)

    assert overlay.ring


def test_network_attack_range_respects_toggle_and_dead_player(ui_modules):
    player = SimpleNamespace(
        x=4, y=4, hp=10, equipped_weapon="sword",
    )
    level = SimpleNamespace(
        grid=[[ui_modules.config.GRASS for _ in range(9)] for _ in range(9)],
        entities=[],
    )
    state = {"player": player, "current": level, "mode": "explore"}

    assert not ui_modules.network_render.make_overlay(
        state, show_range=False
    ).ring

    player.hp = 0
    assert not ui_modules.network_render.make_overlay(
        state, show_range=True
    ).ring


def make_skill_screen_harness(ui_modules, mutate_player, log_message):
    screens = ui_modules.network_screens.NetworkScreens.__new__(
        ui_modules.network_screens.NetworkScreens
    )
    player = SimpleNamespace(skill_points=1, skills={})
    client = SimpleNamespace(log=[], name="Tester")
    screens.client = client
    screens.data = ui_modules.data
    screens.screens = SimpleNamespace()
    def perform(kind, **payload):
        mutate_player(player, kind, payload)
        client.log.append(log_message)
        return [{"t": "result", "req_id": "Tester:1", "text": log_message}]

    screens.perform = perform
    screens._install_hooks()
    return screens, player


def test_skill_upgrade_success_uses_state_change_not_message_text(ui_modules):
    def spend(player, kind, payload):
        assert kind == "skill"
        assert payload == {"id": "power_strike"}
        player.skill_points -= 1
        player.skills["power_strike"] = 1

    screens, player = make_skill_screen_harness(
        ui_modules, spend, "Skill improvement accepted."
    )

    success, message = screens.screens.spend_skill_point(
        {"player": player}, "power_strike"
    )

    assert success is True
    assert player.skill_points == 0
    assert player.skills["power_strike"] == 1
    assert message == "Skill improvement accepted."


def test_skill_upgrade_failure_is_not_inferred_from_word_rank(ui_modules):
    screens, player = make_skill_screen_harness(
        ui_modules,
        lambda _player, _kind, _payload: None,
        "Следующий ранг сейчас недоступен.",
    )

    success, message = screens.screens.spend_skill_point(
        {"player": player}, "power_strike"
    )

    assert success is False
    assert "ранг" in message
    assert player.skill_points == 1
    assert player.skills == {}


def test_village_screen_clears_stale_snapshot_and_reports_missing_data(ui_modules):
    logs = []
    client = SimpleNamespace(
        active_village_id=0,
        village_data={"t": "village", "name": "Старая деревня"},
        add_log=logs.append,
    )
    screens = ui_modules.network_screens.NetworkScreens.__new__(
        ui_modules.network_screens.NetworkScreens
    )
    screens.client = client
    screens.perform = lambda _kind: None
    screens._orig_village_screen = lambda *_args: pytest.fail(
        "The original screen must not open without a fresh village response"
    )

    screens.village_overview_screen(
        None, {}, SimpleNamespace(settlement_id=0)
    )

    assert client.village_data is None
    assert logs == ["! Данные деревни не получены от сервера."]



@pytest.mark.parametrize(
    "message",
    [
        {"t": "state", "tick": 1},
        {"t": "livestock", "animals": []},
        {"t": "village", "name": "Тестовая деревня"},
    ],
)
def test_network_screen_snapshot_refreshes_only_while_modal_is_active(message):
    refreshed = []
    client = CLIENT_MODULE.Client.__new__(CLIENT_MODULE.Client)
    client.state = None
    client.render_state = None
    client._acked_requests = set()
    client._action_events = None
    client.log = []
    client.screen_ui = SimpleNamespace(
        active=False,
        refresh=lambda: refreshed.append(True),
    )

    client.on_message(message)
    assert refreshed == []

    client.screen_ui.active = True
    client.on_message(message)
    assert refreshed == [True]


def test_network_screen_run_refreshes_snapshot_for_modal_lifetime(ui_modules):
    screens = ui_modules.network_screens.NetworkScreens.__new__(
        ui_modules.network_screens.NetworkScreens
    )
    screens.active = False
    screens.state = {}
    screens.client = SimpleNamespace(pump_messages=lambda: None)
    refreshed_while_active = []
    entered_while_active = []
    screens.refresh = lambda: refreshed_while_active.append(screens.active)
    screens.screens = SimpleNamespace(
        inventory_screen=lambda _window, _state: entered_while_active.append(
            screens.active
        )
    )

    screens.run(object(), "inventory")

    assert refreshed_while_active == [True, True]
    assert entered_while_active == [True]
    assert screens.active is False



def test_water_animation_uses_explicit_tick_without_global_state(ui_modules):
    renderer = ui_modules.render
    palette = SimpleNamespace(mode="classic")
    water = ui_modules.config.WATER

    assert renderer.tile_glyph(palette, water, 0, 0, tick=0) == "~~"
    assert renderer.tile_glyph(palette, water, 0, 0, tick=1) == "≈≈"
    assert not hasattr(renderer, "_tick")


def test_single_player_renderer_passes_world_clock_to_map(ui_modules, monkeypatch):
    renderer = ui_modules.render
    ticks = []
    monkeypatch.setattr(renderer, "compute_visible", lambda *_args: {(0, 0)})
    monkeypatch.setattr(renderer, "phase_tint", lambda _phase: "bright")
    monkeypatch.setattr(
        renderer, "_draw_map",
        lambda *_args, **kwargs: ticks.append(kwargs["tick"]),
    )
    monkeypatch.setattr(renderer, "_draw_entities", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(renderer, "_draw_time", lambda *_args: None)
    monkeypatch.setattr(renderer, "_draw_hud", lambda *_args: None)
    monkeypatch.setattr(renderer, "put", lambda *_args: None)

    level = SimpleNamespace(
        grid=[[ui_modules.config.GRASS]],
        view_radius=2, w=1, h=1, is_dungeon=False,
        seen=set(), entities=[], crops={},
    )
    player = SimpleNamespace(x=0, y=0, hp=5)
    palette = SimpleNamespace(player_attr=lambda _dead: 0)
    screen = SimpleNamespace(
        getmaxyx=lambda: (10, 20), erase=lambda: None, refresh=lambda: None,
    )

    renderer.draw_frame(
        screen, {"current": level, "player": player, "clock": 37,
                "day_phase": "day"},
        palette, renderer.Overlay(),
    )

    assert ticks == [37]


def test_network_renderer_passes_world_clock_without_mutating_renderer(ui_modules, monkeypatch):
    renderer = ui_modules.render
    network = ui_modules.network_render
    ticks = []
    monkeypatch.setattr(renderer, "phase_tint", lambda _phase: "bright")
    monkeypatch.setattr(
        renderer, "_draw_map",
        lambda *_args, **kwargs: ticks.append(kwargs["tick"]),
    )
    monkeypatch.setattr(renderer, "_draw_entities", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(renderer, "_draw_time", lambda *_args: None)
    monkeypatch.setattr(renderer, "_draw_hud", lambda *_args: None)
    monkeypatch.setattr(renderer, "put", lambda *_args: None)

    level = SimpleNamespace(
        network_visible={(0, 0)}, w=1, h=1, is_dungeon=False,
    )
    player = SimpleNamespace(x=0, y=0, hp=5)
    palette = SimpleNamespace(player_attr=lambda _dead: 0)
    screen = SimpleNamespace(
        getmaxyx=lambda: (10, 20), erase=lambda: None, refresh=lambda: None,
    )

    network.draw_network_frame(
        screen,
        {"current": level, "player": player, "clock": 83,
         "day_phase": "day"},
        palette,
    )

    assert ticks == [83]
    assert not hasattr(renderer, "_tick")



@pytest.mark.parametrize(
    ("rows", "cols", "expected"),
    [
        (40, 120, (29, 18)),
        (18, 60, (14, 7)),
        (200, 200, (40, 40)),
    ],
)
def test_viewport_half_size_fits_renderable_terminal_area(rows, cols, expected):
    assert CLIENT_MODULE.viewport_half_size(rows, cols) == expected


def test_client_resize_viewport_sends_new_half_dimensions():
    sent = []
    client = CLIENT_MODULE.Client.__new__(CLIENT_MODULE.Client)
    client.net = SimpleNamespace(send=lambda **message: sent.append(message))

    client.resize_viewport(40, 120)

    assert sent == [{"t": "resize", "half_w": 29, "half_h": 18}]


def test_modal_window_forwards_terminal_resize_to_client(ui_modules):
    calls = []
    client = SimpleNamespace(
        pump_messages=lambda: None,
        resize_viewport=lambda rows, cols: calls.append((rows, cols)),
    )
    window = SimpleNamespace(
        getch=lambda: curses.KEY_RESIZE,
        getmaxyx=lambda: (32, 100),
    )

    proxy = ui_modules.network_screens.NetworkWindow(client, window)

    assert proxy.getch() == curses.KEY_RESIZE
    assert calls == [(32, 100)]


def test_network_render_state_tracks_server_view_dimensions(ui_modules):
    state = ui_modules.network_render.build_render_state(
        {
            "level": {"w": 20, "h": 15},
            "view": {"x0": 4, "y0": 3, "rows": ["abcde", "fghij"]},
            "me": {"x": 6, "y": 4},
        },
        [],
    )

    assert state["current"].network_view_width == 5
    assert state["current"].network_view_height == 2


def test_network_frame_uses_transmitted_viewport_dimensions(ui_modules, monkeypatch):
    renderer = ui_modules.render
    network = ui_modules.network_render
    dimensions = []
    monkeypatch.setattr(renderer, "phase_tint", lambda _phase: "bright")
    monkeypatch.setattr(
        renderer, "_draw_map",
        lambda *_args, **kwargs: dimensions.append((_args[6], _args[7])),
    )
    monkeypatch.setattr(renderer, "_draw_entities", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(renderer, "_draw_time", lambda *_args: None)
    monkeypatch.setattr(renderer, "_draw_hud", lambda *_args: None)
    monkeypatch.setattr(renderer, "put", lambda *_args: None)

    level = SimpleNamespace(
        network_visible={(0, 0)}, network_view_width=7,
        network_view_height=5, w=100, h=80, is_dungeon=False,
    )
    player = SimpleNamespace(x=0, y=0, hp=5)
    palette = SimpleNamespace(player_attr=lambda _dead: 0)
    refreshes = []
    screen = SimpleNamespace(
        getmaxyx=lambda: (40, 120), erase=lambda: None,
        refresh=lambda: refreshes.append(True),
    )

    network.draw_network_frame(
        screen,
        {"current": level, "player": player, "clock": 0, "day_phase": "day"},
        palette, refresh=False,
    )

    assert dimensions == [(7, 5)]
    assert refreshes == []


def test_client_draw_uses_one_erase_and_one_refresh():
    calls = []
    client = CLIENT_MODULE.Client.__new__(CLIENT_MODULE.Client)
    client.state = {"t": "state"}
    client.welcome = {"version": CLIENT_MODULE.PROTOCOL_VERSION}
    client.log = []
    client.aim_angle = None
    client.show_range = True
    client.pending = None
    client.chat = None
    client.palette = object()
    client.get_render_state = lambda: {"render": "state"}
    client.visual = SimpleNamespace(
        make_overlay=lambda *_args, **_kwargs: object(),
        draw_network_frame=lambda scr, *_args, **kwargs: (
            scr.erase(), calls.append(kwargs.get("refresh"))
        ),
    )
    screen = SimpleNamespace(
        getmaxyx=lambda: (40, 120),
        erase=lambda: calls.append("erase"),
        addstr=lambda *_args: None,
        refresh=lambda: calls.append("refresh"),
    )

    client.draw(screen)

    assert calls.count("erase") == 1
    assert calls.count("refresh") == 1
    assert False in calls



def test_long_chat_draw_keeps_cursor_and_trailing_text_visible():
    captured = []
    client = CLIENT_MODULE.Client.__new__(CLIENT_MODULE.Client)
    client.state = {"t": "state"}
    client.welcome = {"version": CLIENT_MODULE.PROTOCOL_VERSION}
    client.log = []
    client.aim_angle = None
    client.show_range = True
    client.pending = None
    client.chat = "x" * 200
    client.palette = object()
    client.get_render_state = lambda: {"render": "state"}
    client.put = lambda _scr, y, x, value, _attr=0: captured.append((y, x, value))
    client.visual = SimpleNamespace(
        make_overlay=lambda *_args, **_kwargs: object(),
        draw_network_frame=lambda *_args, **_kwargs: None,
    )
    screen = SimpleNamespace(
        getmaxyx=lambda: (40, 80),
        erase=lambda: None,
        refresh=lambda: None,
    )

    client.draw(screen)

    assert (39, 0, "> " + "x" * 76 + "_") in captured
    assert any(row == 38 and value == CLIENT_MODULE.HELP
               for row, _column, value in captured)


def test_network_player_disables_debug_items_without_mutating_module_flag(ui_modules):
    assert ui_modules.entities.DEBUG_ALL_ITEMS is True

    player = ui_modules.entities.Player(0, 0, debug_items=False)

    assert ui_modules.entities.DEBUG_ALL_ITEMS is True
    assert player.inventory.count("king_blade") == 0
    assert player.inventory.count("potion") == 1


def test_client_initializes_active_village_id(ui_modules):
    client = CLIENT_MODULE.Client(
        SimpleNamespace(send=lambda **_message: None),
        "Tester",
        SimpleNamespace(),
    )

    assert client.active_village_id == 0


@pytest.mark.parametrize("action", ["feed", "collect"])
def test_livestock_action_rejects_unknown_server_index(ui_modules, action):
    logs = []
    sent = []
    screens = ui_modules.network_screens.NetworkScreens.__new__(
        ui_modules.network_screens.NetworkScreens
    )
    screens.client = SimpleNamespace(
        name="Tester", log=[], add_log=logs.append,
    )
    screens.data = ui_modules.data
    screens.screens = SimpleNamespace()
    screens.perform = lambda kind, **payload: sent.append((kind, payload))
    screens._install_hooks()

    handler = (screens.screens.feed_livestock if action == "feed"
               else screens.screens.collect_livestock)
    message = handler({}, SimpleNamespace(net_index=None))

    assert sent == []
    assert logs and "Не удалось определить животное" in logs[0]
    assert "Обнови список животных" in message


def test_village_fallback_names_do_not_duplicate_active_name(ui_modules):
    screens = ui_modules.network_screens.NetworkScreens.__new__(
        ui_modules.network_screens.NetworkScreens
    )
    screens.data = ui_modules.data
    screens.entities = ui_modules.entities
    world = SimpleNamespace(entities=[], settlements=[])

    screens._attach_village(
        world,
        {"name": "Деревня игрока", "population": 1},
        village_id=2,
    )

    names = [settlement.name for settlement in world.settlements]
    assert names == [
        "Неизвестное поселение 1",
        "Неизвестное поселение 2",
        "Деревня игрока",
    ]


def test_network_screen_uses_authoritative_combat_mode(ui_modules):
    screens = ui_modules.network_screens.NetworkScreens.__new__(
        ui_modules.network_screens.NetworkScreens
    )
    packet = {
        "mode": "combat",
        "me": {"x": 1, "y": 1, "name": "Tester"},
        "level": {"w": 3, "h": 3},
        "view": {"x0": 0, "y0": 0, "rows": ["aaa", "aaa", "aaa"]},
        "entities": [],
        "crops": [],
        "day": {"phase": "day"},
    }
    screens.client = SimpleNamespace(
        state=packet, name="Tester", farm=None, village_data=None,
        active_village_id=0, log=[],
    )
    screens.config = ui_modules.config
    screens.data = ui_modules.data
    screens.entities = ui_modules.entities
    screens.state = None
    screens.player = None

    state = screens.refresh()

    assert state["mode"] == "combat"
    assert state["combat_turn"] == 0


def test_network_map_render_state_does_not_carry_screen_mode(ui_modules):
    state = ui_modules.network_render.build_render_state(
        {
            "level": {"w": 3, "h": 3},
            "view": {"x0": 0, "y0": 0, "rows": ["aaa", "aaa", "aaa"]},
            "me": {"x": 1, "y": 1},
        },
        [],
    )

    assert "mode" not in state



def test_required_ui_file_list_includes_runtime_adapter_dependencies():
    required = set(CLIENT_MODULE.REQUIRED_UI_FILES)

    assert {
        "actions.py", "inventory.py", "leveling.py", "mechanics.py",
        "village_sim.py",
    }.issubset(required)



def test_modal_action_result_uses_request_correlated_result(ui_modules):
    screens = ui_modules.network_screens.NetworkScreens.__new__(
        ui_modules.network_screens.NetworkScreens
    )
    screens.client = SimpleNamespace(log=["Волк кусает тебя."])
    screens.perform = lambda *_args, **_kwargs: [
        {"t": "log", "lines": ["Волк кусает тебя."]},
        {"t": "result", "req_id": "Tester:4", "text": "Куплено зелье лечения."},
    ]

    assert screens._result("trade", action="buy_potion") == "Куплено зелье лечения."



@pytest.mark.parametrize(
    ("key", "direction"),
    [
        ("ц", (0, -1)), ("ы", (0, 1)), ("ф", (-1, 0)), ("в", (1, 0)),
    ],
)
def test_russian_keyboard_cardinal_movement(key, direction):
    assert CLIENT_MODULE.MOVES[ord(key)] == direction


@pytest.mark.parametrize(
    ("key", "direction"),
    [
        (curses.KEY_HOME, (-1, -1)),
        (curses.KEY_PPAGE, (1, -1)),
        (curses.KEY_END, (-1, 1)),
        (curses.KEY_NPAGE, (1, 1)),
    ],
)
def test_diagonal_movement_uses_dedicated_navigation_keys(key, direction):
    assert CLIENT_MODULE.MOVES[key] == direction


@pytest.mark.parametrize("key", ["й", "у", "я", "с", "b", "n"])
def test_diagonal_aliases_do_not_shadow_gameplay_hotkeys(key):
    assert ord(key) not in CLIENT_MODULE.MOVES

def test_network_player_keeps_story_quest_out_of_ordinary_quest_registry(ui_modules):
    screens = ui_modules.network_screens.NetworkScreens.__new__(
        ui_modules.network_screens.NetworkScreens
    )
    screens.client = SimpleNamespace(name="StoryPlayer")
    screens.data = ui_modules.data
    player = ui_modules.entities.Player(0, 0)

    screens._update_player(player, {
        "quest": {"id": "lost_caravan", "text": "Поговорить с торговцем",
                  "target": 1, "progress": 0},
        "story_quest": {"id": "lost_caravan", "stage": "find_trader",
                        "text": "Поговорить с торговцем"},
    })

    assert player.quest is None
    assert player.quest_progress == 0
    assert player.story_quest["id"] == "lost_caravan"
    assert player.story_quests_done == set()

def test_trade_screen_displays_story_quest_without_treating_it_as_board_quest(ui_modules):
    screens_module = importlib.import_module("screens")
    player = ui_modules.entities.Player(0, 0)
    player.story_quest = {
        "id": "lost_caravan",
        "stage": "find_trader",
        "text": "Поговорить с торговцем",
    }
    elder = SimpleNamespace(
        elder=True, name="Старейшина",
        profession_name="Старейшина", current_task="принимает посетителей",
    )

    lines = screens_module._trade_lines(player, elder, "Готов выслушать.")

    assert any("Сюжет: Поговорить с торговцем" in line for line in lines)
    assert player.quest is None




def test_perform_action_handles_resize_and_preserves_other_modal_keys(ui_modules):
    class FakeInbox:
        def __init__(self):
            self.calls = 0

        def get(self, timeout=None):
            self.calls += 1
            if self.calls <= 3:
                raise queue.Empty
            return {"t": "ack", "req_id": "Tester:1"}

    class FakeWindow:
        def __init__(self):
            self.keys = [ord("x"), curses.KEY_RESIZE, ord("y")]
            self.timeout_values = []
            self.reads = 0

        def timeout(self, delay):
            self.timeout_values.append(delay)

        def getch(self):
            self.reads += 1
            return self.keys.pop(0) if self.keys else curses.ERR

        def getmaxyx(self):
            return 30, 100

    sent = []
    resized = []
    client = CLIENT_MODULE.Client.__new__(CLIENT_MODULE.Client)
    client.net = SimpleNamespace(
        send=lambda **message: sent.append(message),
        inbox=FakeInbox(),
    )
    client.name = "Tester"
    client._request_seq = 0
    client._acked_requests = set()
    client._action_events = None
    client._active_req_id = None
    client._modal_window = FakeWindow()
    from collections import deque
    client._deferred_modal_keys = deque()
    client.closed = False
    client.add_log = lambda _line: None
    client._refresh_screen_ui = lambda: None
    client.resize_viewport = lambda rows, cols: resized.append((rows, cols))

    def on_message(message):
        client._action_events.append(message)
        client._acked_requests.add(message["req_id"])

    client.on_message = on_message

    events = client.perform_action("equip", item="sword")

    assert events == [{"t": "ack", "req_id": "Tester:1"}]
    assert sent == [{"t": "equip", "item": "sword", "req_id": "Tester:1"}]
    assert resized == [(30, 100)]
    assert list(client._deferred_modal_keys) == [ord("x"), ord("y")]
    assert client._modal_window.timeout_values == [0, 50, 0, 50, 0, 50]

    client.pump_messages = lambda: None
    network_window = ui_modules.network_screens.NetworkWindow(
        client, SimpleNamespace(getch=lambda: pytest.fail("deferred key was lost"))
    )
    assert network_window.getch() == ord("x")
    assert network_window.getch() == ord("y")
    assert not client._deferred_modal_keys


def test_remote_player_equip_sync_ignores_unchanged_values(ui_modules):
    calls = []
    screens = ui_modules.network_screens.NetworkScreens.__new__(
        ui_modules.network_screens.NetworkScreens
    )
    screens.client = SimpleNamespace(
        name="Tester",
        perform_action=lambda kind, **payload: calls.append((kind, payload)),
    )
    screens.data = ui_modules.data
    screens.entities = ui_modules.entities

    player = screens._new_player({
        "x": 1, "y": 2, "name": "Tester",
        "inventory": [], "weapon": "sword", "tool": "hatchet",
        "crop": "wheat",
    })
    assert calls == []

    player.equipped_weapon = player.equipped_weapon
    player.equipped_weapon = "bow"
    player.equipped_weapon = "bow"

    assert calls == [("equip", {"item": "bow"})]


def test_theme_tile_tables_have_matching_coverage(ui_modules):
    theme = importlib.import_module("theme")

    assert set(theme._STYLE) == set(theme.GLYPH_PIXEL)
    assert set(theme._STYLE) == set(theme.GLYPH_CLASSIC)


@pytest.mark.parametrize(
    ("kind", "screen_name"),
    [
        ("inventory", "inventory_screen"),
        ("cooking", "cooking_screen"),
        ("skills", "skills_screen"),
        ("livestock", "livestock_screen"),
        ("interact", "interaction_screen"),
    ],
)
def test_all_network_modal_screens_share_one_lifecycle(
        ui_modules, kind, screen_name):
    events = []
    raw_window = object()
    previous_window = object()
    state = {"snapshot": "ready"}
    client = SimpleNamespace(
        _modal_window=previous_window,
        pump_messages=lambda: events.append("pump"),
        restore_modal_input=lambda: events.append("restore"),
    )
    network_screens = ui_modules.network_screens.NetworkScreens.__new__(
        ui_modules.network_screens.NetworkScreens
    )
    network_screens.client = client
    network_screens.active = False
    network_screens.state = state
    network_screens.refresh = lambda: events.append("refresh")
    network_screens.perform = (
        lambda command, **payload: events.append(("perform", command, payload))
    )

    def enter_screen(window, received_state):
        assert isinstance(window, ui_modules.network_screens.NetworkWindow)
        assert window._window is raw_window
        assert received_state is state
        assert network_screens.active is True
        assert client._modal_window is raw_window
        events.append(("screen", screen_name))
        return "closed"

    screen_functions = {
        name: enter_screen
        for name in (
            "inventory_screen", "cooking_screen", "skills_screen",
            "livestock_screen", "interaction_screen",
        )
    }
    network_screens.screens = SimpleNamespace(**screen_functions)

    result = network_screens.run(raw_window, kind)

    expected = ["refresh"]
    if kind == "livestock":
        expected.extend([
            ("perform", "livestock", {"action": "list"}),
            "refresh",
        ])
    expected.extend([("screen", screen_name), "pump", "refresh", "restore"])
    assert events == expected
    assert result is None
    assert network_screens.active is False
    assert client._modal_window is previous_window


def test_modal_lifecycle_restores_previous_window_when_screen_raises(ui_modules):
    events = []
    previous_window = object()
    client = SimpleNamespace(
        _modal_window=previous_window,
        pump_messages=lambda: events.append("pump"),
        restore_modal_input=lambda: events.append("restore"),
    )
    network_screens = ui_modules.network_screens.NetworkScreens.__new__(
        ui_modules.network_screens.NetworkScreens
    )
    network_screens.client = client
    network_screens.active = True
    network_screens.state = {}
    network_screens.refresh = lambda: events.append("refresh")

    def broken_screen(_window, _state):
        assert network_screens.active is True
        assert client._modal_window is not previous_window
        raise RuntimeError("screen failed")

    network_screens.screens = SimpleNamespace(inventory_screen=broken_screen)

    with pytest.raises(RuntimeError, match="screen failed"):
        network_screens.run(object(), "inventory")

    assert events == ["refresh", "restore"]
    assert network_screens.active is True
    assert client._modal_window is previous_window

