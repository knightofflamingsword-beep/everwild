#!/usr/bin/env python3
"""Bridge the original single-player screens to the authoritative network server.

The functions in game/screens.py remain the source of all screen rendering.
Only their game-action callbacks are replaced with JSON commands.
"""
from __future__ import annotations

import curses
import time
import textwrap
from types import SimpleNamespace


class NetworkWindow:
    """Small curses-window proxy that pumps network messages during modal screens."""
    def __init__(self, client, window):
        self._client = client
        self._window = window

    def __getattr__(self, name):
        return getattr(self._window, name)

    def getch(self):
        # Original screens use blocking getch(). Keep their source unchanged while
        # allowing server ticks/chat/state to be consumed during an open screen.
        self._client.pump_messages()
        deferred = getattr(self._client, '_deferred_modal_keys', None)
        key = deferred.popleft() if deferred else self._window.getch()
        self._client.pump_messages()
        if key == curses.KEY_RESIZE:
            self._client.resize_viewport(*self._window.getmaxyx())
        return key


class ModalSession:
    """Own the shared lifecycle of one network-backed modal screen.

    Screens keep their own rendering and input loops. This context manager
    centralizes activation, snapshot refresh, message pumping, and input
    restoration so every modal follows the same open/close contract.
    """

    def __init__(self, screens, window):
        self.screens = screens
        self.client = screens.client
        self.window = window
        self.previous_window = None
        self.previous_active = False
        self._restored = False

    def __enter__(self):
        self.previous_window = getattr(self.client, '_modal_window', None)
        self.previous_active = self.screens.active
        self.client._modal_window = self.window
        self.screens.active = True
        try:
            self.screens.refresh()
        except BaseException:
            self._restore()
            raise
        return NetworkWindow(self.client, self.window)

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            if exc_type is None:
                self.client.pump_messages()
                self.screens.refresh()
        finally:
            self._restore()
        return False

    def _restore(self):
        if self._restored:
            return
        self._restored = True
        self.screens.active = self.previous_active
        self.client._modal_window = self.previous_window
        restore_input = getattr(self.client, 'restore_modal_input', None)
        if restore_input is not None:
            restore_input()


