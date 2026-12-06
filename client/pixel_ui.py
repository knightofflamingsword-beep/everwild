"""Interactive Pygame UI for the experimental Everwild graphical client.

All state-changing operations are sent to the existing authoritative server.
This module owns presentation and input only; it does not simulate gameplay.
"""
from __future__ import annotations

import math
import textwrap

import pygame

from keymap import HOTKEYS, direction_for_char, normalize_pygame_event

from game_support import data as game_data

ITEMS = game_data.ITEMS
CROPS = game_data.CROPS
CROP_SEED_TO_ID = game_data.CROP_SEED_TO_ID
RECIPES = game_data.RECIPES
RECIPE_CATEGORIES = game_data.RECIPE_CATEGORIES
CRAFTING_STATIONS = game_data.CRAFTING_STATIONS
SKILLS = game_data.SKILLS
LIVESTOCK = game_data.LIVESTOCK
MAX_LIVESTOCK = game_data.MAX_LIVESTOCK
SELL_PRICES = game_data.SELL_PRICES
KIND_NAMES = game_data.KIND_NAMES
SHOP_KEYS = "123456789abcdefghijklmnoprstuvxyz"

# Ammo items are identified from weapon definitions instead of duplicating
# the bow/crossbow/throwing-weapon mapping in the UI.
AMMO_ITEM_IDS = frozenset(
    info.get("ammo") for info in ITEMS.values()
    if info.get("kind") == "weapon" and info.get("ammo")
)
INVENTORY_CATEGORY_LABELS = (
    ("all", "Все"),
    ("weapon", "Оружие"),
    ("tool", "Инструменты"),
    ("food", "Еда"),
    ("material", "Материалы"),
    ("ammo", "Боеприпасы"),
    ("other", "Прочее"),
)

# A warm woodland palette: deep forest shadows, walnut panels and parchment text.
BG = (36, 43, 35)
PANEL = (61, 49, 38)
PANEL_ALT = (83, 66, 46)
BORDER = (163, 126, 72)
TEXT = (247, 234, 202)
MUTED = (190, 177, 145)
ACCENT = (241, 190, 91)
GOOD = (145, 190, 105)
WARN = (224, 165, 87)
BAD = (206, 105, 83)
BLUE = (123, 180, 190)


def _name(item_id: str) -> str:
    return ITEMS.get(item_id, {}).get("name", item_id)


def _stack_map(me: dict) -> dict[str, int]:
    result = {}
    for row in me.get("inventory", []) or []:
        if isinstance(row, (list, tuple)) and len(row) == 2:
            item_id, amount = row
            if isinstance(item_id, str) and type(amount) is int and amount > 0:
                result[item_id] = amount
    result["gold"] = max(0, int(me.get("gold", result.get("gold", 0))))
    return result


