"""TCP integration tests for the network server.

Run from the repository root:
    python -m pytest -q
"""
import asyncio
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
        self.messages.append(data)

    def close(self):
        self.closed = True


async def read_message(reader):
    line = await asyncio.wait_for(reader.readline(), timeout=3)
    assert line, "server closed the connection unexpectedly"
    return json.loads(line)


async def read_until(reader, message_type):
    """Read protocol events until the requested event type arrives."""
    while True:
        message = await read_message(reader)
        if message.get("t") == message_type:
            return message


async def connect_player(host, port, name):
    reader, writer = await asyncio.open_connection(host, port)
    writer.write((json.dumps({
        "t": "hello",
        "name": name,
        "half_w": 10,
        "half_h": 8,
    }) + "\n").encode("utf-8"))
    await writer.drain()

    welcome = await read_until(reader, "welcome")
    state = await read_until(reader, "state")
    return reader, writer, welcome, state


async def wait_for(predicate):
    async def poll():
        while not predicate():
            await asyncio.sleep(0.01)
    await asyncio.wait_for(poll(), timeout=3)




def test_attack_rejects_a_target_id_that_does_not_match_the_actual_hit(monkeypatch):
    game = server_module.GameServer(tick=10)
    session = game.join("LockedAttack", FakeWriter(), 10, 8)
    player = session.player
    target = server_module.entities.Entity(
        player.x + 1, player.y, "g", "Locked attack test", 10, (1, 1),
        kind="enemy",
    )
    session.level.entities.append(target)
    before = target.hp
    monkeypatch.setattr(
        server_module, "aim_preview",
        lambda _state, _angle: (set(), target),
    )

    game.act_attack(session, {
        "angle": 0,
        "target_id": "stale-or-different-target",
    })

    assert target.hp == before
    assert session.view["log"][-1] == (
        "Захваченная цель больше не находится на линии атаки."
    )


def test_entity_snapshot_exposes_stable_identity_when_target_moves():
    game = server_module.GameServer(tick=10)
    session = game.join("TargetIdentity", FakeWriter(), 10, 8)
    player = session.player
    target_x = min(player.x + 1, session.level.w - 1)
    target_y = player.y
    target = server_module.entities.Entity(
        target_x, target_y, "g", "Target identity test", 10, (1, 1),
        kind="enemy",
    )
    session.level.entities.append(target)

    first = game.build_state(session)
    first_entry = next(
        entity for entity in first["entities"]
        if entity["name"] == "Target identity test"
    )
    stable_id = first_entry["id"]

    target.x = max(0, target_x - 1)
    session.vis_cache = None
    second = game.build_state(session)
    second_entry = next(
        entity for entity in second["entities"]
        if entity["name"] == "Target identity test"
    )

    assert second_entry["id"] == stable_id
    assert second_entry["id"].startswith("world:enemy:g:Target identity test:")


def test_tcp_two_players_receive_welcome_state_and_pong():
    async def scenario():
        game = server_module.GameServer(tick=0.01)
        tcp_server = await asyncio.start_server(game.client, "127.0.0.1", 0)
        host, port = tcp_server.sockets[0].getsockname()[:2]
        writers = []

        try:
            r1, w1, welcome1, state1 = await connect_player(host, port, "Alice")
            writers.append(w1)
            r2, w2, welcome2, state2 = await connect_player(host, port, "Bob")
            writers.append(w2)

            assert welcome1["t"] == welcome2["t"] == "welcome"
            assert welcome1["version"] == server_module.PROTOCOL_VERSION
            assert welcome2["version"] == server_module.PROTOCOL_VERSION
            assert welcome1["id"] != welcome2["id"]
            assert state1["t"] == state2["t"] == "state"
            assert state1["me"]["name"] == "Alice"
            assert state2["me"]["name"] == "Bob"
            assert state1["level"]["place_name"]
            assert state2["level"]["place_name"]
            assert set(game.sessions) == {"Alice", "Bob"}

            w1.write(b'{"t":"ping"}\n')
            await w1.drain()
            pong = await read_until(r1, "pong")
            assert pong == {"t": "pong"}

            w2.write(b'{"t":"ping"}\n')
            await w2.drain()
            assert await read_until(r2, "pong") == {"t": "pong"}
        finally:
            for writer in writers:
                writer.close()
            await asyncio.gather(
                *(writer.wait_closed() for writer in writers),
                return_exceptions=True,
            )
            tcp_server.close()
            await tcp_server.wait_closed()

    asyncio.run(scenario())


