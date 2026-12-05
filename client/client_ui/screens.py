"""Оригинальные экраны игры, адаптированные к серверным действиям.

Разметка и поведение экранов сохранены. Вызовы, меняющие игровой мир,
подставляются NetworkScreens и отправляются на сервер.
"""
import curses
from config import DUNGEON_DEPTH, STAIRS_DOWN, STAIRS_UP
from data import (CROPS, CROP_SEED_TO_ID, FOOD_RECIPES, ITEMS, KIND_NAMES,
                  LIVESTOCK, MAX_LIVESTOCK, QUESTS, SELL_PRICES, SKILLS)
from leveling import xp_to_next
from entities import attitude_label
from village_sim import PROFESSION_NAMES, clock_text, phase_label
from actions import (buy_livestock, collect_all_livestock, collect_livestock,
                     feed_all_livestock, feed_livestock, livestock_status,
                     owned_livestock, ascend, check_threats, descend,
                     leave_combat, open_chest, use_item, spend_skill_point,
                     armor_upgrade_cost, buy_potion, next_quest, quest_action,
                     craft_food, reward_text, sell_item, sell_meat,
                     upgrade_armor, upgrade_weapon, weapon_upgrade_cost)
from ui import put

TRADE_ACTIONS = {
    ord('1'): buy_potion, ord('2'): upgrade_weapon,
    ord('3'): upgrade_armor, ord('4'): sell_meat,
}

def _trade_lines(player, npc, msg):
    wcost, acost = weapon_upgrade_cost(player), armor_upgrade_cost(player)
    lines = [
        f'=== {"Старейшина" if npc.elder else npc.name} ===',
        f'Профессия: {getattr(npc, "profession_name", None) or "Житель"} · '
        f'{getattr(npc, "current_task", "занят своими делами")}',
        f'Золото: {player.gold}   Зелья: {player.potions}   Мясо: {player.meat}',
        f'Оружие +{player.weapon}   Доспех +{player.armor}',
        '',
        ' [1] Зелье лечения (+12 HP)     15 золота',
        f' [2] Оружие (+1 к урону)        {wcost} золота',
        f' [3] Доспех (+1 к защите)       {acost} золота',
        ' [4] Быстро продать всё мясо (4 золота за штуку)',
        ' [s] Продать предметы из рюкзака',
        ' [w] Магазин оружия и инструментов',
    ]
    if npc.elder:
        lines.append(' [v] Состояние деревни')
        lines.append('')
        story_quest = getattr(player, 'story_quest', None)
        if isinstance(story_quest, dict):
            story_text = story_quest.get('text') or 'Активно сюжетное задание.'
            lines.append(f' Сюжет: {story_text}')
        if player.quest is None:
            quest_id = next_quest(player)
            if quest_id:
                lines.append(f' [5] Взять задание: {QUESTS[quest_id]["text"]}')
            else:
                lines.append(' Все задания выполнены. Ты — герой!')
        else:
            q = QUESTS[player.quest]
            prog = min(player.quest_progress, q['target'])
            done = player.quest_progress >= q['target']
            status = 'ВЫПОЛНЕНО' if done else f'{prog}/{q["target"]}'
            lines.append(f' Задание: {q["text"]} [{status}]')
            if done:
                lines.append(f' [5] Сдать задание (+{q["reward"]} золота{reward_text(q)})')
            else:
                lines.append(' [5] Отменить задание')
    return lines + ['', ' [q] закончить торговлю', '', ' ' + msg]


def trade(stdscr, state, npc):
    player = state['player']
    msg = f'{npc.name}: «Чем могу помочь?»'
    while True:
        stdscr.erase()
        for i, s in enumerate(_trade_lines(player, npc, msg)):
            put(stdscr, i + 1, 2, s)
        stdscr.refresh()
        k = stdscr.getch()
        if k in (27, ord('q'), 10, 13):
            return
        if k == ord('w'):
            weapon_shop(stdscr, state, getattr(npc, 'village', 0))
            msg = 'Ты возвращаешься к торговле.'
        elif k == ord('s'):
            sell_inventory_screen(stdscr, state)
            msg = 'Ты возвращаешься к торговле.'
        elif k in TRADE_ACTIONS:
            msg = TRADE_ACTIONS[k](state)
        elif k == ord('5') and npc.elder:
            msg = quest_action(state)
        elif k == ord('v') and npc.elder:
            village_overview_screen(stdscr, state, npc)
            msg = 'Ты возвращаешься к Старейшине.'



