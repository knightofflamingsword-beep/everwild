#!/usr/bin/env python3
"""Сетевой клиент игры (curses) с оригинальной отрисовкой игры.

Запуск: python3 client.py [host] [port] [--name Имя] [--game-dir ПАПКА]
Карта, HUD, меню и диалоги используют оригинальные render.py, theme.py, ui.py и screens.py.
"""
import argparse
from collections import deque
import curses
import json
import os
import importlib
from pathlib import Path
import queue
import socket
import sys
import threading
import time

os.environ.setdefault('ESCDELAY', '25')

MIN_H, MIN_W = 18, 60
LOG_KEEP = 80
UI_POLL_INTERVAL_MS = 50
PROTOCOL_VERSION = 1
MAX_CHAT_LENGTH = 200
MIN_VIEW_HALF, MAX_VIEW_HALF = 5, 40
# This is a file manifest, not package __all__: --ui-dir also supports flat
# external UI bundles that may not contain an importable package initializer.
REQUIRED_UI_FILES = (
    'config.py', 'data.py', 'entities.py', 'inventory.py', 'leveling.py',
    'logic.py', 'mechanics.py', 'render.py', 'screens.py', 'theme.py',
    'ui.py', 'village_sim.py', 'actions.py',
)


def viewport_half_size(rows, cols):
    """Return an odd server viewport that fits the client's rendered map area."""
    map_width = max(1, (int(cols) - 1) // 2)
    map_height = max(1, int(rows) - 2)
    half_w = max(MIN_VIEW_HALF, min(MAX_VIEW_HALF, (map_width - 1) // 2))
    half_h = max(MIN_VIEW_HALF, min(MAX_VIEW_HALF, (map_height - 1) // 2))
    return half_w, half_h

MOVES = {
    curses.KEY_UP: (0, -1), ord('w'): (0, -1), ord('k'): (0, -1), ord('ц'): (0, -1),
    curses.KEY_DOWN: (0, 1), ord('s'): (0, 1), ord('j'): (0, 1), ord('ы'): (0, 1),
    curses.KEY_LEFT: (-1, 0), ord('a'): (-1, 0), ord('h'): (-1, 0), ord('ф'): (-1, 0),
    curses.KEY_RIGHT: (1, 0), ord('d'): (1, 0), ord('l'): (1, 0), ord('в'): (1, 0),
    curses.KEY_HOME: (-1, -1), curses.KEY_PPAGE: (1, -1),
    curses.KEY_END: (-1, 1), curses.KEY_NPAGE: (1, 1),
}
ATTACKS = {
    ord('W'): (0, -1), ord('K'): (0, -1), ord('Ц'): (0, -1),
    ord('S'): (0, 1), ord('J'): (0, 1), ord('Ы'): (0, 1),
    ord('A'): (-1, 0), ord('H'): (-1, 0), ord('Ф'): (-1, 0),
    ord('D'): (1, 0), ord('L'): (1, 0), ord('В'): (1, 0),
    ord('Y'): (-1, -1), ord('U'): (1, -1), ord('B'): (-1, 1), ord('N'): (1, 1),
    ord('Й'): (-1, -1), ord('У'): (1, -1), ord('Я'): (-1, 1), ord('С'): (1, 1),
}
KEYS_OK = (10, 13, curses.KEY_ENTER, ord(' '))

HELP = ('Стрелки/wasd ход · Shift+направление атака · t взаимодействие · '
        'f прицел · i рюкзак · b навыки · m ферма · c готовка · Enter чат · q выход')

def load_visual_runtime(ui_dir_arg=None):
    """Loads the self-contained client UI package (not the full game source)."""
    candidates = []
    if ui_dir_arg:
        candidates.append(Path(ui_dir_arg).expanduser())
    if os.environ.get('CLIENT_UI_DIR'):
        candidates.append(Path(os.environ['CLIENT_UI_DIR']).expanduser())
    here = Path(__file__).resolve().parent
    candidates.extend((here / 'client_ui', here / 'game', Path.cwd()))
    ui_dir = next((
        p.resolve() for p in candidates
        if all((p / filename).is_file() for filename in REQUIRED_UI_FILES)
    ), None)
    if ui_dir is None:
        required = ', '.join(REQUIRED_UI_FILES)
        raise FileNotFoundError(
            'Не найден полный пакет client_ui. Обязательные файлы: '
            f'{required}. Распакуй пакет рядом с client.py или укажи --ui-dir.')
    # Keep adapter modules (client/) and their UI dependencies on sys.path in
    # deterministic order, even when loaded by an external launcher.
    client_dir_text = str(here)
    if client_dir_text in sys.path:
        sys.path.remove(client_dir_text)
    sys.path.insert(0, client_dir_text)
    ui_dir_text = str(ui_dir)
    if ui_dir_text in sys.path:
        sys.path.remove(ui_dir_text)
    sys.path.insert(0, ui_dir_text)
    importlib.invalidate_caches()
    config = importlib.import_module('config')
    config.setup_locale()
    visual = importlib.import_module('network_render')
    # Validate modal UI dependencies during startup instead of Client.__init__.
    importlib.import_module('network_screens')
    return visual



class Net:
    """Сокет + поток чтения; сообщения сервера попадают в очередь."""

    def __init__(self, host, port):
        self.sock = socket.create_connection((host, port), timeout=10)
        self.sock.settimeout(None)
        self.inbox = queue.Queue()
        self.lock = threading.Lock()
        self._closed = False
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        try:
            for line in self.sock.makefile('r', encoding='utf-8'):
                try:
                    self.inbox.put(json.loads(line))
                except json.JSONDecodeError:
                    pass
        except (OSError, UnicodeDecodeError):
            pass
        finally:
            self.inbox.put({'t': '_closed'})

    def send(self, **msg):
        data = (json.dumps(msg, ensure_ascii=False) + '\n').encode()
        try:
            with self.lock:
                if self._closed:
                    return
                self.sock.sendall(data)
        except OSError:
            self.inbox.put({'t': '_closed'})

    def close(self):
        """Close the transport once and unblock the background reader."""
        with self.lock:
            if self._closed:
                return
            self._closed = True
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass


class Client:
    def __init__(self, net, name, visual):
        self.net, self.name = net, name
        self.visual = visual
        self.palette = None
        self.welcome = None
        self.protocol_error = None
        self.state = None
        self.render_state = None
        self.log = ['Добро пожаловать!']
        self.pending = None      # 'tool' | 'farm' | 'fertilize' — ждём направление
        self.aim_angle = None
        self.last_angle = 0
        self.show_range = True
        self.chat = None         # строка ввода чата или None
        self.farm = None
        self.village_data = None
        self.active_village_id = 0
        self.closed = False
        self.colors = {}
        self._request_seq = 0
        self._acked_requests = set()
        self._action_events = None
        self._active_req_id = None
        self._modal_window = None
        self._deferred_modal_keys = deque()
        self._last_ping = time.monotonic()
        from network_screens import NetworkScreens
        self.screen_ui = NetworkScreens(self)

    # ---------- Сообщения сервера ----------
    def add_log(self, line):
        self.log.append(line)
        del self.log[:-LOG_KEEP]
        if self.render_state is not None:
            self.render_state['log'] = self.log[-LOG_KEEP:]

    def get_render_state(self):
        if self.render_state is None and self.state is not None:
            self.render_state = self.visual.build_render_state(self.state, self.log)
        elif self.render_state is not None:
            self.render_state['log'] = self.log[-LOG_KEEP:]
        return self.render_state

    def _refresh_screen_ui(self):
        """Refresh the modal snapshot only while it owns the UI loop.

        The main map draw loop is suspended while a modal screen runs, so the
        two state adapters are never rebuilt concurrently for the same frame.
        """
        screen_ui = self.screen_ui
        if screen_ui is not None and getattr(screen_ui, 'active', False):
            screen_ui.refresh()

    def on_message(self, m):
        t = m.get('t')
        if t == 'welcome':
            version = m.get('version')
            if version != PROTOCOL_VERSION:
                self.protocol_error = (
                    f'Несовместимая версия протокола: сервер v{version}, '
                    f'клиент поддерживает v{PROTOCOL_VERSION}.'
                )
                self.add_log('! ' + self.protocol_error)
                self.closed = True
                close = getattr(getattr(self, 'net', None), 'close', None)
                if close is not None:
                    close()
                return
            self.welcome = m
        elif t == 'state':
            self.state = m
            self.render_state = None
            if m.get('ack') is not None:
                self._acked_requests.add(m['ack'])
            self._refresh_screen_ui()
        elif t == 'ack':
            if m.get('req_id') is not None:
                self._acked_requests.add(m['req_id'])
        elif t == 'log':
            if self._action_events is not None:
                self._action_events.append({'t': 'log', 'lines': list(m.get('lines') or [])})
            for line in m.get('lines') or []:
                self.add_log(line)
        elif t == 'chat':
            self.add_log(f'<{m["from"]}> {m["text"]}')
        elif t == 'info':
            self.add_log(m['text'])
        elif t == 'error':
            self.add_log('! ' + m['text'])
            if (self._action_events is not None
                    and m.get('req_id') == self._active_req_id):
                self._action_events.append(m)
        elif t == 'entity':
            if self._action_events is not None:
                self._action_events.append(m)
            bits = [m['name'], f'HP {m["hp"]}/{m["maxhp"]}']
            if m.get('job'):
                bits.append(m['job'])
            if m.get('task'):
                bits.append(m['task'])
            if m.get('cargo'):
                bits.append('груз: ' + ', '.join(f'{self.item_name(k)} x{v}'
                                                 for k, v in m['cargo'].items()))
            self.add_log(' · '.join(bits))
        elif t == 'result':
            if (self._action_events is not None
                    and m.get('req_id') == self._active_req_id):
                self._action_events.append(m)
        elif t == 'shop':
            if self._action_events is not None:
                self._action_events.append(m)
        elif t == 'livestock':
            self.farm = m
            self._refresh_screen_ui()
            if self._action_events is not None:
                self._action_events.append(m)
        elif t == 'village':
            self.village_data = m
            self._refresh_screen_ui()
            if self._action_events is not None:
                self._action_events.append(m)
        elif t == 'dialog':
            if self._action_events is not None:
                self._action_events.append(m)
            if m.get('text'):
                self.add_log(f'{m.get("name", "Житель")}: «{m["text"]}»')
        elif t == 'dialog_end':
            if self._action_events is not None:
                self._action_events.append(m)
        elif t == '_closed':
            self.closed = True

    def keepalive(self):
        """Send a keepalive ping even while a modal screen owns the UI loop."""
        now = time.monotonic()
        if now - getattr(self, '_last_ping', now) >= 30.0:
            self.net.send(t='ping')
            self._last_ping = now

    def pump_messages(self):
        """Consume queued messages and maintain the connection on every UI loop."""
        self.keepalive()
        while True:
            try:
                message = self.net.inbox.get_nowait()
            except queue.Empty:
                break
            self.on_message(message)

    def _poll_modal_input(self):
        """Handle terminal resize while an action waits for its server ack.

        Non-resize keys are preserved for the modal screen's next getch() call.
        """
        window = getattr(self, '_modal_window', None)
        if window is None:
            return
        try:
            # Poll without blocking, then restore the game's short input timeout.
            # nodelay(False) would switch to an infinite wait (-1 ms), starving
            # the main loop and modal message pump of incoming network updates.
            window.timeout(0)
            try:
                key = window.getch()
            finally:
                window.timeout(UI_POLL_INTERVAL_MS)
        except (AttributeError, curses.error):
            return
        if key == curses.ERR:
            return
        if key == curses.KEY_RESIZE:
            try:
                self.resize_viewport(*window.getmaxyx())
            except (AttributeError, curses.error, TypeError, ValueError):
                pass
        else:
            self._deferred_modal_keys.append(key)

    def restore_modal_input(self):
        """Return unread modal keys to curses before the modal screen exits."""
        keys = getattr(self, '_deferred_modal_keys', None)
        if not keys:
            return
        pending = list(keys)
        keys.clear()
        for key in reversed(pending):
            try:
                curses.ungetch(key)
            except curses.error:
                self.add_log('! Не удалось вернуть отложенный ввод терминала.')

    def perform_action(self, kind, **payload):
        """Send one modal-screen action and wait for its matching server ack.

        This method is UI-thread-only and intentionally non-reentrant. The
        socket reader only enqueues messages; this call consumes them itself.
        The active modal window is polled without blocking so KEY_RESIZE is
        handled promptly and ordinary keys are preserved for the next getch().
        """
        self._request_seq += 1
        req_id = f'{self.name}:{self._request_seq}'
        self._acked_requests.discard(req_id)
        self._action_events = []
        self._active_req_id = req_id
        self.net.send(t=kind, req_id=req_id, **payload)
        deadline = time.monotonic() + 2.5
        while req_id not in self._acked_requests and not self.closed:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.add_log('! Сервер не подтвердил действие. Проверь соединение.')
                break
            try:
                message = self.net.inbox.get(timeout=min(0.10, remaining))
            except queue.Empty:
                self._poll_modal_input()
                continue
            self.on_message(message)
            if req_id not in self._acked_requests:
                self._poll_modal_input()
        self._acked_requests.discard(req_id)
        events = self._action_events or []
        self._action_events = None
        self._active_req_id = None
        self._refresh_screen_ui()
        return events

    def item_name(self, item_id):
        return self.welcome['items'].get(item_id, {}).get('name', item_id)

    def resize_viewport(self, rows, cols):
        """Ask the server for a map window matching the current terminal size."""
        half_w, half_h = viewport_half_size(rows, cols)
        self.net.send(t='resize', half_w=half_w, half_h=half_h)

    # ---------- Ввод ----------
    def key(self, key, scr=None):
        send = self.net.send
        if self.chat is not None:
            if key in (10, 13, curses.KEY_ENTER, '\n', '\r'):
                if self.chat.strip():
                    send(t='chat', text=self.chat)
                self.chat = None
            elif key in (27, '\x1b'):
                self.chat = None
            elif key in (curses.KEY_BACKSPACE, 127, 8, '\b', '\x7f'):
                self.chat = self.chat[:-1]
            elif isinstance(key, str) and len(key) == 1 and key.isprintable() and len(self.chat) < MAX_CHAT_LENGTH:
                self.chat += key
            elif isinstance(key, int) and 32 <= key < 127 and len(self.chat) < MAX_CHAT_LENGTH:
                try:
                    self.chat += chr(key)
                except ValueError:
                    pass
            return
        if isinstance(key, str):
            if len(key) != 1:
                return
            key = ord(key)
        if self.aim_angle is not None:
            state = self.get_render_state()
            step = 15 if self.visual.is_ranged(state['player']) else 45
            if key in (27, ord('q'), ord('x')):
                self.aim_angle = None
            elif key in (curses.KEY_LEFT, ord('a'), ord('h')):
                self.aim_angle = (self.aim_angle - step) % 360
            elif key in (curses.KEY_RIGHT, ord('d'), ord('l')):
                self.aim_angle = (self.aim_angle + step) % 360
            elif key in (*KEYS_OK, ord('f')):
                self.last_angle = self.aim_angle
                send(t='attack', angle=self.aim_angle)
                self.aim_angle = None
            return
        if self.pending:
            action, self.pending = self.pending, None
            if key in MOVES:
                send(t=action, dx=MOVES[key][0], dy=MOVES[key][1])
            return
        if key in MOVES:
            send(t='move', dx=MOVES[key][0], dy=MOVES[key][1])
        elif key in ATTACKS:
            send(t='attack', dx=ATTACKS[key][0], dy=ATTACKS[key][1])
        elif key == ord('t') and scr is not None:
            self.screen_ui.run(scr, 'interact')
        elif key == ord('.'):
            send(t='wait')
        elif key == ord('p'):
            send(t='use', item='potion')
        elif key == ord('e'):
            send(t='use', item='meat')
        elif key == ord('r'):
            send(t='respawn')
        elif key == ord('i') and scr is not None:
            self.screen_ui.run(scr, 'inventory')
        elif key == ord('c') and scr is not None:
            self.screen_ui.run(scr, 'cooking')
        elif key == ord('b') and scr is not None:
            self.screen_ui.run(scr, 'skills')
        elif key == ord('m') and scr is not None:
            self.screen_ui.run(scr, 'livestock')
        elif key == ord('f'):
            state = self.get_render_state()
            angle = self.visual.auto_aim_angle(state, self.last_angle)
            if not self.visual.is_ranged(state['player']):
                angle = (round(angle / 45) * 45) % 360
            self.aim_angle = angle
        elif key == ord('v'):
            self.show_range = not self.show_range
            self.add_log('Радиус атаки: ' + ('вкл.' if self.show_range else 'выкл.'))
        elif key == ord('g'):
            self.pending = 'tool'
        elif key == ord('z'):
            self.pending = 'farm'
        elif key == ord('n'):
            self.pending = 'fertilize'
        elif key == ord(' '):
            self.add_log('В сетевой игре паузу может устанавливать только сервер.')
        elif key in (10, 13, curses.KEY_ENTER):
            self.chat = ''

    # ---------- Отрисовка ----------
    def put(self, scr, y, x, text, attr=0):
        h, w = scr.getmaxyx()
        if 0 <= y < h and 0 <= x < w - 1:
            try:
                scr.addstr(y, x, text[:w - x - 1], attr)
            except curses.error:
                pass

    def draw(self, scr):
        h, w = scr.getmaxyx()
        if h < MIN_H or w < MIN_W:
            scr.erase()
            self.put(scr, 0, 0, f'Увеличь окно терминала (минимум {MIN_W}x{MIN_H}).')
            scr.refresh()
            return
        if not self.state or not self.welcome:
            scr.erase()
            self.put(scr, 0, 0, 'Подключение к игровому серверу...')
            for i, line in enumerate(self.log[-4:], 2):
                self.put(scr, i, 0, line)
            scr.refresh()
            return

        state = self.get_render_state()
        overlay = self.visual.make_overlay(
            state, aim_angle=self.aim_angle, show_range=self.show_range,
            tool_mode=self.pending == 'tool',
            farm_mode=self.pending == 'farm',
            fertilize_mode=self.pending == 'fertilize',
        )
        self.visual.draw_network_frame(
            scr, state, self.palette, overlay, refresh=False,
        )

        # Compact controls/status line; the event journal occupies the bottom rows.
        player = state.get('player')
        mode_hint = ('ПОГИБ: r — возродиться'
                     if getattr(player, 'hp', 1) <= 0 else HELP)
        self.put(scr, h - 2, 0, mode_hint, curses.A_DIM)
        # Keep the input cursor visible by following the tail of long messages.
        if self.chat is not None:
            try:
                scr.move(h - 1, 0)
                scr.clrtoeol()
            except (curses.error, AttributeError):
                pass
            visible = (self.chat + '_')[-max(1, w - 3):]
            self.put(scr, h - 1, 0, '> ' + visible, curses.A_BOLD)
        scr.refresh()

    # ---------- Главный цикл ----------
    def run(self, scr):
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        scr.timeout(UI_POLL_INTERVAL_MS)
        scr.keypad(True)
        self.palette = self.visual.Palette()
        try:
            while not self.closed:
                self.pump_messages()
                self.draw(scr)
                try:
                    key = scr.get_wch()
                except curses.error:
                    key = -1
                if key == curses.KEY_RESIZE:
                    self.resize_viewport(*scr.getmaxyx())
                    continue
                if (key == ord('q') and self.chat is None
                        and not self.pending and self.aim_angle is None):
                    break
                if key == 27 and self.pending:
                    self.pending = None
                elif key != -1 and self.state:
                    self.key(key, scr)
            return self.closed
        finally:
            close = getattr(getattr(self, 'net', None), 'close', None)
            if close is not None:
                close()


def main():
    ap = argparse.ArgumentParser(description='Сетевой клиент игры')
    ap.add_argument('host', nargs='?', default='127.0.0.1')
    ap.add_argument('port', nargs='?', type=int, default=7777)
    ap.add_argument('--name', default=None)
    ap.add_argument('--ui-dir', '--game-dir', dest='ui_dir', default=None,
                    help='папка client_ui с оригинальными UI-модулями (по умолчанию рядом с client.py)')
    args = ap.parse_args()

    name = args.name if args.name else input('Имя персонажа: ').strip()
    if not name:
        sys.exit('Имя не может быть пустым.')
    try:
        visual = load_visual_runtime(args.ui_dir)
    except (FileNotFoundError, ImportError) as exc:
        sys.exit(f'Не удалось загрузить клиентский UI-пакет: {exc}')

    try:
        net = Net(args.host, args.port)
    except OSError as exc:
        sys.exit(f'Не удалось подключиться к {args.host}:{args.port}: {exc}')

    rows, cols = 40, 120
    try:
        size = os.get_terminal_size()
        rows, cols = size.lines, size.columns
    except OSError:
        pass
    half_w, half_h = viewport_half_size(rows, cols)
    net.send(t='hello', name=name, half_w=half_w, half_h=half_h)

    client = Client(net, name, visual)
    lost = curses.wrapper(client.run)
    if lost:
        reason = next((line for line in reversed(client.log)
                       if line.startswith('! ')), None)
        print(client.protocol_error or reason or 'Соединение с сервером потеряно.')


if __name__ == '__main__':
    main()