def test_tcp_disconnect_and_reconnect_restores_player():
    async def scenario():
        game = server_module.GameServer(tick=0.01)
        tcp_server = await asyncio.start_server(game.client, "127.0.0.1", 0)
        host, port = tcp_server.sockets[0].getsockname()[:2]
        writers = []

        try:
            _reader, writer, _welcome, state = await connect_player(
                host, port, "ReconnectMe"
            )
            writers.append(writer)
            original_player = game.sessions["ReconnectMe"].player
            original_player.gold += 23
            original_gold = original_player.gold
            original_id = state["me"]["id"]

            writer.close()
            await writer.wait_closed()
            await wait_for(lambda: "ReconnectMe" not in game.sessions)
            assert "ReconnectMe" in game.offline

            _reader2, writer2, welcome2, state2 = await connect_player(
                host, port, "ReconnectMe"
            )
            writers.append(writer2)

            restored = game.sessions["ReconnectMe"].player
            assert restored is original_player
            assert restored.gold == original_gold
            assert state2["me"]["gold"] == original_gold
            assert welcome2["id"] != original_id
            assert "ReconnectMe" not in game.offline
        finally:
            for writer in writers:
                writer.close()
            await asyncio.gather(
                *(writer.wait_closed() for writer in writers),
                return_exceptions=True,
            )
            tcp_server.close()
            await tcp_server.wait_closed()

    asyncio.run(scenario())


def find_open_row(level, length=3):
    """Find a horizontal run of empty, walkable cells for deterministic tests."""
    for y in range(1, level.h - 1):
        for x in range(1, level.w - length - 1):
            cells = [(x + offset, y) for offset in range(length)]
            if all(
                server_module.walkable(level.grid, cx, cy)
                and server_module.entity_at(level.entities, cx, cy) is None
                for cx, cy in cells
            ):
                return cells
    raise AssertionError("could not find an open horizontal row")


async def send_command(writer, message):
    writer.write((json.dumps(message) + "\n").encode("utf-8"))
    await writer.drain()


def test_tcp_move_updates_player_and_is_visible_to_other_player():
    async def scenario():
        game = server_module.GameServer(tick=10)
        tcp_server = await asyncio.start_server(game.client, "127.0.0.1", 0)
        host, port = tcp_server.sockets[0].getsockname()[:2]
        writers = []

        try:
            r1, w1, _welcome1, _state1 = await connect_player(host, port, "Alice")
            writers.append(w1)
            r2, w2, _welcome2, _state2 = await connect_player(host, port, "Bob")
            writers.append(w2)

            alice = game.sessions["Alice"]
            bob = game.sessions["Bob"]
            (x, y), (_bx, _by), (_cx, _cy) = find_open_row(alice.level)
            alice.player.x, alice.player.y = x, y
            bob.player.x, bob.player.y = x + 2, y
            alice.vis_cache = bob.vis_cache = None

            await send_command(w1, {"t": "move", "dx": 1, "dy": 0, "req_id": "move-1"})
            moved_state = await read_until(r1, "state")

            assert moved_state["ack"] == "move-1"
            assert (moved_state["me"]["x"], moved_state["me"]["y"]) == (x + 1, y)

            # The next world update is broadcast to every connected player.
            game.tick()
            bob_state = await read_until(r2, "state")
            alice_view = next(p for p in bob_state["players"] if p["name"] == "Alice")
            assert (alice_view["x"], alice_view["y"]) == (x + 1, y)
        finally:
            for writer in writers:
                writer.close()
            await asyncio.gather(
                *(writer.wait_closed() for writer in writers),
                return_exceptions=True,
            )
            tcp_server.close()
            await tcp_server.wait_closed()

    asyncio.run(scenario())


def test_tcp_player_cannot_move_into_another_players_cell():
    async def scenario():
        game = server_module.GameServer(tick=10)
        tcp_server = await asyncio.start_server(game.client, "127.0.0.1", 0)
        host, port = tcp_server.sockets[0].getsockname()[:2]
        writers = []

        try:
            r1, w1, _welcome1, _state1 = await connect_player(host, port, "Alice")
            writers.append(w1)
            _r2, w2, _welcome2, _state2 = await connect_player(host, port, "Bob")
            writers.append(w2)

            alice = game.sessions["Alice"]
            bob = game.sessions["Bob"]
            (ax, ay), (bx, by), _ = find_open_row(alice.level)
            alice.player.x, alice.player.y = ax, ay
            bob.player.x, bob.player.y = bx, by
            alice.vis_cache = bob.vis_cache = None

            await send_command(w1, {
                "t": "move", "dx": 1, "dy": 0, "req_id": "blocked-move"
            })
            state = await read_until(r1, "state")

            assert state["ack"] == "blocked-move"
            assert (state["me"]["x"], state["me"]["y"]) == (ax, ay)
            assert (bob.player.x, bob.player.y) == (bx, by)
        finally:
            for writer in writers:
                writer.close()
            await asyncio.gather(
                *(writer.wait_closed() for writer in writers),
                return_exceptions=True,
            )
            tcp_server.close()
            await tcp_server.wait_closed()

    asyncio.run(scenario())


