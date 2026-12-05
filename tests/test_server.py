"""Focused unit tests for the network server.

Run from the repository root with:
    python -m pytest -q
"""
import json
import sys
from pathlib import Path

import pytest

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
sys.path.insert(0, str(SERVER_DIR))

import server as server_module  # noqa: E402


class FakeTransport:
    def get_write_buffer_size(self):
        return 0


class FakeWriter:
    def __init__(self):
        self.transport = FakeTransport()
        self.messages = []
        self.closed = False

    def write(self, data):
        self.messages.extend(
            json.loads(line)
            for line in data.decode("utf-8").splitlines()
            if line
        )

    def close(self):
        self.closed = True


@pytest.fixture
def game():
    # GameServer creates a fresh world and keeps all state in this instance.
    return server_module.GameServer(tick=0.01)


@pytest.fixture
def session(game):
    writer = FakeWriter()
    return game.join("Tester", writer, half_w=10, half_h=8)


def test_server_exposes_entity_module_for_server_side_helpers():
    assert server_module.entities.Entity is not None


def test_new_player_receives_only_the_normal_starting_inventory():
    player = server_module.Player(10, 10)

    assert player.gold == 10
    assert player.inventory.stacks() == [("potion", 1), ("sword", 1)]
    assert player.inventory.count("king_blade") == 0
    assert player.inventory.count("bow") == 0
    assert player.inventory.count("hatchet") == 0

def test_player_view_keeps_personal_state_separate(game):
    shared_log = game.shared["log"]
    view_a = server_module.PlayerView(game.shared, player="A", log=[])
    view_b = server_module.PlayerView(game.shared, player="B", log=[])

    view_a["player"] = "A2"
    view_a["clock"] = 12
    view_a["log"].append("private")

    assert view_a["player"] == "A2"
    assert view_b["player"] == "B"
    assert game.shared["clock"] == 12
    assert view_a["log"] == ["private"]
    assert view_b["log"] == []
    assert game.shared["log"] is shared_log


def test_player_view_iteration_does_not_duplicate_shadowed_shared_keys():
    shared = {"world": object(), "clock": 10}
    view = server_module.PlayerView(
        shared, player="local", clock=20, log=[],
    )

    keys = list(view)

    assert keys == ["world", "clock", "player", "log"]
    assert len(view) == len(keys)
    assert dict(view) == {
        "world": shared["world"], "clock": 20, "player": "local", "log": [],
    }


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ({"dx": 1, "dy": 0}, (1, 0)),
        ({"dx": -1, "dy": 1}, (-1, 1)),
        ({"dx": 0, "dy": -1}, (0, -1)),
        ({"dx": 0, "dy": 0}, None),
        ({"dx": 2, "dy": 0}, None),
        ({"dx": True, "dy": 0}, None),
        ({"dx": 1, "dy": "0"}, None),
        ({}, None),
    ],
)
def test_direction_validation(message, expected):
    assert server_module.GameServer._dir(message) == expected


def test_join_places_players_on_distinct_cells(game):
    first = game.join("One", FakeWriter(), 10, 8)
    second = game.join("Two", FakeWriter(), 10, 8)

    assert first.level is second.level
    assert first.player is not second.player
    assert (first.player.x, first.player.y) != (second.player.x, second.player.y)
    assert game.players_on(first.level) == [first, second]


def test_leave_and_rejoin_restores_same_player(game):
    writer = FakeWriter()
    original = game.join("Reconnect", writer, 10, 8)
    player = original.player
    player.gold += 17

    game.leave(original)

    assert "Reconnect" not in game.sessions
    assert "Reconnect" in game.offline

    restored = game.join("Reconnect", FakeWriter(), 10, 8)
    assert restored.player is player
    assert restored.player.gold == player.gold
    assert "Reconnect" not in game.offline


def test_unknown_command_returns_error_and_ack(game, session):
    session.writer.messages.clear()

    game.handle(session, {"t": "does_not_exist", "req_id": "req-7"})

    messages = session.writer.messages
    assert messages[0]["t"] == "error"
    assert messages[1] == {"t": "ack", "req_id": "req-7"}


def test_interact_boolean_index_selects_first_nearby_entity(game, session, monkeypatch):
    first = server_module.entities.Entity(
        1, 1, "a", "First", 1, (0, 0), kind="animal",
    )
    second = server_module.entities.Entity(
        2, 1, "b", "Second", 1, (0, 0), kind="animal",
    )
    selected = []
    monkeypatch.setattr(game, "adjacent_entities", lambda _session: [first, second])
    monkeypatch.setattr(
        game, "send_entity_info",
        lambda _session, target: selected.append(target),
    )
    player = session.player
    session.level.grid[player.y][player.x] = server_module.GRASS

    game.act_interact(session, {"index": True})

    assert selected == [first]