class PixelUI:
    """Mouse/keyboard modal UI for the Pygame client."""

    def __init__(self, game):
        self.game = game
        self.stack: list[dict] = []
        self.active_entity = None
        self.active_npc = None
        self.dialog_event = None
        self.farm_data = None
        self.village_data = None
        self.toast = ""
        self.toast_until = 0.0
        self.hitboxes: list[tuple[pygame.Rect, str, object]] = []
        self.side_panel: str | None = None

    @property
    def modal(self):
        return self.stack[-1] if self.stack else None

    def notify(self, message: str):
        if message:
            self.toast = str(message)
            self.toast_until = pygame.time.get_ticks() / 1000.0 + 4.0

    def push(self, kind: str, **values):
        self.stack.append({"kind": kind, "cursor": 0, "scroll": 0, **values})

    def open(self, kind: str, **values):
        self.stack.clear()
        self.push(kind, **values)

    def close(self):
        if self.stack:
            self.stack.pop()
        self.hitboxes.clear()

    def send(self, command: str, **payload):
        self.game.send_action(command, **payload)

    def on_message(self, packet: dict):
        kind = packet.get("t")
        if kind == "livestock":
            self.farm_data = packet
            self.update_entity_index()
            if self.modal and self.modal["kind"] in ("livestock", "entity"):
                self.modal["message"] = self.toast
        elif kind == "village":
            self.village_data = packet
            if self.modal and self.modal["kind"] == "village":
                self.modal["data"] = packet
        elif kind == "dialog":
            if packet.get("kind") == "trader":
                if self.active_entity:
                    self.active_npc = self.active_entity
                self.push("trade", name=packet.get("name", "Торговец"))
            else:
                self.dialog_event = packet
                if self.modal and self.modal["kind"] == "dialogue":
                    self.modal["event"] = packet
                    self.modal["cursor"] = 0
                else:
                    self.push("dialogue", event=packet)
        elif kind == "dialog_end":
            if self.modal and self.modal["kind"] == "dialogue":
                self.close()
            if packet.get("reason") == "finished":
                self.notify("Разговор завершён.")
        elif kind == "entity":
            if self.active_entity:
                if self.active_entity.get("kind") == "livestock":
                    self.send("livestock", action="list")
                self.push("entity", entity=self.active_entity, info=packet)
            else:
                self.push("entity", entity={}, info=packet)
        elif kind == "shop":
            self.push("shop", offers=packet.get("items", []))

    def toggle_side_panel(self, tab=None):
        """Show statistics or quests without blocking movement."""
        if tab not in (None, "stats", "quests"):
            raise ValueError("Неизвестная боковая панель")
        if tab is None:
            self.side_panel = None if self.side_panel else "stats"
        elif self.side_panel == tab:
            self.side_panel = None
        else:
            self.side_panel = tab
        return self.side_panel

    def open_pause(self):
        """Open a local pause/settings overlay; the shared server keeps running."""
        self.side_panel = None
        self.open("pause", cursor=0)

    def open_journal(self):
        """Open the scrollable event journal, keeping the newest entries at the bottom."""
        self.open("journal", scroll=0)

    def _pause_action(self, action):
        if action == "resume":
            self.close()
        elif action == "sound":
            enabled = self.game._toggle_sound()
            self.notify("Звуки включены." if enabled else "Звуки выключены.")
        elif action == "fullscreen":
            fullscreen = self.game.toggle_fullscreen()
            self.notify("Полноэкранный режим." if fullscreen else "Оконный режим.")
        elif action == "quit":
            self.game.closed = True

    def open_inventory(self):
        self.open("inventory", inventory_category="all")

    def open_crafting(self):
        self.open("crafting", tab="recipes", placing=False, message="")

    def open_skills(self):
        self.open("skills", message="")

    def open_livestock(self):
        level = (self.game.state or {}).get("level", {})
        if level.get("dungeon"):
            self.notify("Животными можно управлять только на поверхности.")
            return
        self.farm_data = None
        self.open("livestock", message="")
        self.send("livestock", action="list")

    def open_interaction(self):
        self.active_entity = None
        self.active_npc = None
        state = self.game.state or {}
        me = state.get("me", {})
        px, py = int(me.get("x", 0)), int(me.get("y", 0))
        targets = [
            entity for entity in state.get("entities", [])
            if int(entity.get("hp", 0)) > 0
            and max(abs(int(entity.get("x", 0)) - px),
                    abs(int(entity.get("y", 0)) - py)) <= 1
        ]
        targets.sort(key=lambda e: (
            max(abs(int(e.get("x", 0)) - px), abs(int(e.get("y", 0)) - py)),
            int(e.get("y", 0)), int(e.get("x", 0)), str(e.get("name", "")),
        ))
        # The server checks stairs before nearby entities; a plain interact is
        # also valid when the list is empty and produces the correct feedback.
        if len(targets) <= 1:
            self.active_entity = targets[0] if targets else None
            self.active_npc = self.active_entity
            self.send("interact", index=0)
            return
        self.open("interaction", targets=targets)

    def _selected(self, items):
        if not items:
            return None
        cursor = self.modal.get("cursor", 0)
        cursor = max(0, min(cursor, len(items) - 1))
        self.modal["cursor"] = cursor
        return items[cursor]

    def _items(self):
        me = (self.game.state or {}).get("me", {})
        counts = _stack_map(me)
        return [(key, count) for key, count in counts.items()
                if key in ITEMS and count > 0 and key != "gold"]

    @staticmethod
    def _inventory_category_for_item(item_id):
        info = ITEMS.get(item_id, {})
        if item_id in AMMO_ITEM_IDS:
            return "ammo"
        return {
            "weapon": "weapon",
            "tool": "tool",
            "consumable": "food",
            "material": "material",
        }.get(info.get("kind"), "other")

    def _inventory_tabs(self):
        stacks = self._items()
        counts = {category: 0 for category, _label in INVENTORY_CATEGORY_LABELS}
        counts["all"] = len(stacks)
        for item_id, _amount in stacks:
            counts[self._inventory_category_for_item(item_id)] += 1
        tabs = [
            (category, label, counts[category])
            for category, label in INVENTORY_CATEGORY_LABELS
            if category != "other" or counts["other"] > 0
        ]
        return tabs

    def _inventory_items(self, category=None):
        category = category or (self.modal or {}).get("inventory_category", "all")
        stacks = self._items()
        if category == "all":
            return stacks
        return [
            (item_id, amount) for item_id, amount in stacks
            if self._inventory_category_for_item(item_id) == category
        ]

    def _set_inventory_category(self, category):
        if not self.modal or self.modal.get("kind") != "inventory":
            return
        available = {item[0] for item in self._inventory_tabs()}
        if category not in available:
            return
        self.modal["inventory_category"] = category
        self.modal["cursor"] = 0
        self.modal["scroll"] = 0

    def _cycle_inventory_category(self, direction):
        tabs = self._inventory_tabs()
        if not tabs:
            return
        categories = [item[0] for item in tabs]
        current = (self.modal or {}).get("inventory_category", "all")
        try:
            index = categories.index(current)
        except ValueError:
            index = 0
        self._set_inventory_category(
            categories[(index + direction) % len(categories)]
        )

    def _item_action(self):
        selected = self._selected(self._inventory_items())
        if not selected:
            return
        item_id, _count = selected
        info = ITEMS[item_id]
        if info.get("kind") in ("weapon", "tool") or item_id in CROP_SEED_TO_ID:
            self.send("equip", item=item_id)
        elif info.get("heal"):
            self.send("use", item=item_id)
        else:
            self.notify("С этим предметом нельзя выполнить действие из инвентаря.")

    def _recipes(self):
        return list(RECIPES.items())

    def _stations(self):
        return list(CRAFTING_STATIONS.items())

    def _has_station(self, station_id):
        state = self.game.state or {}
        me = state.get("me", {})
        px, py = int(me.get("x", 0)), int(me.get("y", 0))
        level = state.get("level", {})
        reach = CRAFTING_STATIONS.get(station_id, {}).get("range", 1)
        return any(
            item.get("type") == station_id
            and max(abs(int(item.get("x", -999)) - px),
                    abs(int(item.get("y", -999)) - py)) <= reach
            for item in level.get("structures", [])
        )

    def _recipe_status(self, recipe):
        me = (self.game.state or {}).get("me", {})
        counts = _stack_map(me)
        station_id = recipe.get("station")
        if station_id and not self._has_station(station_id):
            return f"Нужна станция: {CRAFTING_STATIONS.get(station_id, {}).get('name', station_id)}", False
        missing = [_name(item) for item, amount in recipe.get("ingredients", {}).items()
                   if counts.get(item, 0) < amount]
        if missing:
            return "Не хватает: " + ", ".join(missing), False
        return "Можно изготовить", True

    def _craft_action(self):
        modal = self.modal
        if modal.get("tab") == "recipes":
            selected = self._selected(self._recipes())
            if selected:
                recipe_id, recipe = selected
                status, allowed = self._recipe_status(recipe)
                if allowed:
                    self.send("craft", recipe=recipe_id)
                else:
                    self.notify(status)
        else:
            selected = self._selected(self._stations())
            if selected:
                modal["placing"] = True
                modal["message"] = (
                    f"Укажи соседнюю клетку для установки: {selected[1]['name']}"
                )

    def _direction(self, event):
        char = getattr(event, "unicode", "") or ""
        direction = direction_for_char(char)
        if direction is not None:
            return direction
        return direction_for_char(
            pygame.key.name(event.key),
        )

    def _skill_action(self, index):
        skills = list(SKILLS.items())
        if 0 <= index < len(skills):
            skill_id, skill = skills[index]
            me = (self.game.state or {}).get("me", {})
            level = int(me.get("level", 1))
            rank = int((me.get("skills") or {}).get(skill_id, 0))
            if level < skill.get("unlock_level", 1):
                self.notify(f"Навык откроется на уровне {skill['unlock_level']}.")
            elif rank >= skill.get("max_rank", 1):
                self.notify("Навык уже изучен максимально.")
            elif int(me.get("skill_points", 0)) <= 0:
                self.notify("Нет очков навыков.")
            else:
                self.send("skill", id=skill_id)

    def _trade_action(self, action, **payload):
        self.send("trade", action=action, **payload)

    def _buy_livestock(self, species):
        if self.farm_data is None:
            self.send("livestock", action="list")
        self.send("livestock", action="buy", kind=species)

    def _livestock_index(self):
        selected = self._selected((self.farm_data or {}).get("animals", []))
        if selected is None:
            return None
        me = (self.game.state or {}).get("me", {})
        px, py = int(me.get("x", 0)), int(me.get("y", 0))
        return selected

    def handle_mouse(self, event):
        if event.type == pygame.MOUSEWHEEL and self.modal:
            if self.modal["kind"] == "village":
                self.modal["scroll"] = max(0, self.modal.get("scroll", 0) - event.y)
            elif self.modal["kind"] == "journal":
                self.modal["scroll"] = max(
                    0, self.modal.get("scroll", 0) + event.y,
                )
            else:
                self.modal["cursor"] = max(0, self.modal.get("cursor", 0) - event.y)
            return True
        if event.type != pygame.MOUSEBUTTONDOWN or event.button != 1:
            return False
        for rect, action, payload in reversed(self.hitboxes):
            if rect.collidepoint(event.pos):
                if action == "side_tab":
                    self.side_panel = str(payload)
                elif action == "side_close":
                    self.side_panel = None
                elif action == "pause_action":
                    self._pause_action(str(payload))
                elif action == "row":
                    if self.modal:
                        self.modal["cursor"] = int(payload)
                elif action == "tab":
                    self.modal["tab"] = payload
                    self.modal["placing"] = False
                elif action == "inventory_category":
                    self._set_inventory_category(str(payload))
                elif action == "close":
                    self.close()
                elif action == "open_modal":
                    self.push(str(payload))
                elif action == "trade_action":
                    self._trade_action(str(payload))
                elif action == "primary":
                    self._activate()
                elif action == "secondary":
                    self._secondary()
                return True
        return bool(self.modal)

    def _secondary(self):
        if not self.modal:
            return
        kind = self.modal["kind"]
        if kind == "livestock":
            self.send("livestock", action="feed_all")
        elif kind == "sell":
            selected = self._selected(self._items())
            if selected:
                self._trade_action("sell", item=selected[0], amount=selected[1])
        elif kind == "trade":
            self._trade_action("sell_meat")

    def _activate(self):
        if not self.modal:
            return
        kind = self.modal["kind"]
        if kind == "inventory":
            self._item_action()
        elif kind == "crafting":
            self._craft_action()
        elif kind == "skills":
            self._skill_action(self.modal.get("cursor", 0))
        elif kind == "interaction":
            targets = self.modal.get("targets", [])
            target = self._selected(targets)
            if target:
                self.active_entity = target
                self.active_npc = target
                self.close()
                targets_now = self.game.state.get("entities", [])
                me = self.game.state.get("me", {})
                px, py = int(me.get("x", 0)), int(me.get("y", 0))
                ordered = sorted(
                    [e for e in targets_now if int(e.get("hp", 0)) > 0
                     and max(abs(int(e.get("x", 0)) - px),
                             abs(int(e.get("y", 0)) - py)) <= 1],
                    key=lambda e: (
                        max(abs(int(e.get("x", 0)) - px),
                            abs(int(e.get("y", 0)) - py)),
                        int(e.get("y", 0)), int(e.get("x", 0)), str(e.get("name", "")),
                    ),
                )
                index = next((i for i, e in enumerate(ordered)
                              if (e.get("x"), e.get("y"), e.get("name")) ==
                                 (target.get("x"), target.get("y"), target.get("name"))), 0)
                self.send("interact", index=index)
        elif kind == "livestock":
            animals = (self.farm_data or {}).get("animals", [])
            selected = self._selected(animals)
            if selected is not None:
                index = self.modal.get("cursor", 0)
                self.send("livestock", action="collect", index=index)
        elif kind == "sell":
            selected = self._selected(self._items())
            if selected:
                self._trade_action("sell", item=selected[0], amount=1)
        elif kind == "shop":
            offers = self.modal.get("offers", [])
            offer = self._selected(offers)
            if offer:
                self._trade_action("shop_buy", item=offer.get("id"))
        elif kind == "dialogue":
            choices = (self.modal.get("event") or {}).get("choices", [])
            choice = self._selected(choices)
            if choice:
                self.send("dialogue", choice=choice.get("id"))
        elif kind == "entity":
            entity = self.modal.get("entity", {})
            if entity.get("kind") == "livestock":
                index = self.modal.get("livestock_index")
                if type(index) is int:
                    self.send("livestock", action="collect", index=index)
        elif kind == "trade":
            self._trade_action("buy_potion")
        elif kind == "village":
            self.close()

    def _handle_modal_key(self, event):
        modal = self.modal
        kind = modal["kind"]
        key, char = normalize_pygame_event(event)
        lower = char.lower()
        if kind == "journal":
            if key == pygame.K_ESCAPE or lower == "q":
                self.close()
            elif lower == "k":
                modal["scroll"] = min(80, modal.get("scroll", 0) + 1)
            elif lower == "j":
                modal["scroll"] = max(0, modal.get("scroll", 0) - 1)
            return True
        if kind == "pause":
            actions = ("resume", "sound", "fullscreen", "quit")
            if key == pygame.K_ESCAPE:
                self.close()
            elif lower == "k":
                modal["cursor"] = (modal.get("cursor", 0) - 1) % len(actions)
            elif lower == "j":
                modal["cursor"] = (modal.get("cursor", 0) + 1) % len(actions)
            elif key in (pygame.K_RETURN, pygame.K_SPACE):
                self._pause_action(actions[modal.get("cursor", 0) % len(actions)])
            return True
        close_shortcuts = {
            "inventory": {HOTKEYS["inventory"].lower()},
            "crafting": {HOTKEYS["crafting"].lower()},
            "skills": {HOTKEYS["skills"].lower()},
        }
        if (key == pygame.K_ESCAPE or lower == "q"
                or lower in close_shortcuts.get(kind, set())):
            if kind == "dialogue":
                self.send("dialogue", choice="__close__")
            self.close()
            return True
        if kind == "dialogue":
            dialogue = modal.get("event") or {}
            choices = dialogue.get("choices", [])
            if lower == "v" and dialogue.get("dialogue_id") == "elder":
                self.village_data = None
                self.send("village")
                self.push("village", data=None)
            elif char.isdigit() and "1" <= char <= "9":
                idx = int(char) - 1
                if idx < len(choices):
                    self.send("dialogue", choice=choices[idx].get("id"))
            elif lower == "k":
                modal["cursor"] = max(0, modal.get("cursor", 0) - 1)
            elif lower == "j":
                modal["cursor"] = min(max(0, len(choices) - 1), modal.get("cursor", 0) + 1)
            elif key in (pygame.K_RETURN, pygame.K_SPACE):
                self._activate()
            return True

        if kind == "crafting":
            if key == pygame.K_TAB:
                modal["tab"] = "stations" if modal.get("tab") == "recipes" else "recipes"
                modal["cursor"] = 0
                modal["placing"] = False
                return True
            if modal.get("placing"):
                direction = self._direction(event)
                if direction:
                    station = self._selected(self._stations())
                    if station:
                        self.send("build", station=station[0],
                                  dx=direction[0], dy=direction[1])
                    modal["placing"] = False
                    return True
                return True
            if key in (pygame.K_RETURN, pygame.K_SPACE):
                self._activate()
                return True

        if kind == "inventory":
            if lower == "h":
                self._cycle_inventory_category(-1)
                return True
            if lower == "l":
                self._cycle_inventory_category(1)
                return True

        # Every modal list uses J/K; H/L remain reserved for inventory tabs.
        if kind == "village":
            if lower == "k":
                modal["scroll"] = max(0, modal.get("scroll", 0) - 1)
            elif lower == "j":
                modal["scroll"] = modal.get("scroll", 0) + 1
            return True

        if lower == "k":
            modal["cursor"] = max(0, modal.get("cursor", 0) - 1)
            return True
        if lower == "j":
            modal["cursor"] = modal.get("cursor", 0) + 1
            return True
        elif kind == "inventory":
            if key in (pygame.K_RETURN, pygame.K_SPACE, pygame.K_u):
                self._activate()
                return True
        elif kind == "skills":
            if char.isdigit() and "1" <= char <= "9":
                self._skill_action(int(char) - 1)
            elif key in (pygame.K_RETURN, pygame.K_SPACE):
                self._activate()
            return True
        elif kind == "livestock":
            if char in ("1", "2", "3"):
                species = {"1": "chicken", "2": "cow", "3": "sheep"}[char]
                self.send("livestock", action="buy", kind=species)
            elif char == "f":
                self.send("livestock", action="feed", index=modal.get("cursor", 0))
            elif char == "F":
                self.send("livestock", action="feed_all")
            elif lower == "c":
                self.send("livestock", action="collect_all")
            elif key in (pygame.K_RETURN, pygame.K_SPACE):
                self._activate()
            return True
        elif kind == "trade":
            if lower == "1":
                self._trade_action("buy_potion")
            elif lower == "2":
                self._trade_action("upgrade_weapon")
            elif lower == "3":
                self._trade_action("upgrade_armor")
            elif lower == "4":
                self._trade_action("sell_meat")
            elif lower == "x":
                self.push("sell")
            elif lower == "b":
                self.push("shop")
            elif lower == "v" and self.active_npc and (
                    self.active_npc.get("elder") or self.active_npc.get("job") == "elder"):
                self.village_data = None
                self.send("village")
                self.push("village", data=None)
            elif lower == "5" and self.active_npc and self.active_npc.get("elder"):
                self._trade_action("quest")
            elif key in (pygame.K_RETURN, pygame.K_SPACE):
                self._activate()
            return True
        elif kind == "sell":
            if lower == "x":
                self._secondary()
            elif key in (pygame.K_RETURN, pygame.K_SPACE):
                self._activate()
            return True
        elif kind == "shop":
            if key in (pygame.K_RETURN, pygame.K_SPACE):
                self._activate()
            return True
        elif kind == "entity":
            entity = modal.get("entity", {})
            if lower == "f" and entity.get("kind") == "livestock":
                index = modal.get("livestock_index")
                if type(index) is int:
                    self.send("livestock", action="feed", index=index)
            elif lower == "m" and entity.get("kind") == "livestock":
                self.open_livestock()
            elif key in (pygame.K_RETURN, pygame.K_SPACE):
                self._activate()
            return True
        elif kind == "village":
            return True
        elif kind == "interaction":
            if key in (pygame.K_RETURN, pygame.K_SPACE):
                self._activate()
            return True
        return True

    def handle_key(self, event) -> bool:
        """Return True if the modal UI consumed the key event."""
        if not self.modal or event.type != pygame.KEYDOWN:
            return False
        return self._handle_modal_key(event)

    def _panel(self, surface, title):
        width = min(820, surface.get_width() - 36)
        height = min(690, surface.get_height() - 36)
        rect = pygame.Rect((surface.get_width() - width) // 2,
                           (surface.get_height() - height) // 2,
                           width, height)
        shade = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 135))
        surface.blit(shade, (0, 0))
        shadow = rect.move(5, 6)
        pygame.draw.rect(surface, (17, 23, 20), shadow, border_radius=14)
        pygame.draw.rect(surface, PANEL, rect, border_radius=12)
        pygame.draw.rect(surface, BORDER, rect, 3, border_radius=12)
        inner = rect.inflate(-10, -10)
        pygame.draw.rect(surface, (112, 83, 52), inner, 1, border_radius=8)
        pygame.draw.line(
            surface, (190, 149, 83),
            (rect.x + 18, rect.y + 51), (rect.right - 18, rect.y + 51), 2,
        )
        self._text(surface, title, rect.x + 24, rect.y + 18,
                   color=ACCENT, font=self.game.font)
        self.hitboxes = [(pygame.Rect(rect.right - 42, rect.y + 12, 28, 28), "close", None)]
        self._text(surface, "×", rect.right - 36, rect.y + 13, color=TEXT)
        return rect

    def _text(self, surface, value, x, y, color=TEXT, font=None, max_width=None):
        font = font or self.game.small_font
        text = str(value)
        if max_width:
            pieces = []
            for paragraph in text.split("\n"):
                pieces.extend(textwrap.wrap(paragraph, width=max(8, int(max_width / max(6, font.size("M")[0])))) or [""])
            text = "\n".join(pieces)
        for i, line in enumerate(text.split("\n")):
            rendered = font.render(line, True, color)
            surface.blit(rendered, (x, y + i * (font.get_linesize() + 2)))

    def _button(self, surface, label, rect, action, payload=None, color=PANEL_ALT):
        pygame.draw.rect(surface, (45, 39, 31), rect.move(0, 2), border_radius=7)
        pygame.draw.rect(surface, color, rect, border_radius=7)
        pygame.draw.line(
            surface, (151, 117, 71),
            (rect.x + 5, rect.y + 2), (rect.right - 5, rect.y + 2), 1,
        )
        pygame.draw.rect(surface, BORDER, rect, 1, border_radius=7)
        rendered = self.game.small_font.render(label, True, TEXT)
        surface.blit(rendered, rendered.get_rect(center=rect.center))
        self.hitboxes.append((rect, action, payload))

    def draw(self, surface):
        if not self.modal:
            self.hitboxes = []
            if self.side_panel:
                self._draw_side_panel(surface)
            if self.toast and pygame.time.get_ticks() / 1000.0 < self.toast_until:
                rendered = self.game.small_font.render(self.toast, True, TEXT)
                rect = rendered.get_rect(midbottom=(surface.get_width() // 2,
                                                    surface.get_height() - 12))
                bg = rect.inflate(24, 14)
                pygame.draw.rect(surface, PANEL, bg, border_radius=8)
                pygame.draw.rect(surface, BORDER, bg, 1, border_radius=8)
                surface.blit(rendered, rect)
            return
        modal = self.modal
        kind = modal["kind"]
        titles = {
            "journal": "Журнал событий",
            "pause": "Пауза и настройки",
            "inventory": "Рюкзак", "crafting": "Ремесло",
            "skills": "Книга навыков", "livestock": "Ферма",
            "interaction": "Взаимодействие", "dialogue": "Разговор",
            "trade": "Торговля", "sell": "Продажа предметов",
            "shop": "Магазин", "entity": "Информация",
            "village": "Состояние деревни",
        }
        rect = self._panel(surface, titles.get(kind, "Everwild"))
        left, top = rect.x + 24, rect.y + 62
        width, height = rect.width - 48, rect.height - 100
        row_h = 44
        me = (self.game.state or {}).get("me", {})
        counts = _stack_map(me)

        if kind == "journal":
            self._draw_journal(surface, modal, left, top, width, height)
        elif kind == "pause":
            self._draw_pause(surface, modal, left, top, width, height)
        elif kind == "inventory":
            self._draw_inventory(surface, modal, left, top, width, height, row_h, me, counts)
        elif kind == "crafting":
            self._draw_crafting(surface, modal, left, top, width, height, row_h, counts)
        elif kind == "skills":
            self._draw_skills(surface, modal, left, top, width, height, row_h, me)
        elif kind == "livestock":
            self._draw_livestock(surface, modal, left, top, width, height, row_h)
        elif kind == "interaction":
            self._draw_interaction(surface, modal, left, top, width, height, row_h)
        elif kind == "dialogue":
            self._draw_dialogue(surface, modal, left, top, width, height, row_h)
        elif kind == "trade":
            self._draw_trade(surface, modal, left, top, width, height, row_h, me)
        elif kind == "sell":
            self._draw_sell(surface, modal, left, top, width, height, row_h, counts)
        elif kind == "shop":
            self._draw_shop(surface, modal, left, top, width, height, row_h, counts)
        elif kind == "entity":
            self._draw_entity(surface, modal, left, top, width, height)
        elif kind == "village":
            self._draw_village(surface, modal, left, top, width, height)
        footer = (
            "J/K или колесо: прокрутка · Esc: назад"
            if kind == "journal" else
            "Сетевой мир продолжает обновляться · Esc: вернуться"
            if kind == "pause" else
            "Enter: действие    H/L: категория    J/K: выбор    Esc: назад"
            if kind == "inventory" else
            "Enter: продать одну    X: продать стопку    J/K: выбор    Esc: назад"
            if kind == "sell" else
            "Enter: действие    J/K: выбор    Esc: назад"
        )
        self._text(surface, modal.get("message") or self.toast or footer,
                   left, rect.bottom - 32, color=WARN if modal.get("message") else MUTED,
                   max_width=width)

    def _draw_journal(self, surface, modal, left, top, width, height):
        """Draw up to 80 retained event lines with independent scrolling."""
        logs = list(self.game.logs[-80:])
        line_height = self.game.tiny_font.get_linesize() + 4
        visible_rows = max(1, height // line_height)
        max_scroll = max(0, len(logs) - visible_rows)
        scroll = max(0, min(max_scroll, int(modal.get("scroll", 0))))
        modal["scroll"] = scroll
        end = len(logs) - scroll
        start = max(0, end - visible_rows)
        content = pygame.Rect(left, top, width, min(height, visible_rows * line_height))
        previous_clip = surface.get_clip()
        surface.set_clip(previous_clip.clip(content))
        for row, line in enumerate(logs[start:end]):
            color = self.game._log_color(line)
            font = (
                getattr(self.game, "bold_tiny_font", None)
                if self.game._log_bold(line) else None
            ) or self.game.tiny_font
            rendered = font.render(str(line)[:180], True, color)
            surface.blit(rendered, (left + 4, top + row * line_height))
        surface.set_clip(previous_clip)
        if logs:
            hint = f"{end}/{len(logs)}"
            hint_surface = self.game.tiny_font.render(hint, True, MUTED)
            surface.blit(hint_surface, (left + width - hint_surface.get_width(),
                                        min(top + height - line_height, surface.get_height() - line_height)))

    def _pause_items(self):
        return (
            ("Продолжить", "resume"),
            (f"Звуки: {'Вкл.' if self.game.sound_enabled else 'Выкл.'}", "sound"),
            (f"Экран: {'Полный' if self.game.fullscreen else 'Оконный'}", "fullscreen"),
            ("Выйти из игры", "quit"),
        )

    def _draw_pause(self, surface, modal, left, top, width, height):
        items = self._pause_items()
        row_h = 54
        cursor = modal.get("cursor", 0) % len(items)
        modal["cursor"] = cursor
        for index, (label, action) in enumerate(items):
            rect = pygame.Rect(left, top + index * row_h, width, row_h - 7)
            self._button(
                surface, label, rect, "pause_action", action,
                color=(119, 83, 43) if index == cursor else PANEL_ALT,
            )
        self._text(
            surface,
            "Управление и время мира продолжаются на сервере, пока открыто это меню.",
            left, min(top + len(items) * row_h + 10, top + height - 24),
            color=WARN, max_width=width,
        )

    def _draw_side_panel(self, surface):
        state = self.game.state or {}
        me = state.get("me", {})
        tab = self.side_panel or "stats"
        width = min(330, max(250, surface.get_width() // 3))
        height = min(380, max(220, surface.get_height() - 100))
        rect = pygame.Rect(
            max(12, surface.get_width() - width - 16), 64, width, height,
        )
        pygame.draw.rect(surface, (17, 24, 21), rect, border_radius=10)
        pygame.draw.rect(surface, BORDER, rect, 2, border_radius=10)
        self._text(
            surface, "Статистика" if tab == "stats" else "Задания",
            rect.x + 16, rect.y + 12, color=ACCENT, font=self.game.font,
        )
        self._button(
            surface, "×", pygame.Rect(rect.right - 34, rect.y + 9, 24, 24),
            "side_close",
        )
        tab_y = rect.y + 44
        tab_w = (rect.width - 42) // 2
        self._button(
            surface, "Статистика",
            pygame.Rect(rect.x + 14, tab_y, tab_w, 30),
            "side_tab", "stats",
            color=(119, 83, 43) if tab == "stats" else PANEL_ALT,
        )
        self._button(
            surface, "Задания",
            pygame.Rect(rect.x + 20 + tab_w, tab_y, tab_w, 30),
            "side_tab", "quests",
            color=(119, 83, 43) if tab == "quests" else PANEL_ALT,
        )
        x, y = rect.x + 16, tab_y + 46
        gap = 27
        if tab == "stats":
            inventory_count = sum(
                max(0, int(row[1])) for row in me.get("inventory", [])
                if isinstance(row, (list, tuple)) and len(row) == 2
            )
            rows = (
                f"Персонаж: {me.get('name', self.game.name)}",
                f"Уровень: {me.get('level', 1)}",
                f"Здоровье: {me.get('hp', 0)}/{me.get('maxhp', 1)}",
                f"Опыт: {me.get('xp', 0)}/{me.get('xp_next', 0)}",
                f"Убийства: {me.get('kills', 0)}",
                f"Золото: {me.get('gold', 0)}",
                f"Предметов в рюкзаке: {inventory_count}",
            )
        else:
            quest = me.get("quest") or {}
            story = me.get("story_quest") or {}
            rows = []
            if quest:
                progress = min(
                    int(quest.get("progress", 0)),
                    max(0, int(quest.get("target", 0))),
                )
                rows.extend((
                    "Активное задание",
                    str(quest.get("text") or quest.get("id") or "Задание"),
                    f"Прогресс: {progress}/{quest.get('target', 0)}",
                ))
            elif story:
                rows.extend((
                    "Сюжетное задание",
                    str(story.get("text") or story.get("stage") or "Продолжить сюжет"),
                ))
            else:
                rows.append("Активных заданий нет.")
            completed = (
                len(me.get("quests_done", []))
                + len(me.get("story_quests_done", []))
            )
            rows.extend(("", f"Выполнено заданий: {completed}"))
        for line in rows:
            self._text(surface, line, x, y, color=TEXT, max_width=rect.width - 32)
            y += gap

    def _draw_rows(self, surface, rows, left, top, width, height, row_h, modal):
        max_rows = max(1, height // row_h)
        cursor = modal.get("cursor", 0)
        first = max(0, min(cursor - max_rows // 2, len(rows) - max_rows))
        modal["scroll"] = first
        for i, row in enumerate(rows[first:first + max_rows]):
            index = first + i
            y = top + i * row_h
            chosen = index == cursor
            row_rect = pygame.Rect(left, y, width, row_h - 5)
            pygame.draw.rect(surface, PANEL_ALT if chosen else BG, row_rect, border_radius=6)
            if chosen:
                pygame.draw.rect(surface, ACCENT, row_rect, 1, border_radius=6)
            label, detail, status = row
            self._text(surface, label, left + 12, y + 4,
                       color=ACCENT if chosen else TEXT, max_width=width - 24)
            if detail:
                self._text(surface, detail, left + 12, y + 23,
                           color=MUTED, max_width=width - 24)
            if status:
                self._text(surface, status, left + width - min(240, width // 2),
                           y + 4, color=GOOD if status in ("Можно изготовить", "Готово")
                           else WARN, max_width=min(220, width // 2))
            self.hitboxes.append((row_rect, "row", index))

    def _draw_inventory(self, surface, modal, left, top, width, height, row_h, me, counts):
        tabs = self._inventory_tabs()
        available_categories = {category for category, _label, _count in tabs}
        if modal.get("inventory_category", "all") not in available_categories:
            modal["inventory_category"] = "all"
            modal["cursor"] = 0
            modal["scroll"] = 0
        gap = 6
        tab_y = top - 2
        tab_h = 32
        labels = [
            (category, label, count, f"{label} {count}")
            for category, label, count in tabs
        ]
        natural_widths = [
            max(82, self.game.small_font.size(text)[0] + 18)
            for _category, _label, _count, text in labels
        ]
        available_for_tabs = max(1, width - gap * max(0, len(labels) - 1))
        if sum(natural_widths) > available_for_tabs:
            tab_widths = [available_for_tabs // max(1, len(labels))] * len(labels)
            for index in range(available_for_tabs % max(1, len(labels))):
                tab_widths[index] += 1
        else:
            extra = available_for_tabs - sum(natural_widths)
            tab_widths = [
                item_width + extra // max(1, len(labels))
                for item_width in natural_widths
            ]
            for index in range(extra % max(1, len(labels))):
                tab_widths[index] += 1

        tab_x = left
        active_category = modal.get("inventory_category", "all")
        for (category, _label, _count, text), tab_width in zip(labels, tab_widths):
            selected = category == active_category
            self._button(
                surface, text,
                pygame.Rect(tab_x, tab_y, tab_width, tab_h),
                "inventory_category", category,
                color=(119, 83, 43) if selected else PANEL_ALT,
            )
            tab_x += tab_width + gap

        stacks = self._inventory_items()
        list_top = top + 38
        detail_y = top + max(1, height - 64)
        list_height = max(row_h, height - 110)
        if not stacks:
            message = (
                "Рюкзак пуст." if not self._items()
                else "В этой категории пока нет предметов."
            )
            self._text(surface, message, left + 4, list_top + 8, color=MUTED)
            return

        rows = []
        for item, amount in stacks:
            info = ITEMS[item]
            equipped = ((info.get("kind") == "weapon" and item == me.get("weapon"))
                        or (info.get("kind") == "tool" and item == me.get("tool")))
            suffix = " · экипировано" if equipped else ""
            category = self._inventory_category_for_item(item)
            category_label = dict(INVENTORY_CATEGORY_LABELS).get(category, "Прочее")
            rows.append((f"{info['name']}  ×{amount}{suffix}",
                         category_label, ""))
        self._draw_rows(
            surface, rows, left, list_top, width, list_height, row_h, modal
        )
        idx = max(0, min(modal.get("cursor", 0), len(stacks) - 1))
        item_id = stacks[idx][0]
        info = ITEMS[item_id]
        self._text(
            surface, info.get("desc", ""), left, detail_y,
            color=MUTED, max_width=width - 20,
        )
        if info.get("kind") == "weapon":
            atk = info.get("atk", (0, 0))
            extra = f"Урон {atk[0]}–{atk[1]} · дальность {info.get('range', 1)}"
            if info.get("ammo"):
                extra += f" · боеприпасы: {counts.get(info['ammo'], 0)}"
            self._text(surface, extra, left, detail_y + 24, color=ACCENT)
        elif item_id == "watering_can":
            self._text(
                surface, f"Воды: {me.get('water', 0)}/5",
                left, detail_y + 24, color=ACCENT,
            )
        self._button(
            surface, "Действие / экипировать",
            pygame.Rect(left, detail_y + 48, 230, 32), "primary",
        )

    def _draw_crafting(self, surface, modal, left, top, width, height, row_h, counts):
        tab = modal.get("tab", "recipes")
        tab_y = top - 2
        self._button(surface, "Рецепты", pygame.Rect(left, tab_y, 120, 30), "tab", "recipes")
        self._button(surface, "Станции", pygame.Rect(left + 132, tab_y, 120, 30), "tab", "stations")
        if tab == "recipes":
            rows = []
            for _rid, recipe in self._recipes():
                status, _allowed = self._recipe_status(recipe)
                ingredients = ", ".join(f"{_name(k)} ×{v}" for k, v in recipe.get("ingredients", {}).items())
                station = CRAFTING_STATIONS.get(recipe.get("station"), {}).get("name", "Не требуется")
                category = RECIPE_CATEGORIES.get(recipe.get("category"), "Разное")
                label = f"{recipe['name']} → {_name(recipe['result'])} ×{recipe.get('amount', 1)}"
                rows.append((label, f"{ingredients} · Станция: {station} · Категория: {category}", status))
        else:
            rows = []
            structures = (self.game.state or {}).get("level", {}).get("structures", [])
            for station_id, station in self._stations():
                installed = sum(1 for item in structures if item.get("type") == station_id)
                cost = ", ".join(f"{_name(k)} ×{v}" for k, v in station.get("cost", {}).items())
                rows.append((station["name"], f"Материалы: {cost} · Радиус: {station.get('range', 1)}",
                             f"Установлено: {installed}"))
        self._draw_rows(surface, rows, left, top + 38, width, height - 100, row_h, modal)
        if modal.get("placing"):
            self._text(surface, "Установка: HJKL · Esc отмена.",
                       left, top + height - 45, color=ACCENT)

    def _draw_skills(self, surface, modal, left, top, width, height, row_h, me):
        rows = []
        for skill_id, skill in SKILLS.items():
            rank = int((me.get("skills") or {}).get(skill_id, 0))
            unlock = skill.get("unlock_level", 1)
            status = (f"Откроется на уровне {unlock}" if int(me.get("level", 1)) < unlock
                      else "Максимальный ранг" if rank >= skill.get("max_rank", 1)
                      else "Доступно" if int(me.get("skill_points", 0)) > 0
                      else "Нет очков навыков")
            rows.append((f"{skill['name']}  [{rank}/{skill.get('max_rank', 1)}]",
                         skill.get("desc", ""), status))
        xp_next = int(me.get("xp_next", 20))
        self._text(surface, f"Уровень {me.get('level', 1)} · Опыт {me.get('xp', 0)}/{xp_next} · Очки навыков {me.get('skill_points', 0)}",
                   left, top, color=ACCENT)
        self._draw_rows(surface, rows, left, top + 38, width, height - 100, row_h, modal)

    def _draw_livestock(self, surface, modal, left, top, width, height, row_h):
        farm = self.farm_data or {}
        animals = farm.get("animals", [])
        self._text(surface,
                   f"Золото: {farm.get('gold', 0)} · Сено: {farm.get('hay', 0)} · "
                   f"Животные: {len(animals)}/{farm.get('max', MAX_LIVESTOCK)}",
                   left, top, color=ACCENT)
        rows = []
        for animal in animals:
            status = animal.get("status") or ("Готово к сбору" if animal.get("ready") else
                                               "Накормлено" if animal.get("fed") else "Голодно")
            rows.append((f"{animal.get('name', animal.get('kind', 'Животное'))}  ({animal.get('x')},{animal.get('y')})",
                         f"Прогресс: {animal.get('product_progress', 0)}", status))
        self._draw_rows(surface, rows, left, top + 38, width, height - 155, row_h, modal)
        prices = farm.get("prices", {})
        buy = "Покупка: " + " · ".join(
            f"{key} — {prices.get(key, {}).get('name', LIVESTOCK[key]['name'])} "
            f"({prices.get(key, {}).get('price', LIVESTOCK[key]['price'])} зол.)"
            for key in ("chicken", "cow", "sheep"))
        self._text(surface, buy, left, top + height - 92, color=MUTED, max_width=width)
        self._text(surface, "1/2/3 купить · F кормить всех · C собрать всё · f кормить выбранное · Enter собрать",
                   left, top + height - 54, color=ACCENT, max_width=width)

    def _draw_interaction(self, surface, modal, left, top, width, height, row_h):
        rows = []
        for entity in modal.get("targets", []):
            relation = entity.get("att", "neutral")
            relation_text = {"hostile": "Враждебное", "friendly": "Дружественное",
                             "neutral": "Нейтральное", "owned": "Твоё"}.get(relation, relation)
            rows.append((entity.get("name", "Существо"),
                         f"{entity.get('kind', 'существо')} · {relation_text} · HP {entity.get('hp', 0)}/{entity.get('maxhp', 1)}",
                         ""))
        self._draw_rows(surface, rows, left, top, width, height - 42, row_h, modal)

    def _draw_dialogue(self, surface, modal, left, top, width, height, row_h):
        event = modal.get("event") or {}
        self._text(surface, event.get("name", "Житель"), left, top,
                   color=ACCENT, font=self.game.font)
        self._text(surface, event.get("text", ""), left, top + 42,
                   color=TEXT, max_width=width - 24)
        choices = event.get("choices", [])
        rows = [(f"{i + 1}. {choice.get('text', '')}", "", "")
                for i, choice in enumerate(choices)]
        self._draw_rows(surface, rows, left, top + 110, width,
                        height - (190 if event.get("dialogue_id") == "elder" else 140),
                        row_h, modal)
        if event.get("dialogue_id") == "elder":
            self._button(surface, "Состояние деревни",
                         pygame.Rect(left, top + height - 48, 220, 32),
                         "open_modal", "village")

    def _draw_trade(self, surface, modal, left, top, width, height, row_h, me):
        self._text(surface, f"Торговец: {modal.get('name', 'Житель')}", left, top,
                   color=ACCENT, font=self.game.font)
        self._text(surface,
                   f"Золото: {me.get('gold', 0)} · Оружие +{me.get('weapon_bonus', 0)} · Доспех +{me.get('armor_bonus', 0)}",
                   left, top + 38, color=MUTED)
        actions = [
            ("Зелье лечения (+12 HP) · 15 золота", "buy_potion"),
            ("Улучшить оружие · +1 к урону", "upgrade_weapon"),
            ("Улучшить доспех · +1 к защите", "upgrade_armor"),
            ("Продать всё мясо", "sell_meat"),
        ]
        y = top + 82
        for label, action in actions:
            self._button(surface, label, pygame.Rect(left, y, min(width - 8, 430), 34),
                         "trade_action", action)
            y += 42
        self._button(surface, "Продать предметы из рюкзака",
                     pygame.Rect(left, y, 250, 34), "open_modal", "sell")
        self._button(surface, "Магазин оружия и инструментов",
                     pygame.Rect(left + 265, y, 280, 34), "open_modal", "shop")
        self._text(surface, "X: продажа · B: магазин · V: обзор деревни у Старейшины",
                   left, y + 48, color=MUTED, max_width=width)

    def _draw_sell(self, surface, modal, left, top, width, height, row_h, counts):
        stacks = [(item, amount) for item, amount in counts.items()
                  if item in ITEMS and item != "gold" and amount > 0]
        rows = []
        for item, amount in stacks:
            unit = SELL_PRICES.get(item, max(1, ITEMS[item].get("price", 2) // 2))
            rows.append((f"{_name(item)} ×{amount}",
                         f"{unit} зол./шт. · всего {unit * amount} зол.", ""))
        self._draw_rows(surface, rows, left, top, width, height - 105, row_h, modal)
        button_y = top + height - 74
        self._button(surface, "Продать одну",
                     pygame.Rect(left, button_y, 150, 32), "primary")
        self._button(surface, "Продать всю стопку",
                     pygame.Rect(left + 164, button_y, 190, 32), "secondary")

    def _draw_shop(self, surface, modal, left, top, width, height, row_h, counts):
        offers = modal.get("offers")
        if offers is None:
            village = (self.active_npc or {}).get("village", 0)
            tier = min(max(0, int(village or 0)), 2)
            offers = [
                {"id": item, "name": info["name"], "price": info["price"]}
                for item, info in ITEMS.items()
                if info.get("shop_tier", 99) <= tier and "price" in info
            ]
            modal["offers"] = offers
        rows = [(f"{item.get('name', item.get('id'))}  · {item.get('price')} зол.",
                 f"Уже есть: {counts.get(item.get('id'), 0)}", "")
                for item in offers]
        self._draw_rows(surface, rows, left, top, width, height - 92, row_h, modal)
        self._button(surface, "Купить выбранный предмет",
                     pygame.Rect(left, top + height - 62, 250, 32), "primary")

    def _draw_entity(self, surface, modal, left, top, width, height):
        entity, info = modal.get("entity", {}), modal.get("info", {})
        relation = info.get("att", entity.get("att", "neutral"))
        relation_name = {
            "hostile": "Враждебное", "friendly": "Дружественное",
            "neutral": "Нейтральное", "owned": "Твоё",
        }.get(relation, relation)
        lines = [
            f"{info.get('name', entity.get('name', 'Существо'))}",
            f"Здоровье: {info.get('hp', entity.get('hp', 0))}/{info.get('maxhp', entity.get('maxhp', 1))}",
            f"Отношение: {relation_name}",
        ]
        if info.get("job") or entity.get("job"):
            lines.append(f"Профессия: {info.get('job') or entity.get('job')}")
        if info.get("task") or entity.get("current_task"):
            lines.append(f"Сейчас: {info.get('task') or entity.get('current_task')}")
        if info.get("cargo") or entity.get("cargo"):
            cargo = info.get("cargo") or entity.get("cargo") or {}
            lines.append("Груз: " + ", ".join(f"{key} ×{value}" for key, value in cargo.items()))
        if entity.get("kind") == "livestock":
            lines.extend(["F: покормить · Enter: собрать продукцию · M: вся ферма"])
        elif entity.get("kind") == "animal":
            lines.append("Это животное не принадлежит твоей ферме.")
        for i, line in enumerate(lines):
            self._text(surface, line, left, top + i * 34,
                       color=ACCENT if i == 0 else TEXT, max_width=width - 20)

    def _draw_village(self, surface, modal, left, top, width, height):
        data = modal.get("data") or self.village_data
        if not data:
            self._text(surface, "Запрашиваю состояние поселения…", left, top, color=MUTED)
            return
        lines = [
            f"{data.get('name', 'Деревня')} · население {data.get('population', 0)}",
            f"Казна: {data.get('treasury', 0)} золота · Специализация: {data.get('specialty', '—')}",
            f"Дома: {data.get('houses', 0)} · Поля: {data.get('fields', 0)}",
            "Загоны: " + (", ".join(data.get("pens", [])) or "нет"),
            "Скот: " + (", ".join(f"{k}: {v}" for k, v in (data.get("animals") or {}).items()) or "нет"),
            "Профессии:",
        ]
        lines.extend(f"  {role}: {count}" for role, count in sorted((data.get("professions") or {}).items()))
        lines.append("Общий склад:")
        lines.extend(f"  {_name(item)}: {amount}" for item, amount in sorted((data.get("stock") or {}).items()))
        lines.append("Груз торговца: " + (", ".join(f"{_name(k)} ×{v}" for k, v in sorted((data.get("cargo") or {}).items())) or "пусто"))
        if data.get("trader"):
            lines.append(data["trader"])
        row_height = 25
        visible_rows = max(1, height // row_height)
        first = max(0, min(modal.get("scroll", 0), max(0, len(lines) - visible_rows)))
        modal["scroll"] = first
        for index, line in enumerate(lines[first:first + visible_rows]):
            self._text(surface, line, left, top + index * row_height,
                       color=TEXT, max_width=width - 16)
        if len(lines) > visible_rows:
            self._text(surface, f"{first + 1}–{min(len(lines), first + visible_rows)} / {len(lines)}",
                       left + width - 130, top + height - 22, color=MUTED)

    def update_entity_index(self):
        modal = self.modal
        if not modal or modal["kind"] != "entity" or not self.farm_data:
            return
        entity = modal.get("entity") or {}
        modal["livestock_index"] = next(
            (i for i, animal in enumerate(self.farm_data.get("animals", []))
             if (animal.get("x"), animal.get("y"), animal.get("name")) ==
                (entity.get("x"), entity.get("y"), entity.get("name"))),
            None,
        )