def village_overview_screen(stdscr, state, elder):
    """Показывает экономическую основу и состав поселения."""
    raw_village_id = getattr(elder, 'settlement_id', None)
    if raw_village_id is None or raw_village_id < 0:
        raw_village_id = getattr(elder, 'village', 0)
    village_id = int(raw_village_id)
    settlements = getattr(state['world'], 'settlements', [])
    if not (0 <= village_id < len(settlements)):
        state['log'].append('Для этой деревни пока нет экономических данных.')
        return
    settlement = settlements[village_id]

    while True:
        stdscr.erase()
        put(stdscr, 1, 2, f'=== {settlement.name}: управление ===', curses.A_BOLD)
        put(stdscr, 3, 2,
            f'День {state.get("day_number", 1)} · {clock_text(state)} · {phase_label(state)}')
        put(stdscr, 5, 2, f'Население: {settlement.population}')
        put(stdscr, 6, 2, f'Казна: {settlement.treasury} золота')
        maxy, _maxx = stdscr.getmaxyx()
        penned = [e for e in state['world'].entities
                  if e.kind == 'animal' and getattr(e, 'village', -1) == village_id
                  and getattr(e, 'owner', None) == 'local']
        pens = getattr(settlement, 'pens', {})
        pen_summary = ', '.join(
            LIVESTOCK[species]['name'].lower()
            for species in pens if species in LIVESTOCK) or 'нет'
        put(stdscr, 7, 2,
            f'Дома: {settlement.buildings.get("houses", 0)} · '
            f'Поля: {len(settlement.farm_plots)}')
        put(stdscr, 8, 2, f'Отдельные загоны: {pen_summary[:max(1, _maxx - 19)]}')
        animal_counts = {}
        for animal in penned:
            species = getattr(animal, 'pen_species', None)
            if species:
                animal_counts[species] = animal_counts.get(species, 0) + 1
        counts_text = ', '.join(
            f'{LIVESTOCK[species]["name"]}: {count}'
            for species, count in animal_counts.items() if species in LIVESTOCK) or 'нет скота'
        put(stdscr, 9, 2, f'Скот: {counts_text[:max(1, _maxx - 8)]}')
        put(stdscr, 10, 2, f'Специализация: {settlement.specialty}')

        local_trader = next((e for e in state['world'].entities
                             if getattr(e, 'settlement_id', None) == village_id
                             and getattr(e, 'profession', None) == 'trader'), None)
        stock = sorted(settlement.stockpile.items())

        if maxy < 25:
            # Компактная раскладка для минимальной высоты терминала 18 строк.
            profession_text = ' · '.join(
                f'{PROFESSION_NAMES.get(role, role)} {count}'
                for role, count in sorted(settlement.profession_counts.items()))
            put(stdscr, 10, 2, 'Профессии: ' + profession_text[:max(1, _maxx - 14)])
            if stock:
                stock_text = ' · '.join(
                    f'{ITEMS.get(item, {}).get("name", item)} x{amount}'
                    for item, amount in stock[:4])
                put(stdscr, 12, 2, 'Склад: ' + stock_text[:max(1, _maxx - 10)])
            else:
                put(stdscr, 12, 2, 'Склад пуст.', curses.A_DIM)
            if settlement.trader_cargo:
                cargo = ', '.join(
                    f'{ITEMS.get(item, {}).get("name", item)} x{amount}'
                    for item, amount in sorted(settlement.trader_cargo.items()))
                put(stdscr, 13, 2, 'Груз: ' + cargo[:max(1, _maxx - 9)])
            if local_trader and getattr(local_trader, 'caravan_status', None):
                destination_id = getattr(local_trader, 'caravan_destination', None)
                destination_name = (settlements[destination_id].name
                                    if isinstance(destination_id, int)
                                    and 0 <= destination_id < len(settlements)
                                    else 'неизвестное поселение')
                status_text = ('везёт груз' if local_trader.caravan_status == 'outbound'
                               else 'возвращается')
                put(stdscr, 14, 2,
                    f'Караван: {status_text} → {destination_name}'[:max(1, _maxx - 4)])
            elif local_trader:
                put(stdscr, 14, 2,
                    f'Торговец: {getattr(local_trader, "current_task", "на рынке")}'[:max(1, _maxx - 4)])
        else:
            put(stdscr, 10, 2, 'Профессии:', curses.A_BOLD)
            role_y = 11
            for role, count in sorted(settlement.profession_counts.items()):
                label = PROFESSION_NAMES.get(role, role)
                put(stdscr, role_y, 4, f'{label}: {count}')
                role_y += 1

            stock_y = max(role_y + 1, 17)
            put(stdscr, stock_y, 2, 'Общий склад:', curses.A_BOLD)
            available_stock_rows = max(0, maxy - stock_y - 7)
            if not stock:
                put(stdscr, stock_y + 1, 4, 'Склад пуст.', curses.A_DIM)
            elif available_stock_rows:
                for index, (item_id, amount) in enumerate(stock[:min(6, available_stock_rows)], 1):
                    item_name = ITEMS.get(item_id, {}).get('name', item_id)
                    put(stdscr, stock_y + index, 4, f'{item_name}: {amount}')
            else:
                put(stdscr, stock_y + 1, 4,
                    f'Позиций на складе: {len(stock)}', curses.A_DIM)

            if settlement.trader_cargo:
                cargo = ', '.join(
                    f'{ITEMS.get(item, {}).get("name", item)} x{amount}'
                    for item, amount in sorted(settlement.trader_cargo.items()))
                put(stdscr, maxy - 5, 2, 'Груз торговца: ' + cargo[:48])
            if local_trader and getattr(local_trader, 'caravan_status', None):
                destination_id = getattr(local_trader, 'caravan_destination', None)
                destination_name = (settlements[destination_id].name
                                    if isinstance(destination_id, int)
                                    and 0 <= destination_id < len(settlements)
                                    else 'неизвестное поселение')
                status_text = ('везёт груз' if local_trader.caravan_status == 'outbound'
                               else 'возвращается')
                put(stdscr, maxy - 4, 2,
                    f'Караван: {status_text} → {destination_name}')
            elif local_trader:
                put(stdscr, maxy - 4, 2,
                    f'Торговец: {getattr(local_trader, "current_task", "на рынке")}')

        put(stdscr, stdscr.getmaxyx()[0] - 2, 2,
            'Esc/q/v: вернуться к Старейшине', curses.A_DIM)
        stdscr.refresh()
        key = stdscr.getch()
        if key in (27, ord('q'), ord('v'), 10, 13, curses.KEY_ENTER):
            return