def test_chat_is_trimmed_and_limited_to_200_chars(game):
    writer = FakeWriter()
    session = game.join("ChatUser", writer, 10, 8)
    writer.messages.clear()

    game.act_chat(session, {"text": "  " + "x" * 250 + "  "})

    assert writer.messages == [{
        "t": "chat",
        "from": "ChatUser",
        "text": "x" * 200,
    }]


def test_cooldown_acknowledges_without_running_action(game, session, monkeypatch):
    session.writer.messages.clear()
    session.last_action["wait"] = server_module.time.monotonic()

    called = False

    def unexpected_action(_session, _message):
        nonlocal called
        called = True

    monkeypatch.setattr(game, "act_wait", unexpected_action)

    game.handle(session, {"t": "wait", "req_id": "cooldown-1"})

    assert called is False
    error = session.writer.messages[0]
    assert error["t"] == "error"
    assert error["code"] == "cooldown"
    assert error["req_id"] == "cooldown-1"
    assert 0 < error["retry_after"] <= server_module.DEFAULT_COOLDOWN
    assert "Подожди ещё" in error["text"]
    assert {"t": "ack", "req_id": "cooldown-1"} in session.writer.messages



def test_update_villagers_records_population_and_roles(game):
    profiler = server_module.ServerProfiler()
    expected = [
        entity for entity in game.world.entities
        if entity.hp > 0 and getattr(entity, "profession", None)
    ]

    server_module.update_villagers(game.shared, profiler)

    assert profiler.counters["villager_sample_ticks"] == 1
    assert profiler.counters["villager_population_sum"] == len(expected)
    role_total = sum(
        value for name, value in profiler.counters.items()
        if name.startswith("villager_role_") and name.endswith("_sum")
    )
    assert role_total == len(expected)



def test_resize_updates_session_viewport_and_clamps_values(game, session):
    game.handle(session, {"t": "resize", "half_w": 500, "half_h": -10})

    assert session.half_w == server_module.MAX_HALF_W
    assert session.half_h == 5
    state = next(message for message in session.writer.messages
                 if message.get("t") == "state")
    rows = state["view"]["rows"]
    assert len(rows) <= 2 * session.half_h + 1
    assert all(len(row) <= 2 * session.half_w + 1 for row in rows)


def test_resize_is_allowed_for_dead_players_and_not_rate_limited(game, session):
    session.player.hp = 0

    game.handle(session, {"t": "resize", "half_w": 12, "half_h": 9})
    game.handle(session, {"t": "resize", "half_w": 15, "half_h": 11})

    assert session.half_w == 15
    assert session.half_h == 11


def test_resize_ignores_boolean_and_non_integer_dimensions(game, session):
    original = (session.half_w, session.half_h)

    game.act_resize(session, {"half_w": True, "half_h": "18"})

    assert (session.half_w, session.half_h) == original



def test_state_packet_contains_authoritative_session_mode_and_combat_turn(game, session):
    session.view["mode"] = "combat"
    session.view["combat_turn"] = 7

    packet = game.build_state(session)

    assert packet["mode"] == "combat"
    assert packet["combat_turn"] == 7



def test_visibility_cache_can_be_invalidated_for_changed_level(game, session):
    session.vis_cache = (
        session.level, session.player.x, session.player.y, {(session.player.x, session.player.y)}
    )

    game.invalidate_visibility(session.level)

    assert session.vis_cache is None


@pytest.mark.parametrize(
    "angle", [float("nan"), float("inf"), "90", True, 10 ** 400],
)
def test_invalid_attack_angle_is_rejected(game, session, monkeypatch, angle):
    called = []
    monkeypatch.setattr(
        server_module, "aim_preview",
        lambda *_args: called.append(True),
    )

    game.act_attack(session, {"angle": angle})

    assert called == []


def test_ping_and_chat_do_not_build_full_state_snapshots(game, session):
    session.writer.messages.clear()

    game.handle(session, {"t": "ping"})
    assert session.writer.messages == [{"t": "pong"}]

    session.writer.messages.clear()
    game.handle(session, {"t": "chat", "text": "hello"})
    assert any(message.get("t") == "chat" for message in session.writer.messages)
    assert not any(message.get("t") == "state" for message in session.writer.messages)


def test_action_result_is_correlated_and_sent_before_ack(game, session, monkeypatch):
    session.writer.messages.clear()
    monkeypatch.setattr(
        game, "act_wait",
        lambda current, _message: current.view["log"].append("Действие выполнено."),
    )

    game.handle(session, {"t": "wait", "req_id": "Tester:9"})

    result_index = next(
        i for i, message in enumerate(session.writer.messages)
        if message.get("t") == "result"
    )
    ack_index = next(
        i for i, message in enumerate(session.writer.messages)
        if message.get("ack") == "Tester:9"
        or (message.get("t") == "ack" and message.get("req_id") == "Tester:9")
    )
    assert session.writer.messages[result_index] == {
        "t": "result", "req_id": "Tester:9", "text": "Действие выполнено."
    }
    assert result_index < ack_index