def test_tcp_chat_message_is_broadcast_to_both_players():
    async def scenario():
        game = server_module.GameServer(tick=10)
        tcp_server = await asyncio.start_server(game.client, "127.0.0.1", 0)
        host, port = tcp_server.sockets[0].getsockname()[:2]
        writers = []

        try:
            r1, w1, _welcome1, _state1 = await connect_player(host, port, "Alice")
            writers.append(w1)
            r2, w2, _welcome2, _state2 = await connect_player(host, port, "Bob")
            writers.append(w2)

            await send_command(w1, {
                "t": "chat", "text": "Hello, Bob!", "req_id": "chat-1"
            })

            alice_chat = await read_until(r1, "chat")
            bob_chat = await read_until(r2, "chat")
            expected = {"t": "chat", "from": "Alice", "text": "Hello, Bob!"}
            assert alice_chat == expected
            assert bob_chat == expected
        finally:
            for writer in writers:
                writer.close()
            await asyncio.gather(
                *(writer.wait_closed() for writer in writers),
                return_exceptions=True,
            )
            tcp_server.close()
            await tcp_server.wait_closed()

    asyncio.run(scenario())

def test_disconnect_preserves_death_and_penalizes_logout_only_near_threats():
    game = server_module.GameServer(tick=10)

    dead = game.join("DeadPlayer", FakeWriter(), 5, 5)
    dead.player.hp = 0
    dead.dead_at = 1.0  # An expired session timer must not leak into a new session.
    game.leave(dead)
    assert game.offline["DeadPlayer"][0].hp == 0

    restored = game.join("DeadPlayer", FakeWriter(), 5, 5)
    assert restored.player.hp == 0
    assert restored.dead_at is None
    game.tick()
    assert restored.player.hp == 0
    assert restored.dead_at is not None
    game.leave(restored)

    # Do not fake MODE_COMBAT: the network mode is still explore. A nearby
    # hostile with line of sight is the authoritative indication of danger.
    fighter = game.join("CombatLogout", FakeWriter(), 5, 5)
    (x, y), (enemy_x, enemy_y), _ = find_open_row(fighter.level)
    fighter.player.x, fighter.player.y = x, y
    fighter.level.entities.clear()
    enemy = server_module.entities.Entity(
        enemy_x, enemy_y, "E", "Враг", 10, (1, 2), kind="enemy",
    )
    fighter.level.entities.append(enemy)
    assert fighter.view["mode"] == server_module.MODE_EXPLORE
    assert server_module.threats_near(fighter.view) == [enemy]

    fighter.player.hp = 7
    game.leave(fighter)
    assert game.offline["CombatLogout"][0].hp == 0

    peaceful = game.join("PeacefulLogout", FakeWriter(), 5, 5)
    peaceful.level.entities.clear()
    peaceful.player.hp = 7
    assert server_module.threats_near(peaceful.view) == []
    game.leave(peaceful)
    assert game.offline["PeacefulLogout"][0].hp == 7


def test_dead_reconnect_moves_player_off_an_occupied_corpse_cell():
    game = server_module.GameServer(tick=10)
    session = game.join("CorpseCell", FakeWriter(), 5, 5)
    (x, y), _, _ = find_open_row(session.level)
    session.player.x, session.player.y = x, y
    session.player.hp = 0
    session.level.entities.clear()
    blocker = server_module.entities.Entity(
        x, y, "E", "Существо", 5, (1, 1), kind="enemy",
    )
    session.level.entities.append(blocker)
    game.leave(session)

    restored = game.join("CorpseCell", FakeWriter(), 5, 5)

    assert (restored.player.x, restored.player.y) != (x, y)
    assert server_module.entity_at(
        restored.level.entities, restored.player.x, restored.player.y
    ) is None


def test_story_quest_is_not_serialized_as_an_ordinary_quest():
    game = server_module.GameServer(tick=10)
    session = game.join("StoryPlayer", FakeWriter(), 5, 5)
    session.player.story_quest = {
        "id": "lost_caravan",
        "stage": "find_trader",
    }

    packet = game.build_state(session)

    assert packet["me"]["quest"] is None
    assert packet["me"]["story_quest"]["id"] == "lost_caravan"
    assert packet["me"]["story_quest"]["stage"] == "find_trader"