class NetworkScreens:
    def __init__(self, client):
        import config
        import data
        import entities
        import screens

        self.client = client
        self.active = False
        self.config = config
        self.data = data
        self.entities = entities
        self.screens = screens
        class NetworkEntity(entities.Entity):
            @property
            def attitude(entity_self):
                override = getattr(entity_self, '_network_attitude', None)
                return override if override else super(NetworkEntity, entity_self).attitude
        self.NetworkEntity = NetworkEntity
        self._orig_village_screen = screens.village_overview_screen
        self._orig_entity_info = screens._entity_info_screen
        self._install_hooks()
        self.state = None
        self.player = None

    # ----- Snapshot construction / in-place refresh -----
    def _new_player(self, me):
        class RemotePlayer(self.entities.Player):
            def __setattr__(player_self, key, value):
                old = getattr(player_self, key, object())
                object.__setattr__(player_self, key, value)
                if key not in ('equipped_weapon', 'equipped_tool', 'selected_crop'):
                    return
                owner = getattr(player_self, '_network_owner', None)
                if owner is None or getattr(player_self, '_network_syncing', False):
                    return
                # Distinct equipment changes are authoritative, ordered actions.
                # Debouncing could discard an intentional intermediate selection;
                # refresh echoes and repeated identical assignments are already
                # suppressed by _network_syncing and the equality check above.
                if old == value:
                    return
                if key == 'selected_crop':
                    item = next((seed for seed, crop in self.data.CROP_SEED_TO_ID.items()
                                 if crop == value), None)
                    if item:
                        owner.perform_action('equip', item=item)
                elif value:
                    owner.perform_action('equip', item=value)

        # The constructor creates a legal Player object without mutating the
        # module-wide debug inventory setting used by other game/test contexts.
        p = RemotePlayer(
            int(me.get('x', 0)), int(me.get('y', 0)), debug_items=False,
        )
        p._network_owner = self.client
        p._network_syncing = True
        self._update_player(p, me)
        p._network_syncing = False
        return p

    def _update_player(self, p, me):
        counts = {}
        for row in me.get('inventory', []):
            if isinstance(row, (tuple, list)) and len(row) == 2:
                item_id, amount = row
                if (isinstance(item_id, str) and item_id in self.data.ITEMS
                        and type(amount) is int and amount > 0):
                    counts[item_id] = amount
        counts['gold'] = max(0, int(me.get('gold', 0)))
        p.inventory._items.clear()
        # Wire stacks are already validated; gold/potions/meat remain
        # inventory-backed properties and are intentionally not assigned here.
        p.inventory._items.update(counts)

        p.x = int(me.get('x', 0))
        p.y = int(me.get('y', 0))
        p.name = me.get('name', 'Игрок')
        p.hp = int(me.get('hp', 0))
        p.maxhp = int(me.get('maxhp', 1))
        p.level = int(me.get('level', 1))
        p.xp = int(me.get('xp', 0))
        p.skill_points = int(me.get('skill_points', 0))
        p.skills = dict(me.get('skills') or {})
        p.weapon = int(me.get('weapon_bonus', 0))
        p.armor = int(me.get('armor_bonus', 0))
        p.kills = int(me.get('kills', 0))
        p.equipped_weapon = me.get('weapon')
        p.equipped_tool = me.get('tool')
        p.selected_crop = me.get('crop', 'wheat')
        p.watering_can_uses = int(me.get('water', 0))
        quest = me.get('quest')
        quest_id = quest.get('id') if isinstance(quest, dict) else None
        # The ordinary quest ID is always resolved against the ordinary quest
        # registry. Older servers may have put a story quest in this field.
        p.quest = (quest_id if isinstance(quest_id, str)
                   and quest_id in self.data.QUESTS else None)
        p.quest_progress = (
            max(0, int(quest.get('progress', 0)))
            if p.quest is not None else 0
        )
        story_quest = me.get('story_quest')
        p.story_quest = dict(story_quest) if isinstance(story_quest, dict) else None
        p.quests_done = set(me.get('quests_done') or [])
        p.story_quests_done = set(me.get('story_quests_done') or [])
        p.account = self.client.name
        p.won = False

    def _entity(self, raw):
        x, y = int(raw.get('x', 0)), int(raw.get('y', 0))
        kind = raw.get('kind', 'peaceful')
        char = raw.get('ch', '?')
        name = raw.get('name', 'Существо')
        hp = max(0, int(raw.get('hp', 1)))
        maxhp = max(1, int(raw.get('maxhp', max(hp, 1))))
        e = self.NetworkEntity(x, y, char, name, maxhp, (0, 0), kind=kind)
        e.hp = hp
        e.maxhp = maxhp
        e.angry = bool(raw.get('angry', raw.get('att') == 'hostile'))
        e.elder = bool(raw.get('elder', False))
        e.profession = raw.get('job')
        e.profession_name = raw.get('profession_name')
        e.current_task = raw.get('current_task', raw.get('task'))
        e.owner = raw.get('owner')
        if raw.get('att') == 'owned' and not e.owner:
            e.owner = 'player'
        e.owner_name = raw.get('owner_name')
        e.village = int(raw.get('village', -1)) if raw.get('village') is not None else -1
        e.settlement_id = raw.get('settlement_id')
        e.caravan_active = bool(raw.get('caravan_active', False))
        e.caravan_status = raw.get('caravan_status')
        e.caravan_destination = raw.get('caravan_destination')
        e.cargo = dict(raw.get('cargo') or {})
        e.livestock_type = raw.get('livestock_type')
        e.fed = bool(raw.get('fed', False))
        e.product_ready = bool(raw.get('product_ready', False))
        e.product_progress = int(raw.get('product_progress', 0))
        e.status = raw.get('status')
        e.work_pos = tuple(raw.get('work_pos') or (x, y))
        e.schedule_target = tuple(raw.get('schedule_target') or (x, y))
        e.owner_account = raw.get('owner_account')
        e.net_index = raw.get('net_index')
        e.att = raw.get('att')
        e._network_attitude = raw.get('att')
        return e

    def _build_level(self, packet):
        level_data = packet['level']
        view = packet['view']
        width = max(1, int(level_data['w']))
        height = max(1, int(level_data['h']))
        grid = [[self.config.GRASS for _ in range(width)] for _ in range(height)]
        seen = set()
        x0, y0 = int(view['x0']), int(view['y0'])
        for dy, row in enumerate(view.get('rows', [])):
            wy = y0 + dy
            if not 0 <= wy < height:
                continue
            for dx, ch in enumerate(row):
                wx = x0 + dx
                if not 0 <= wx < width or ch == ' ':
                    continue
                if 'a' <= ch <= 'z':
                    tid = ord(ch) - ord('a')
                elif 'A' <= ch <= 'Z':
                    tid = ord(ch) - ord('A')
                else:
                    continue
                grid[wy][wx] = tid
                seen.add((wx, wy))

        biome = int(level_data.get('biome', 0))
        biomes = [[biome for _ in range(width)] for _ in range(height)]
        villages = [tuple(int(v) for v in row)
                    for row in level_data.get('villages', []) if len(row) == 6]
        crops = {}
        for c in packet.get('crops', []):
            crops[(int(c['x']), int(c['y']))] = {
                'crop_id': c.get('crop', 'wheat'),
                'growth': int(c.get('growth', 0)),
                'grow_ticks_override': c.get('limit'),
            }
        entities = [self._entity(e) for e in packet.get('entities', [])]
        return SimpleNamespace(
            name=level_data.get('name', 'Мир'),
            depth=int(level_data.get('depth', 0)),
            is_dungeon=bool(level_data.get('dungeon', False)),
            w=width, h=height, grid=grid,
            view_radius=int(level_data.get('view_radius', 22)),
            biomes=biomes, villages=villages, crops=crops,
            entities=entities, seen=seen, settlements=[],
            structures=list(level_data.get('structures') or []),
        )

    def _network_animals(self):
        farm = self.client.farm
        if not farm:
            return []
        animals = []
        for index, raw in enumerate(farm.get('animals', [])):
            species = raw.get('kind')
            char = {'chicken': 'h', 'cow': 'c', 'sheep': 'o'}.get(species, 'h')
            e = self.NetworkEntity(int(raw.get('x', 0)), int(raw.get('y', 0)),
                                   char, raw.get('name', 'Животное'), 1, (0, 0),
                                   kind='livestock')
            e.owner = 'player'
            e.owner_name = self.client.name
            e.owner_account = self.client.name
            e.livestock_type = species
            e.product_ready = bool(raw.get('ready', False))
            e.fed = bool(raw.get('fed', False))
            e.product_progress = int(raw.get('product_progress', 0))
            e.status = raw.get('status', '')
            e.net_index = index
            animals.append(e)
        return animals

    def refresh(self):
        packet = self.client.state
        if not packet:
            return None
        if self.state is None:
            self.state = {}
            self.player = self._new_player(packet['me'])
        self.player._network_syncing = True
        self._update_player(self.player, packet['me'])
        self.player._network_syncing = False

        level = self._build_level(packet)
        farm_animals = self._network_animals()
        if not level.is_dungeon:
            # Match visible livestock entities to the server's authoritative
            # owned-animal ordering so feed/collect commands use valid indices.
            farm_by_key = {(a.x, a.y, a.name): a for a in farm_animals}
            for entity in level.entities:
                if entity.kind == 'livestock':
                    match = farm_by_key.get((entity.x, entity.y, entity.name))
                    if match is not None:
                        entity.net_index = match.net_index
                        entity.status = match.status
                        entity.livestock_type = match.livestock_type
                        entity.product_ready = match.product_ready
                        entity.fed = match.fed
            # The same surface-level entity list is shared with the original
            # livestock screens, while off-screen animals are data-only objects.
            existing = {(e.x, e.y, e.name) for e in level.entities}
            for animal in farm_animals:
                if (animal.x, animal.y, animal.name) not in existing:
                    level.entities.append(animal)
            world = level
            world.entities = level.entities
        else:
            world = SimpleNamespace(entities=[], settlements=[])
        if self.client.village_data and not level.is_dungeon:
            self._attach_village(
                world, self.client.village_data,
                village_id=self.client.active_village_id,
            )

        day = packet.get('day') or {}
        if self.state is None:
            self.state = {}
        self.state.clear()
        self.state.update({
            'player': self.player,
            'current': level,
            'world': world,
            'clock': int(packet.get('tick', 0)),
            'day_number': int(day.get('number', 1)),
            'day_tick': int(day.get('tick', 0)),
            'day_phase': day.get('phase', 'day'),
            'mode': packet.get('mode', 'explore'), 'paused': False,
            'combat_turn': int(packet.get('combat_turn', 0)),
            'log': self.client.log,
            # This is a modal-screen-only list; the lightweight map renderer
            # builds its own entities and intentionally does not consume it.
            '_network_animals': farm_animals,
        })
        return self.state

    def _attach_village(self, world, data, *, village_id):
        elder_id = max(0, int(village_id))
        livestock_names = {v['name'].lower(): k for k, v in self.data.LIVESTOCK.items()}
        pens = {livestock_names[name]: True for name in data.get('pens', [])
                if name in livestock_names}
        professions = dict(data.get('professions') or {})
        settlement = SimpleNamespace(
            name=data.get('name', 'Деревня'),
            population=int(data.get('population', 0)),
            treasury=int(data.get('treasury', 0)),
            specialty=data.get('specialty', '—'),
            buildings={'houses': int(data.get('houses', 0))},
            farm_plots=[None] * int(data.get('fields', 0)),
            pens=pens,
            profession_counts=professions,
            stockpile=dict(data.get('stock') or {}),
            trader_cargo=dict(data.get('cargo') or {}),
        )
        raw_names = data.get('settlement_names')
        names = (
            [str(name) for name in raw_names]
            if isinstance(raw_names, (list, tuple)) else []
        )
        # Older peers may omit the documented names list. Keep unknown slots
        # distinguishable instead of cloning the active village's name.
        while len(names) <= elder_id:
            names.append(f'Неизвестное поселение {len(names) + 1}')
        world.settlements = [SimpleNamespace(name=name) for name in names]
        world.settlements[elder_id] = settlement
        # The original village page discovers local penned animals by scanning
        # world.entities. Add inert data-only entries (far outside the map).
        for animal_name, count in (data.get('animals') or {}).items():
            species = next((k for k, v in self.data.LIVESTOCK.items()
                            if v['name'] == animal_name), None)
            if not species:
                continue
            for _ in range(int(count)):
                fake = self.entities.Entity(-10000, -10000, '?', animal_name, 1,
                                            (0, 0), kind='animal')
                fake.owner = 'local'
                fake.owner_name = 'Местные жители'
                fake.village = elder_id
                fake.pen_species = species
                world.entities.append(fake)

        trader = data.get('trader_details')
        if trader and not any(getattr(e, 'profession', None) == 'trader'
                              and getattr(e, 'settlement_id', None) == elder_id
                              for e in world.entities):
            fake_trader = self.NetworkEntity(int(trader.get('x', -10000)),
                                             int(trader.get('y', -10000)),
                                             'v', trader.get('name', 'Торговец'), 1,
                                             (0, 0), kind='peaceful')
            fake_trader.profession = 'trader'
            fake_trader.profession_name = trader.get('profession_name') or 'Торговец'
            fake_trader.settlement_id = elder_id
            fake_trader.current_task = trader.get('current_task')
            fake_trader.caravan_status = trader.get('caravan_status')
            fake_trader.caravan_destination = trader.get('caravan_destination')
            fake_trader.caravan_active = bool(trader.get('caravan_status'))
            fake_trader.cargo = dict(trader.get('cargo') or {})
            world.entities.append(fake_trader)

    # ----- Server command bridge -----
    def perform(self, kind, **payload):
        return self.client.perform_action(kind, **payload)

    def _result(self, kind, **payload):
        events = self.perform(kind, **payload) or []
        # Read the response event, not the last visible log line: identical
        # consecutive messages and concurrent chat must not hide the result.
        for event in events:
            if not isinstance(event, dict):
                continue
            if event.get('t') == 'result':
                return str(event.get('text') or '')
        for event in events:
            if isinstance(event, dict) and event.get('t') == 'error':
                return str(event.get('text') or 'Ошибка сервера.')
        return ''

    def _install_hooks(self):
        s = self.screens

        s.buy_potion = lambda state: self._result('trade', action='buy_potion')
        s.upgrade_weapon = lambda state: self._result('trade', action='upgrade_weapon')
        s.upgrade_armor = lambda state: self._result('trade', action='upgrade_armor')
        s.sell_meat = lambda state: self._result('trade', action='sell_meat')
        s.sell_item = lambda state, item, amount=1: self._result(
            'trade', action='sell', item=item, amount=amount)
        s.quest_action = lambda state: self._result('trade', action='quest')
        s.craft_recipe = lambda state, recipe: self._result('craft', recipe=recipe)
        s.craft_food = s.craft_recipe
        s.build_station = lambda state, station, dx, dy: self._result(
            'build', station=station, dx=dx, dy=dy)

        def use_item(state, item):
            player = state['player']
            before_hp = player.hp
            before_count = player.inventory.count(item)
            self.perform('use', item=item)
            return (player.hp != before_hp or
                    player.inventory.count(item) != before_count)
        s.use_item = use_item

        def spend_skill_point(state, skill_id):
            player = state['player']
            before_points = player.skill_points
            before_rank = player.skills.get(skill_id, 0)
            msg = self._result('skill', id=skill_id)
            success = (
                player.skill_points < before_points
                and player.skills.get(skill_id, 0) > before_rank
            )
            if not msg:
                msg = f'{self.data.SKILLS[skill_id]["name"]}: сервер не подтвердил действие.'
            return success, msg
        s.spend_skill_point = spend_skill_point

        s.owned_livestock = lambda state: state.get('_network_animals', [])
        s.livestock_status = lambda animal: getattr(animal, 'status', '')
        s.buy_livestock = lambda state, species: self._result(
            'livestock', action='buy', kind=species)

        def livestock_action(action, animal):
            index = getattr(animal, 'net_index', None)
            if type(index) is not int or index < 0:
                message = (
                    'Не удалось определить животное на сервере. '
                    'Обнови список животных и повтори действие.'
                )
                self.client.add_log('! ' + message)
                return message
            return self._result('livestock', action=action, index=index)

        s.feed_livestock = lambda state, animal: livestock_action('feed', animal)
        s.collect_livestock = lambda state, animal: livestock_action('collect', animal)
        s.feed_all_livestock = lambda state: self._result(
            'livestock', action='feed_all')
        s.collect_all_livestock = lambda state: self._result(
            'livestock', action='collect_all')

        s.ascend = lambda state: self.perform('interact')
        s.descend = lambda state: self.perform('interact')
        s.leave_combat = lambda state, quiet=False: None
        s.check_threats = lambda state: None

        # Original trade table holds function references created at import time.
        s.TRADE_ACTIONS = {
            ord('1'): s.buy_potion,
            ord('2'): s.upgrade_weapon,
            ord('3'): s.upgrade_armor,
            ord('4'): s.sell_meat,
        }

        s.weapon_shop = self.weapon_shop
        s.village_overview_screen = self.village_overview_screen
        s._interact_with_entity = self.interact_with_entity

    def weapon_shop(self, stdscr, state, village=0):
        """Original weapon-shop layout; purchases are validated by the server."""
        player = state['player']
        tier = min(int(village or 0), 2)
        for_sale = [(item_id, info) for item_id, info in self.data.ITEMS.items()
                    if info.get('shop_tier', 99) <= tier and 'price' in info]
        offers = [(key, item_id, info['price'])
                  for key, (item_id, info) in zip(self.screens.SHOP_KEYS, for_sale)]
        while True:
            stdscr.erase()
            self.screens.put(stdscr, 1, 2, '=== Лавка ===', curses.A_BOLD)
            self.screens.put(stdscr, 2, 2, f'Золото: {player.gold}')
            for i, (key, item_id, price) in enumerate(offers, 4):
                info = self.data.ITEMS[item_id]
                have = player.inventory.count(item_id)
                self.screens.put(stdscr, i, 2,
                                 f'[{key}] {info["name"]:<24} {price:>4} зол.   (есть: {have})')
            y = 5 + len(offers)
            if tier < 2:
                self.screens.put(stdscr, y, 2, 'В дальних деревнях ассортимент богаче.', curses.A_DIM)
            self.screens.put(stdscr, y + 1, 2, '[q/Esc] Назад', curses.A_DIM)
            stdscr.refresh()
            key = stdscr.getch()
            if key in (27, ord('q'), 10, 13):
                return
            choice = chr(key).lower() if 0 <= key < 256 else ''
            offer = next((o for o in offers if o[0] == choice), None)
            if not offer:
                continue
            _, item_id, _price = offer
            message = self._result('trade', action='shop_buy', item=item_id)
            if message:
                self.screens.put(stdscr, y + 2, 2, message[:max(0, stdscr.getmaxyx()[1] - 4)])
                stdscr.refresh()
                stdscr.getch()

    def village_overview_screen(self, stdscr, state, elder):
        self.client.active_village_id = max(0, int(
            getattr(elder, 'settlement_id', None)
            if getattr(elder, 'settlement_id', None) is not None
            else getattr(elder, 'village', 0)))
        # Do not accidentally display a previous village snapshot when the
        # current request is rejected or the server has no village data.
        self.client.village_data = None
        self.perform('village')
        if not self.client.village_data:
            self.client.add_log('! Данные деревни не получены от сервера.')
            return
        self.refresh()
        return self._orig_village_screen(stdscr, self.state, elder)

    def dialogue_screen(self, stdscr, first_event):
        """Render a server-authored dialogue tree in the terminal client."""
        win = NetworkWindow(self.client, stdscr)
        event = first_event
        while event and event.get('t') == 'dialog':
            win.erase()
            height, width = win.getmaxyx()
            name = event.get('name', 'Житель')
            title = f'=== Разговор: {name} ==='
            try:
                win.addstr(1, 2, title[:max(0, width - 4)], curses.A_BOLD)
            except curses.error:
                pass

            # Wrap dialogue text to the current terminal width.
            lines = textwrap.wrap(
                str(event.get('text', '')), width=max(20, width - 6),
                replace_whitespace=True,
            )
            for row, line in enumerate(lines[:max(0, height - 8)], 3):
                try:
                    win.addstr(row, 3, line[:max(0, width - 6)])
                except curses.error:
                    pass

            choices = event.get('choices') or []
            choice_y = min(height - 4, 4 + len(lines))
            for index, choice in enumerate(choices[:9]):
                label = f'[{index + 1}] {choice.get("text", "")}'
                try:
                    win.addstr(choice_y + index, 3, label[:max(0, width - 6)])
                except curses.error:
                    pass
            try:
                win.addstr(height - 2, 2, '1–9: ответ   Esc/q: закончить разговор'[:max(0, width - 4)], curses.A_DIM)
            except curses.error:
                pass
            win.refresh()

            key = win.getch()
            if key in (27, ord('q')):
                self.perform('dialogue', choice='__close__')
                return False
            if ord('1') <= key <= ord('9'):
                index = key - ord('1')
                if index >= len(choices):
                    continue
                result = self.perform('dialogue', choice=choices[index].get('id'))
                ended = next((item for item in result
                              if item.get('t') == 'dialog_end'), None)
                if ended:
                    return False
                event = next((item for item in result
                              if item.get('t') == 'dialog'), None)
        return False

    def interact_with_entity(self, stdscr, state, entity):
        targets = [e for e in state['current'].entities if e.hp > 0
                   and max(abs(e.x - state['player'].x),
                           abs(e.y - state['player'].y)) <= 1]
        targets.sort(key=lambda e: (
            max(abs(e.x - state['player'].x), abs(e.y - state['player'].y)),
            e.y, e.x, e.name))
        try:
            index = next(i for i, target in enumerate(targets) if target is entity)
        except StopIteration:
            index = next((i for i, target in enumerate(targets)
                          if (target.x, target.y, target.name) ==
                             (entity.x, entity.y, entity.name)), 0)

        events = self.perform('interact', index=index)
        dialog = next((e for e in events if e.get('t') == 'dialog'), None)
        entity_event = next((e for e in events if e.get('t') == 'entity'), None)
        if dialog:
            if dialog.get('kind') == 'npc':
                self.dialogue_screen(stdscr, dialog)
            elif dialog.get('kind') == 'elder':
                # Backward compatibility with older servers.
                self.client.active_village_id = max(0, int(
                    getattr(entity, 'settlement_id', None)
                    if getattr(entity, 'settlement_id', None) is not None
                    else getattr(entity, 'village', 0)))
                self.perform('village')
                self.refresh()
                self.screens.elder_dialog_screen(stdscr, self.state, entity)
            else:
                self.screens.trade(stdscr, self.state, entity)
        elif entity_event:
            target = entity
            if entity.kind == 'livestock':
                self.perform('livestock', action='list')
                target = next((e for e in self.state['current'].entities
                               if (e.x, e.y, e.name) ==
                                  (entity.x, entity.y, entity.name)), entity)
            self._orig_entity_info(stdscr, self.state, target)
        return False

    def run(self, scr, kind):
        # Keep screen-specific behavior in the original screen functions; only
        # their lifecycle is shared here.
        handler_names = {
            'inventory': 'inventory_screen',
            'cooking': 'cooking_screen',
            'crafting': 'crafting_screen',
            'skills': 'skills_screen',
            'livestock': 'livestock_screen',
            'interact': 'interaction_screen',
        }
        handler_name = handler_names.get(kind)
        handler = getattr(self.screens, handler_name, None) if handler_name else None
        if handler is None:
            return None

        with ModalSession(self, scr) as window:
            # The livestock page needs an authoritative server list; other
            # screens can render immediately from the initial snapshot.
            if kind == 'livestock':
                self.perform('livestock', action='list')
                self.refresh()
            handler(window, self.state)