def sell_inventory_screen(stdscr, state):
    """Продажа любого предмета из рюкзака: по одной штуке или всей стопкой."""
    player = state['player']
    cursor = 0
    msg = ''
    while True:
        stacks = player.inventory.stacks()
        if not stacks:
            stdscr.erase()
            put(stdscr, 1, 2, '=== Продажа предметов ===', curses.A_BOLD)
            put(stdscr, 4, 2, 'В рюкзаке больше нечего продавать.', curses.A_DIM)
            put(stdscr, 6, 2, '[Esc/q/Enter] Назад', curses.A_DIM)
            stdscr.refresh()
            if stdscr.getch() in (27, ord('q'), 10, 13, curses.KEY_ENTER):
                return
            continue

        cursor = max(0, min(cursor, len(stacks) - 1))
        h, _w = stdscr.getmaxyx()
        visible_rows = max(1, h - 9)
        first = max(0, min(cursor - visible_rows // 2,
                           len(stacks) - visible_rows))

        stdscr.erase()
        put(stdscr, 1, 2, '=== Продажа предметов ===', curses.A_BOLD)
        put(stdscr, 2, 2, f'Золото: {player.gold}')
        for row, (item_id, count) in enumerate(stacks[first:first + visible_rows]):
            y = 4 + row
            unit_price = SELL_PRICES.get(
                item_id, max(1, ITEMS[item_id].get('price', 2) // 2))
            total = unit_price * count
            label = (f'{ITEMS[item_id]["name"]:<24} x{count:<4} '
                     f'{unit_price} зол./шт.  = {total} зол.')
            put(stdscr, y, 2, label,
                curses.A_REVERSE if first + row == cursor else 0)

        selected_id, selected_count = stacks[cursor]
        put(stdscr, h - 5, 2, msg)
        put(stdscr, h - 4, 2,
            f'Выбрано: {ITEMS[selected_id]["name"]} x{selected_count}')
        put(stdscr, h - 3, 2,
            '[Enter] продать 1   [a] продать всю стопку', curses.A_DIM)
        put(stdscr, h - 2, 2,
            ' ↑/↓ или w/s: выбор   Esc/q: назад', curses.A_DIM)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (27, ord('q')):
            return
        if key in (curses.KEY_UP, ord('w'), ord('k')):
            cursor = max(0, cursor - 1)
            msg = ''
        elif key in (curses.KEY_DOWN, ord('s'), ord('j')):
            cursor = min(len(stacks) - 1, cursor + 1)
            msg = ''
        elif key in (10, 13, curses.KEY_ENTER):
            msg = sell_item(state, selected_id, 1)
        elif key == ord('a'):
            msg = sell_item(state, selected_id, selected_count)


# ---------- Магазин оружия и инструментов ----------
SHOP_KEYS = '123456789abcdefghijklmnoprstuvxyz'


def weapon_shop(stdscr, state, village=0):
    """Ассортимент зависит от деревни (shop_tier в ITEMS)."""
    player = state['player']
    tier = min(village, 2)
    for_sale = [(item_id, info) for item_id, info in ITEMS.items()
                if info.get('shop_tier', 99) <= tier and 'price' in info]
    offers = [(key, item_id, info['price'])
              for key, (item_id, info) in zip(SHOP_KEYS, for_sale)]
    while True:
        stdscr.erase()
        put(stdscr, 1, 2, '=== Лавка ===', curses.A_BOLD)
        put(stdscr, 2, 2, f'Золото: {player.gold}')
        for i, (key, item_id, price) in enumerate(offers, 4):
            info = ITEMS[item_id]
            have = player.inventory.count(item_id)
            put(stdscr, i, 2,
                f'[{key}] {info["name"]:<24} {price:>4} зол.   (есть: {have})')
        y = 5 + len(offers)
        if tier < 2:
            put(stdscr, y, 2, 'В дальних деревнях ассортимент богаче.', curses.A_DIM)
        put(stdscr, y + 1, 2, '[q/Esc] Назад', curses.A_DIM)
        stdscr.refresh()
        key = stdscr.getch()
        if key in (27, ord('q'), 10, 13):
            return
        choice = chr(key).lower() if 0 <= key < 256 else ''
        offer = next((o for o in offers if o[0] == choice), None)
        if not offer:
            continue
        _, item_id, price = offer
        if player.gold < price:
            state['log'].append('Не хватает золота.')
            continue
        player.gold -= price
        player.inventory.add(item_id)
        state['log'].append(f'Куплено: {ITEMS[item_id]["name"]}.')


# ---------- Инвентарь ----------
def inventory_screen(stdscr, state):
    """Окно инвентаря. True возвращается, если предмет использован и ход потрачен."""
    player = state['player']
    inv = player.inventory
    cursor = 0
    msg = ''

    while True:
        stacks = inv.stacks()
        cursor = max(0, min(cursor, len(stacks) - 1))
        rows, sel_row, last_kind = [], 0, None
        for idx, (item_id, n) in enumerate(stacks):
            kind = ITEMS[item_id]['kind']
            if kind != last_kind:
                if rows:
                    rows.append(None)
                rows.append(KIND_NAMES.get(kind, kind))
                last_kind = kind
            if idx == cursor:
                sel_row = len(rows)
            rows.append((idx, item_id, n))

        h, _w = stdscr.getmaxyx()
        avail = max(1, h - 9)
        first = max(0, min(sel_row - avail // 2, len(rows) - avail))

        stdscr.erase()
        put(stdscr, 1, 2, '=== Инвентарь ===', curses.A_BOLD)
        selected_crop = CROPS.get(getattr(player, 'selected_crop', 'wheat'), CROPS['wheat'])['name']
        put(stdscr, 2, 2,
            f'Золото: {inv.count("gold")}   HP {max(player.hp, 0)}/{player.maxhp}   Посев: {selected_crop}')
        if not stacks:
            put(stdscr, 4, 2, 'Рюкзак пуст.', curses.A_DIM)
        for i, row in enumerate(rows[first:first + avail]):
            y = 4 + i
            if row is None:
                continue
            if isinstance(row, str):
                put(stdscr, y, 2, row, curses.A_BOLD | curses.A_UNDERLINE)
            else:
                idx, item_id, n = row
                kind = ITEMS[item_id]['kind']
                equipped = ((kind == 'weapon' and item_id == player.equipped_weapon)
                            or (kind == 'tool' and item_id == player.equipped_tool))
                mark = ' [экипировано]' if equipped else ''
                line = f' {ITEMS[item_id]["name"]:<24} x{n}{mark}'
                put(stdscr, y, 3, line, curses.A_REVERSE if idx == cursor else 0)

        if stacks:
            item_id = stacks[cursor][0]
            info = ITEMS[item_id]
            if info['kind'] == 'weapon':
                ammo_id = info.get('ammo')
                ammo_text = f'  Боеприпасы: {inv.count(ammo_id)}' if ammo_id else ''
                details = (f'  Урон {info["atk"][0]}-{info["atk"][1]}  '
                           f'Дальность {info.get("range", 1)}')
                put(stdscr, h - 5, 2, info.get('desc', '') + details)
                put(stdscr, h - 4, 2, ammo_text + '  [Enter] экипировать')
            elif info['kind'] == 'tool':
                put(stdscr, h - 5, 2, info.get('desc', ''))
                if item_id == 'watering_can':
                    put(stdscr, h - 4, 2,
                        f'  Воды: {player.watering_can_uses}/5  [Enter] экипировать')
                else:
                    put(stdscr, h - 4, 2, '  [Enter] экипировать отдельно от оружия')
            elif item_id in CROP_SEED_TO_ID:
                crop_id = CROP_SEED_TO_ID[item_id]
                chosen = getattr(player, 'selected_crop', 'wheat') == crop_id
                hint = '  [Enter] выбрать культуру' + (' [выбрана]' if chosen else '')
                put(stdscr, h - 4, 2, info.get('desc', '') + hint)
            else:
                hint = '  [Enter] использовать' if info.get('heal') else ''
                put(stdscr, h - 4, 2, info.get('desc', '') + hint)
        put(stdscr, h - 3, 2, msg)
        put(stdscr, h - 2, 2,
            ' w/s или стрелки: выбор   Enter: действие   Esc/q/i: закрыть', curses.A_DIM)
        stdscr.refresh()

        k = stdscr.getch()
        if k in (27, ord('q'), ord('i')):
            return False
        if k in (curses.KEY_UP, ord('w'), ord('k')):
            cursor -= 1
            msg = ''
        elif k in (curses.KEY_DOWN, ord('s'), ord('j')):
            cursor += 1
            msg = ''
        elif k in (10, 13, curses.KEY_ENTER, ord(' '), ord('u')) and stacks:
            item_id = stacks[cursor][0]
            kind = ITEMS[item_id]['kind']
            if kind == 'weapon':
                player.equipped_weapon = item_id
                msg = f'Экипировано: {ITEMS[item_id]["name"]}.'
            elif kind == 'tool':
                player.equipped_tool = item_id
                msg = f'Инструмент экипирован: {ITEMS[item_id]["name"]}.'
            elif item_id in CROP_SEED_TO_ID:
                player.selected_crop = CROP_SEED_TO_ID[item_id]
                msg = f'Выбрана культура: {CROPS[player.selected_crop]["name"]}.'
            elif use_item(state, item_id):
                return True
            else:
                msg = state['log'][-1]


# ---------- Приготовление еды ----------
def cooking_screen(stdscr, state):
    """Простая кухня: готовка еды из урожая и древесины."""
    player = state['player']
    recipes = list(FOOD_RECIPES.items())
    msg = ''
    while True:
        stdscr.erase()
        put(stdscr, 1, 2, '=== Приготовление еды ===', curses.A_BOLD)
        put(stdscr, 2, 2, f'Древесина для топлива: {player.inventory.count("wood")}')
        for index, (recipe_id, recipe) in enumerate(recipes, 1):
            y = 4 + (index - 1) * 3
            ingredients = ', '.join(
                f'{ITEMS[item_id]["name"]} x{amount}'
                for item_id, amount in recipe['ingredients'].items())
            result = ITEMS[recipe['result']]['name']
            put(stdscr, y, 2, f'[{index}] {recipe["name"]} → {result}', curses.A_BOLD)
            put(stdscr, y + 1, 4, f'Нужно: {ingredients}')
        put(stdscr, stdscr.getmaxyx()[0] - 4, 2, msg)
        put(stdscr, stdscr.getmaxyx()[0] - 2, 2,
            ' 1..9: приготовить   Esc/q/c: закрыть', curses.A_DIM)
        stdscr.refresh()
        key = stdscr.getch()
        if key in (27, ord('q'), ord('c')):
            return
        if ord('1') <= key <= ord('9'):
            index = key - ord('1')
            if 0 <= index < len(recipes):
                recipe_id = recipes[index][0]
                msg = craft_food(state, recipe_id)


# ---------- Животноводство ----------
def livestock_screen(stdscr, state):
    """Покупка, кормление и сбор продукции домашних животных."""
    if state['current'] is not state['world']:
        state['log'].append('Животными можно управлять только на поверхности.')
        return

    player = state['player']
    cursor = 0
    msg = ''
    purchase_keys = {'1': 'chicken', '2': 'cow', '3': 'sheep'}

    while True:
        animals = owned_livestock(state)
        cursor = max(0, min(cursor, len(animals) - 1))
        h, _w = stdscr.getmaxyx()
        visible = max(1, h - 12)
        first = max(0, min(cursor - visible // 2, len(animals) - visible))

        stdscr.erase()
        put(stdscr, 1, 2, '=== Ферма: животные ===', curses.A_BOLD)
        feed_ids = sorted({
            cfg.get('feed_item', 'hay') for cfg in LIVESTOCK.values()
        })
        feed_summary = ' · '.join(
            f'{ITEMS.get(item_id, {}).get("name", item_id)}: '
            f'{player.inventory.count(item_id)}'
            for item_id in feed_ids
        )
        put(stdscr, 2, 2,
            f'Золото: {player.gold}   Корм: {feed_summary}   '
            f'Животные: {len(animals)}/{MAX_LIVESTOCK}')

        if not animals:
            put(stdscr, 4, 2, 'Пока нет домашних животных.', curses.A_DIM)
        else:
            for row, animal in enumerate(animals[first:first + visible]):
                cfg = LIVESTOCK[animal.livestock_type]
                y = 4 + row
                label = f'{cfg["name"]:<10} ({animal.x},{animal.y}) — {livestock_status(animal)}'
                put(stdscr, y, 2, label,
                    curses.A_REVERSE if first + row == cursor else 0)

        footer = h - 7
        buy_line = (
            f'Покупка в деревне: [1] курица {LIVESTOCK["chicken"]["price"]}  '
            f'[2] корова {LIVESTOCK["cow"]["price"]}  '
            f'[3] овца {LIVESTOCK["sheep"]["price"]}'
        )
        put(stdscr, footer, 2, buy_line)
        put(stdscr, footer + 1, 2,
            '[f] кормить выбранное  [F] кормить всех', curses.A_DIM)
        put(stdscr, footer + 2, 2,
            '[Enter] собрать выбранное  [A] собрать всё', curses.A_DIM)
        put(stdscr, footer + 3, 2, msg)
        put(stdscr, h - 2, 2,
            '↑/↓ или w/s: выбор   Esc/q: закрыть', curses.A_DIM)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (27, ord('q')):
            return
        if key in (curses.KEY_UP, ord('w'), ord('k')) and animals:
            cursor = max(0, cursor - 1)
            msg = ''
        elif key in (curses.KEY_DOWN, ord('s'), ord('j')) and animals:
            cursor = min(len(animals) - 1, cursor + 1)
            msg = ''
        elif 0 <= key < 256 and chr(key) in purchase_keys:
            msg = buy_livestock(state, purchase_keys[chr(key)])
        elif key == ord('f') and animals:
            msg = feed_livestock(state, animals[cursor])
        elif key == ord('F'):
            msg = feed_all_livestock(state)
        elif key in (10, 13, curses.KEY_ENTER) and animals:
            msg = collect_livestock(state, animals[cursor])
        elif key == ord('A'):
            msg = collect_all_livestock(state)


# ---------- Книга навыков ----------
def skills_screen(stdscr, state):
    """Книга навыков: уровень, опыт, очки навыков и изучение навыков."""
    player = state['player']
    msg = ''
    skills_order = list(SKILLS.items())

    while True:
        need = xp_to_next(player.level)
        bar_w = 20
        filled = min(bar_w, player.xp * bar_w // max(1, need))
        stdscr.erase()
        put(stdscr, 1, 2, '=== Книга навыков ===', curses.A_BOLD)
        put(stdscr, 3, 2, f'Уровень {player.level}')
        put(stdscr, 4, 2,
            f'Опыт {player.xp}/{need}  [{"█" * filled}{"░" * (bar_w - filled)}]')
        put(stdscr, 5, 2, f'Очки навыков: {player.skill_points}')

        if skills_order:
            put(stdscr, 7, 2, 'Навыки:', curses.A_BOLD)
            for i, (sid, sk) in enumerate(skills_order):
                rank = player.skills.get(sid, 0)
                max_rank = sk.get('max_rank', 1)
                unlock = sk.get('unlock_level', 1)
                y = 8 + 2 * i
                if player.level < unlock:
                    put(stdscr, y, 2, f'[{i + 1}] {sk["name"]}  [закрыт]', curses.A_DIM)
                    put(stdscr, y + 1, 4, f'Откроется на уровне {unlock}.', curses.A_DIM)
                else:
                    put(stdscr, y, 2, f'[{i + 1}] {sk["name"]}  [{rank}/{max_rank}]', curses.A_BOLD)
                    desc = sk.get('desc', '')
                    if rank >= max_rank:
                        status = f'{desc} Изучено максимально.'
                    elif player.skill_points > 0:
                        status = f'{desc} Нажми {i + 1}, чтобы вложить очко.'
                    else:
                        status = f'{desc} Нужны очки навыков.'
                    put(stdscr, y + 1, 4, status, curses.A_DIM)
            help_y = 8 + 2 * len(skills_order) + 1
        else:
            put(stdscr, 7, 2,
                'Навыков пока нет — они появятся в будущих обновлениях.', curses.A_DIM)
            help_y = 9
        if msg:
            put(stdscr, help_y, 2, msg, curses.A_BOLD)
        put(stdscr, stdscr.getmaxyx()[0] - 2, 2,
            ' 1..9: изучать   Esc/q/b: закрыть', curses.A_DIM)
        stdscr.refresh()
        k = stdscr.getch()
        if k in (27, ord('q'), ord('b')):
            return False
        if skills_order and ord('1') <= k <= ord('9'):
            idx = k - ord('1')
            if 0 <= idx < len(skills_order):
                _, msg = spend_skill_point(state, skills_order[idx][0])


# ---------- Контекстное взаимодействие ----------


def _owner_description(entity):
    owner = getattr(entity, 'owner', None)
    if owner == 'player' or entity.kind == 'livestock':
        return 'Ты'
    if owner == 'local':
        return getattr(entity, 'owner_name', None) or 'Местный фермер'
    return getattr(entity, 'owner_name', None) or 'Неизвестен'


def _entity_info_screen(stdscr, state, entity):
    """Показывает сведения о существе; ничего не атакует автоматически."""
    msg = ''
    is_owned = (entity.kind == 'livestock'
                or getattr(entity, 'owner', None) == 'player')

    while True:
        stdscr.erase()
        put(stdscr, 1, 2, f'=== {entity.name} ===', curses.A_BOLD)
        put(stdscr, 3, 2, f'Отношение: {attitude_label(entity)}')
        profession = getattr(entity, 'profession_name', None)
        if profession:
            put(stdscr, 4, 2, f'Профессия: {profession}')
            task = getattr(entity, 'current_task', None) or 'занимается своими делами'
            put(stdscr, 5, 2, f'Сейчас: {task}')
        has_owner = (entity.kind in ('animal', 'livestock')
                     or getattr(entity, 'owner', None) == 'player')
        info_offset = 2 if getattr(entity, 'profession_name', None) else 0
        health_y = (5 if has_owner else 4) + info_offset
        if has_owner:
            put(stdscr, 4 + info_offset, 2,
                f'Владелец: {_owner_description(entity)}')
        put(stdscr, health_y, 2,
            f'Здоровье: {max(0, entity.hp)}/{entity.maxhp}')

        if entity.kind == 'livestock' and entity.livestock_type in LIVESTOCK:
            cfg = LIVESTOCK[entity.livestock_type]
            put(stdscr, 8, 2, f'Вид: {cfg["name"]}')
            put(stdscr, 9, 2, f'Состояние: {livestock_status(entity)}')
            feed_name = ITEMS.get(cfg.get('feed_item', 'hay'), {}).get(
                'name', 'корм').lower()
            put(stdscr, 11, 2, f'[f] Покормить: {feed_name}')
            put(stdscr, 12, 2, '[Enter] Забрать готовую продукцию')
            put(stdscr, 13, 2, '[m] Открыть управление всей фермой')
        elif entity.kind == 'animal':
            owner = _owner_description(entity)
            if owner == 'Неизвестен':
                desc = 'Нейтральное животное; не принадлежит твоей ферме.'
            else:
                desc = f'Чужое животное. Хозяин: {owner}.'
            put(stdscr, 8, 2, desc)
            put(stdscr, 10, 2, 'Взаимодействие не позволяет забрать или доить его.')
        elif entity.attitude == 'hostile':
            put(stdscr, 8, 2, 'Существо враждебно настроено.')
            put(stdscr, 10, 2, 'Для атаки используй Shift+направление или f.')
        elif is_owned:
            put(stdscr, 8, 2, 'Это существо принадлежит тебе.')
        elif profession:
            settlement_id = getattr(entity, 'settlement_id', None)
            if settlement_id is not None:
                put(stdscr, 7, 2, f'Поселение: Деревня {settlement_id + 1}')
            if getattr(entity, 'caravan_active', False):
                cargo = getattr(entity, 'cargo', {})
                cargo_text = ', '.join(f'{item} x{amount}'
                                       for item, amount in sorted(cargo.items())) or 'пусто'
                put(stdscr, 8, 2, f'Караван: {entity.current_task}')
                put(stdscr, 9, 2, f'Груз: {cargo_text[:55]}')
            else:
                put(stdscr, 8, 2,
                    f'Рабочее место: {getattr(entity, "work_pos", (entity.x, entity.y))}')
        else:
            put(stdscr, 8, 2, 'Существо не предлагает особых действий.')

        if msg:
            put(stdscr, 14, 2, msg, curses.A_BOLD)
        help_text = ('f: кормить  Enter: собрать  m: вся ферма  Esc/q: закрыть'
                     if entity.kind == 'livestock' else 'Esc/q/Enter: закрыть')
        put(stdscr, stdscr.getmaxyx()[0] - 2, 2, help_text, curses.A_DIM)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (27, ord('q')):
            return False
        if entity.kind == 'livestock' and entity in state['world'].entities:
            if state.get('mode') == 'combat' and key in (ord('f'), 10, 13,
                                                           curses.KEY_ENTER, ord('m')):
                msg = 'Во время боя нельзя ухаживать за животными.'
            elif key == ord('f'):
                msg = feed_livestock(state, entity)
            elif key in (10, 13, curses.KEY_ENTER):
                msg = collect_livestock(state, entity)
            elif key == ord('m'):
                livestock_screen(stdscr, state)
                msg = 'Ты вернулся к животному.'
        elif key in (10, 13, curses.KEY_ENTER):
            return False


def elder_dialog_screen(stdscr, state, elder):
    """Постоянно доступный разговор со Старейшиной.

    Информацию о деревне и задания можно посмотреть в любое время суток;
    торговля и услуги остаются привязаны к дневному рабочему времени.
    """
    msg = 'Рад тебя видеть. Чем могу помочь?'
    raw_village_id = getattr(elder, 'settlement_id', None)
    if raw_village_id is None or raw_village_id < 0:
        raw_village_id = getattr(elder, 'village', 0)
    village_id = int(raw_village_id)
    settlements = getattr(state['world'], 'settlements', [])
    settlement = (settlements[village_id]
                  if 0 <= village_id < len(settlements) else None)

    while True:
        stdscr.erase()
        put(stdscr, 1, 2, '=== Разговор со Старейшиной ===', curses.A_BOLD)
        put(stdscr, 3, 2, f'День {state.get("day_number", 1)} · '
            f'{clock_text(state)} · {phase_label(state)}')
        put(stdscr, 5, 2, msg)
        if settlement:
            put(stdscr, 7, 2,
                f'{settlement.name}: {settlement.population} жителей, '
                f'казна {settlement.treasury} золота.')
        else:
            put(stdscr, 7, 2, 'Экономические данные деревни пока недоступны.', curses.A_DIM)
        put(stdscr, 10, 2, '[v] Состояние и экономика деревни')
        story_quest = getattr(state.get('player'), 'story_quest', None)
        quest_row = 11
        if isinstance(story_quest, dict):
            story_text = story_quest.get('text') or 'Активно сюжетное задание.'
            put(stdscr, quest_row, 2, f'Сюжет: {story_text}')
            quest_row += 1
        if state.get('player') and state['player'].quest is None:
            quest_id = next_quest(state['player'])
            if quest_id:
                put(stdscr, quest_row, 2, f'[5] Взять задание: {QUESTS[quest_id]["text"]}')
            else:
                put(stdscr, quest_row, 2, 'Все задания выполнены.', curses.A_DIM)
        else:
            q = QUESTS[state['player'].quest]
            progress = min(state['player'].quest_progress, q['target'])
            put(stdscr, quest_row, 2,
                f'[5] Задание: {q["text"]} [{progress}/{q["target"]}]')
        # Старейшина доступен для торговли весь световой рабочий день.
        # Не требуем, чтобы ИИ уже успел обновить current_task после старта
        # мира или чтобы NPC строго стоял на одной пиксельной рабочей клетке.
        working = state.get('day_phase') == 'day'
        if working:
            put(stdscr, 13, 2, '[t] Торговля, продажа и услуги')
        else:
            put(stdscr, 13, 2, 'Торговля закрыта: Старейшина принимает посетителей днём.',
                curses.A_DIM)
        put(stdscr, stdscr.getmaxyx()[0] - 2, 2,
            'v: деревня   5: задание   t: торговля днём   Esc/q: закончить разговор',
            curses.A_DIM)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (27, ord('q')):
            return False
        if key == ord('v'):
            village_overview_screen(stdscr, state, elder)
            msg = 'Вот текущее состояние нашего поселения.'
        elif key == ord('5'):
            msg = quest_action(state)
        elif key == ord('t'):
            if working:
                trade(stdscr, state, elder)
                msg = 'Ты возвращаешься к разговору со Старейшиной.'
            else:
                msg = 'Приходи днём: сейчас ратуша закрыта для торговли.'


def _interact_with_entity(stdscr, state, entity):
    """Выполняет действие только после явного нажатия t и выбора цели."""
    if state.get('mode') == 'combat':
        if entity.kind == 'chest' or (entity.kind == 'peaceful' and not entity.angry):
            state['log'].append('Во время боя нельзя открывать сундуки или торговать.')
            return False
        return _entity_info_screen(stdscr, state, entity)
    if entity.kind == 'chest':
        return open_chest(state, entity)
    profession = getattr(entity, 'profession', None)
    if (getattr(entity, 'elder', False) or profession == 'elder') \
            and entity.attitude != 'hostile':
        # Старейшина всегда доступен для разговора и просмотра деревни,
        # даже ночью или пока идёт к дому/ратуше.
        elder_dialog_screen(stdscr, state, entity)
        return False
    if entity.kind == 'peaceful' and not entity.angry:
        if profession == 'trader':
            expected_task = 'торгует на рынке'
            is_available = (state.get('day_phase') == 'day'
                            and getattr(entity, 'current_task', None) == expected_task
                            and (entity.x, entity.y) == getattr(
                                entity, 'schedule_target', (entity.x, entity.y)))
            if is_available:
                trade(stdscr, state, entity)
            else:
                task = getattr(entity, 'current_task', 'сейчас отдыхает')
                state['log'].append(
                    f'{entity.name} сейчас не принимает посетителей: {task}.')
                _entity_info_screen(stdscr, state, entity)
        else:
            _entity_info_screen(stdscr, state, entity)
        return False
    return _entity_info_screen(stdscr, state, entity)


def interaction_screen(stdscr, state):
    """Взаимодействие с лестницей или соседними существами/объектами."""
    player = state['player']
    level = state['current']
    tile = level.grid[player.y][player.x]

    # Лестницы — тоже явное взаимодействие, а не побочный эффект движения.
    if tile == STAIRS_DOWN:
        if level.is_dungeon and level.depth >= DUNGEON_DEPTH:
            state['log'].append('Ниже лестницы нет.')
            return False
        leave_combat(state, quiet=True)
        descend(state)
        check_threats(state)
        return False
    if tile == STAIRS_UP:
        leave_combat(state, quiet=True)
        ascend(state)
        check_threats(state)
        return False

    targets = [entity for entity in level.entities
               if entity.hp > 0
               and max(abs(entity.x - player.x), abs(entity.y - player.y)) <= 1]
    targets.sort(key=lambda entity: (
        max(abs(entity.x - player.x), abs(entity.y - player.y)),
        entity.y, entity.x, entity.name,
    ))

    if not targets:
        state['log'].append('Рядом нет объектов или существ для взаимодействия.')
        return False
    if len(targets) == 1:
        return _interact_with_entity(stdscr, state, targets[0])

    cursor = 0
    while True:
        h, _w = stdscr.getmaxyx()
        visible_rows = max(1, h - 8)
        first = max(0, min(cursor - visible_rows // 2,
                           len(targets) - visible_rows))
        stdscr.erase()
        put(stdscr, 1, 2, '=== Взаимодействие ===', curses.A_BOLD)
        put(stdscr, 2, 2, 'Рядом несколько целей. Выбери одну:', curses.A_DIM)
        for row, entity in enumerate(targets[first:first + visible_rows]):
            relation = attitude_label(entity)
            label = f'{entity.name:<22} [{relation}]'
            put(stdscr, 4 + row, 2, label,
                curses.A_REVERSE if first + row == cursor else 0)
        selected = targets[cursor]
        put(stdscr, h - 4, 2,
            f'Выбрано: {selected.name} — {attitude_label(selected)}')
        put(stdscr, h - 3, 2,
            'Enter: выбрать   ↑/↓ или j/k: список', curses.A_DIM)
        put(stdscr, h - 2, 2, 'Esc/q: закрыть', curses.A_DIM)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (27, ord('q')):
            return False
        if key in (curses.KEY_UP, ord('w'), ord('k')):
            cursor = (cursor - 1) % len(targets)
        elif key in (curses.KEY_DOWN, ord('s'), ord('j')):
            cursor = (cursor + 1) % len(targets)
        elif key in (10, 13, curses.KEY_ENTER, ord(' ')):
            return _interact_with_entity(stdscr, state, targets[cursor])