def test_tick_flushes_sessions_even_when_a_subsystem_fails(game, session, monkeypatch):
    session.writer.messages.clear()

    def broken_clock(_state):
        raise RuntimeError("simulated clock failure")

    monkeypatch.setattr(server_module, "advance_day_clock", broken_clock)

    game.tick()

    assert any(message.get("t") == "state" for message in session.writer.messages)


def test_seen_cells_survive_disconnect_and_reconnect(game):
    writer = FakeWriter()
    session = game.join("FogUser", writer, 10, 8)
    seen = {"world": {(2, 3), (4, 5)}}
    session.seen = seen

    game.leave(session)
    restored = game.join("FogUser", FakeWriter(), 10, 8)

    assert restored.seen is seen



def test_client_and_server_protocol_documents_are_identical():
    root = Path(__file__).resolve().parents[1]
    client_protocol = (root / "client" / "PROTOCOL.md").read_text(encoding="utf-8")
    server_protocol = (root / "server" / "PROTOCOL.md").read_text(encoding="utf-8")

    assert client_protocol == server_protocol



def test_rate_limit_also_applies_to_unknown_commands(game, session):
    session.writer.messages.clear()

    for _ in range(41):
        game.handle(session, {"t": "not_a_real_command"})

    assert len(session.writer.messages) == 40
    assert all(message.get("t") == "error" for message in session.writer.messages)


def test_owned_livestock_is_filtered_by_explicit_network_account(game):
    alice = game.join("AliceFarm", FakeWriter(), 5, 5)
    bob = game.join("BobFarm", FakeWriter(), 5, 5)
    game.world.entities.clear()

    alice_animal = server_module.entities.Entity(
        10, 10, "c", "Корова Алисы", 5, (1, 1), kind="livestock",
    )
    alice_animal.owner_account = alice.name
    bob_animal = server_module.entities.Entity(
        11, 10, "c", "Корова Боба", 5, (1, 1), kind="livestock",
    )
    bob_animal.owner_account = bob.name
    game.world.entities.extend((alice_animal, bob_animal))

    assert server_module.husbandry.owned_livestock(alice.view) == [alice_animal]
    assert server_module.husbandry.owned_livestock(
        alice.view, account=bob.name,
    ) == [bob_animal]
    assert server_module.husbandry.owned_livestock(bob.view) == [bob_animal]


def test_owned_livestock_keeps_single_player_net_id_compatibility(game):
    player = server_module.Player(10, 10)
    player.net_id = 7
    local_animal = server_module.entities.Entity(
        10, 11, "c", "Домашнее животное", 5, (1, 1), kind="livestock",
    )
    local_animal.owner_net_id = 7
    other_animal = server_module.entities.Entity(
        11, 11, "c", "Чужое животное", 5, (1, 1), kind="livestock",
    )
    other_animal.owner_net_id = 8
    game.world.entities.clear()
    game.world.entities.extend((local_animal, other_animal))
    view = server_module.PlayerView(game.shared, player=player)

    assert server_module.husbandry.owned_livestock(view) == [local_animal]


def test_session_send_closes_writer_after_write_failure(game):
    class BrokenWriter(FakeWriter):
        def write(self, data):
            raise ConnectionError("peer disconnected")

    writer = BrokenWriter()
    session = game.join("BrokenConnection", writer, 5, 5)

    session.send({"t": "ping"})

    assert session.closed
    assert writer.closed



def test_network_livestock_purchase_assigns_owner_when_created(
    game, session, monkeypatch,
):
    session.player.gold = 10000
    monkeypatch.setattr(
        server_module.husbandry, "_player_village",
        lambda *_args: (1, 1, 20, 20),
    )
    monkeypatch.setattr(
        server_module.husbandry, "_free_animal_tile",
        lambda *_args: (session.player.x + 5, session.player.y + 5),
    )
    livestock_id = next(iter(server_module.LIVESTOCK))
    existing_ids = {id(entity) for entity in game.world.entities}

    game.act_livestock(session, {"action": "buy", "kind": livestock_id})

    created = [
        entity for entity in game.world.entities
        if id(entity) not in existing_ids and entity.kind == "livestock"
    ]
    assert len(created) == 1
    animal = created[0]
    assert animal.owner_account == session.name
    assert animal.owner_name == session.name
    assert server_module.husbandry.owned_livestock(
        session.view, account=session.name,
    ) == [animal]
