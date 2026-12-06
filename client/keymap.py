"""Physical keyboard layout and hotkey mappings for the Pygame client."""

KEYBOARD_LAYOUT = {
    "ё": "`", "й": "q", "ц": "w", "у": "e", "к": "r", "е": "t",
    "н": "y", "г": "u", "ш": "i", "щ": "o", "з": "p", "х": "[",
    "ъ": "]", "ф": "a", "ы": "s", "в": "d", "а": "f", "п": "g",
    "р": "h", "о": "j", "л": "k", "д": "l", "ж": ";", "э": "'",
    "я": "z", "ч": "x", "с": "c", "м": "v", "и": "b", "т": "n",
    "ь": "m", "б": ",", "ю": ".",
}

MOVE_DIRECTIONS = {
    "k": (0, -1),
    "j": (0, 1),
    "h": (-1, 0),
    "l": (1, 0),
}
HOTKEYS = {
    "move": "HJKL",
    "action_directions": "HJKL",
    "interact": "T",
    "wait": ".",
    "respawn": "R",
    "inventory": "I",
    "crafting": "C",
    "skills": "B",
    "livestock": "M",
    "manual_aim": "Shift+F",
    "pending_actions": "G: инструмент / Z: посев-сбор / N: удобрение",
    "chat": "Enter",
    "pause": "Esc/Space",
    "side_panels": "Tab/1/2",
    "journal": "O",
    "quit": "Q",
}


def normalize_char(char):
    """Translate one printable character by physical key position, preserving case."""
    if not isinstance(char, str) or len(char) != 1:
        return char
    mapped = KEYBOARD_LAYOUT.get(char.lower())
    if mapped is None:
        return char
    return mapped.upper() if char.isupper() else mapped


def normalize_pygame_event(event):
    """Return physical keycode/character without requiring Pygame initialization."""
    raw_char = getattr(event, "unicode", "") or ""
    char = normalize_char(raw_char)
    key = getattr(event, "key", None)
    if len(raw_char) == 1 and char != raw_char:
        # SDL printable keycodes use ASCII values, so a translated physical
        # character can be mapped without calling pygame.key.key_code().
        key = ord(char.lower())
    return key, char


def direction_for_char(char):
    """Resolve one of the four Vim movement keys using physical layout."""
    if not isinstance(char, str) or len(char) != 1:
        return None
    return MOVE_DIRECTIONS.get(normalize_char(char).lower())


def pygame_hud_controls():
    """Build concise, authoritative keyboard hints for the Pygame HUD."""
    return (
        f"{HOTKEYS['move']}: ход · {HOTKEYS['interact']}: взаимодействие · "
        f"{HOTKEYS['manual_aim']}: прицел · {HOTKEYS['inventory']}: рюкзак · "
        f"{HOTKEYS['crafting']}: ремесло · {HOTKEYS['skills']}: навыки · "
        f"{HOTKEYS['livestock']}: ферма",
        f"{HOTKEYS['pending_actions']} · цель: {HOTKEYS['action_directions']} · "
        f"{HOTKEYS['wait']}: пропуск · {HOTKEYS['respawn']}: возрождение · "
        f"{HOTKEYS['chat']}: чат · {HOTKEYS['pause']}: меню · "
        f"{HOTKEYS['side_panels']}: панели · {HOTKEYS['journal']}: журнал · "
        f"{HOTKEYS['quit']}: выход",
    )
