"""Original 16x16 pixel-art sprites for the experimental Pygame client.

Character sprites are deliberately procedural: every role/species has its own
silhouette and palette, and the renderer can later swap this API for PNG atlases.
"""
from __future__ import annotations

import pygame

TILE_COLORS = {
    "grass": (76, 132, 72), "tree": (49, 105, 59),
    "rock": (111, 119, 117), "cave": (47, 48, 57),
    "water": (49, 111, 145), "house": (174, 119, 75),
    "door": (139, 67, 49), "road": (177, 143, 96),
    "floor": (105, 98, 84), "stairs_down": (72, 76, 77),
    "stairs_up": (164, 157, 139), "dirt": (125, 83, 55),
    "farmland": (100, 69, 49), "fence": (184, 132, 76),
    "fence_gate": (184, 132, 76), "cave_floor": (104, 100, 87),
    "dungeon_floor": (76, 77, 75), "mountain_rock": (59, 69, 65),
    "dungeon_wall": (43, 50, 56), "house_wall": (150, 104, 66),
    "forest_floor": (57, 91, 57), "path": (164, 126, 83),
}

NPC_SPRITES = {
    "elder": "npc_elder",
    "guard": "npc_guard",
    "crop_farmer": "npc_farmer",
    "herder": "npc_herder",
    "trader": "npc_trader",
    "resident": "npc_resident",
}


def entity_sprite_key(entity: dict) -> str:
    """Choose a sprite from the server-authoritative entity description."""
    if entity.get("caravan_active"):
        return "entity_caravan"
    if entity.get("elder") or entity.get("job") == "elder":
        return NPC_SPRITES["elder"]
    profession = entity.get("job")
    if profession in NPC_SPRITES:
        return NPC_SPRITES[profession]
    char = str(entity.get("ch", "?"))
    if char == "v":
        return NPC_SPRITES["resident"]
    if char == "f":
        return NPC_SPRITES["crop_farmer"]
    return f"entity_{char}"


def _draw_person(image: pygame.Surface, role: str) -> None:
    """Draw compact humanoid sprites with role-specific clothes and equipment."""
    palettes = {
        "player": ((48, 83, 145), (30, 47, 76), (105, 177, 218), (63, 43, 34)),
        "npc_resident": ((62, 128, 111), (43, 82, 74), (210, 169, 107), (75, 47, 34)),
        "npc_farmer": ((106, 143, 65), (66, 98, 48), (224, 183, 105), (87, 54, 34)),
        "npc_herder": ((151, 105, 61), (94, 65, 43), (196, 145, 96), (70, 45, 32)),
        "npc_trader": ((121, 76, 151), (72, 48, 100), (225, 180, 116), (58, 39, 35)),
        "npc_guard": ((83, 109, 139), (48, 64, 88), (171, 184, 194), (45, 41, 39)),
        "npc_elder": ((91, 72, 127), (55, 46, 85), (219, 198, 158), (224, 224, 211)),
        "bandit": ((74, 67, 65), (36, 37, 43), (186, 132, 92), (28, 28, 33)),
        "goblin": ((67, 133, 76), (83, 62, 48), (87, 46, 39), (45, 49, 33)),
        "goblin_king": ((70, 112, 76), (104, 45, 48), (205, 164, 63), (44, 36, 33)),
    }
    tunic, shade, skin, hair = palettes[role]
    p = lambda color, x, y, w=1, h=1: pygame.draw.rect(
        image, color, (x, y, w, h)
    )
    pygame.draw.ellipse(image, (27, 49, 32, 105), (2, 12, 12, 4))

    # Legs, boots, arms and tunic create a readable standing silhouette.
    p((73, 65, 58), 5, 12, 2, 3)
    p((73, 65, 58), 9, 12, 2, 3)
    p((39, 35, 35), 4, 14, 3, 2)
    p((39, 35, 35), 9, 14, 3, 2)
    p(shade, 3, 8, 2, 4)
    p(shade, 11, 8, 2, 4)
    p(tunic, 4, 7, 8, 6)
    p(shade, 4, 11, 8, 2)
    p((226, 190, 126), 7, 9, 2, 1)  # belt buckle
    p(skin, 5, 3, 6, 5)
    p(hair, 5, 1, 6, 3)
    p((37, 33, 31), 6, 5, 1, 1)
    p((37, 33, 31), 9, 5, 1, 1)
    p((111, 66, 48), 7, 7, 2, 1)

    if role == "player":
        p((60, 111, 174), 5, 7, 6, 2)
    elif role == "npc_resident":
        p((183, 121, 82), 6, 1, 4, 1)
        p((236, 198, 138), 5, 8, 1, 2)
    elif role == "npc_farmer":
        p((189, 147, 72), 3, 1, 10, 2)
        p((220, 184, 104), 5, 0, 6, 2)
        p((104, 74, 44), 8, 9, 1, 3)  # wooden pitchfork handle
        p((185, 157, 96), 7, 8, 3, 1)
        p((185, 157, 96), 7, 7, 1, 2)
    elif role == "npc_herder":
        p((123, 78, 47), 2, 2, 12, 2)
        p((171, 116, 69), 4, 1, 8, 2)
        p((222, 199, 151), 5, 8, 6, 2)  # wool/leather apron
        p((108, 75, 45), 12, 8, 2, 5)  # crook
        p((108, 75, 45), 11, 8, 3, 1)
    elif role == "npc_trader":
        p((226, 180, 76), 4, 7, 2, 5)
        p((226, 180, 76), 10, 7, 2, 5)
        p((96, 65, 131), 3, 2, 10, 2)  # hood/cap
        p((240, 205, 101), 11, 10, 3, 3)  # coin pouch
        p((248, 216, 130), 12, 11, 1, 1)
    elif role == "npc_guard":
        p((158, 177, 194), 4, 1, 8, 3)
        p((83, 105, 128), 5, 0, 6, 2)
        p((202, 214, 220), 6, 8, 4, 2)
        p((155, 57, 56), 4, 8, 2, 4)  # shield
        p((190, 198, 203), 3, 8, 1, 4)
        p((181, 190, 197), 13, 2, 1, 12)  # spear
        p((181, 190, 197), 12, 2, 3, 2)
    elif role == "npc_elder":
        # Tall hood, long pale beard, robe and walking staff.
        p((74, 57, 112), 3, 1, 10, 4)
        p((220, 218, 196), 6, 6, 4, 5)
        p((231, 225, 205), 5, 8, 6, 4)
        p((133, 103, 72), 13, 4, 1, 11)
        p((184, 150, 94), 12, 3, 3, 2)
        p((226, 191, 112), 7, 11, 2, 1)
    elif role == "bandit":
        p((34, 34, 41), 4, 1, 8, 4)
        p((35, 35, 42), 5, 5, 6, 2)  # face mask
        p((202, 176, 141), 6, 4, 1, 1)
        p((202, 176, 141), 9, 4, 1, 1)
        p((187, 187, 178), 13, 8, 1, 6)  # dagger
        p((112, 78, 49), 12, 12, 3, 2)
    elif role == "goblin":
        # Long pointed ears and a broad green head differentiate goblins.
        pygame.draw.polygon(image, (67, 133, 76), [(5, 4), (1, 2), (3, 7)])
        pygame.draw.polygon(image, (67, 133, 76), [(11, 4), (15, 2), (13, 7)])
        p((76, 147, 82), 5, 1, 6, 6)
        p((244, 204, 86), 6, 4)
        p((244, 204, 86), 9, 4)
        p((96, 56, 43), 6, 7, 4, 1)
        p((123, 79, 52), 3, 8, 2, 3)
        p((123, 79, 52), 11, 8, 2, 3)
    elif role == "goblin_king":
        pygame.draw.polygon(image, (69, 133, 77), [(5, 4), (1, 2), (3, 7)])
        pygame.draw.polygon(image, (69, 133, 77), [(11, 4), (15, 2), (13, 7)])
        p((76, 147, 82), 5, 1, 6, 6)
        p((239, 193, 63), 4, 0, 2, 3)
        p((239, 193, 63), 7, 0, 2, 3)
        p((239, 193, 63), 10, 0, 2, 3)
        p((239, 193, 63), 6, 4)
        p((239, 193, 63), 9, 4)
        p((135, 43, 48), 3, 7, 10, 7)
        p((212, 174, 79), 4, 9, 8, 2)
        p((205, 205, 195), 13, 8, 2, 6)


def _draw_animal(image: pygame.Surface, species: str) -> None:
    """Draw species-specific silhouettes rather than recolouring one person."""
    p = lambda color, x, y, w=1, h=1: pygame.draw.rect(
        image, color, (x, y, w, h)
    )
    dark = (48, 43, 39)
    pygame.draw.ellipse(image, (27, 49, 32, 95), (2, 12, 13, 4))

    if species == "rat":
        pygame.draw.ellipse(image, (111, 111, 119), (3, 7, 9, 6))
        pygame.draw.ellipse(image, (151, 148, 151), (7, 6, 6, 5))
        p((183, 142, 145), 12, 8, 2, 2)
        pygame.draw.line(image, (177, 119, 119), (4, 11), (1, 14), 1)
        p(dark, 10, 7)
    elif species == "wolf":
        pygame.draw.polygon(image, (115, 126, 134), [(2, 8), (5, 5), (11, 6), (14, 9), (11, 13), (4, 12)])
        pygame.draw.polygon(image, (147, 155, 158), [(9, 6), (12, 3), (15, 5), (14, 10)])
        p((178, 177, 160), 12, 8, 3, 2)
        p(dark, 13, 6)
        pygame.draw.line(image, (76, 84, 94), (3, 8), (1, 5), 2)
        for x in (5, 11):
            p((72, 78, 84), x, 11, 2, 4)
    elif species == "cow":
        pygame.draw.ellipse(image, (225, 221, 203), (2, 5, 12, 8))
        p((53, 52, 54), 4, 6, 3, 3)
        p((53, 52, 54), 9, 9, 3, 3)
        pygame.draw.ellipse(image, (225, 221, 203), (10, 3, 5, 5))
        pygame.draw.polygon(image, (199, 189, 156), [(11, 3), (10, 1), (12, 3)])
        pygame.draw.polygon(image, (199, 189, 156), [(14, 3), (15, 1), (15, 4)])
        p((205, 132, 137), 13, 6, 2, 2)
        for x in (4, 10):
            p((73, 61, 51), x, 12, 1, 3)
    elif species == "sheep":
        for x, y in ((3, 6), (5, 4), (8, 4), (10, 6), (5, 8), (8, 8)):
            pygame.draw.ellipse(image, (231, 228, 211), (x, y, 5, 5))
        pygame.draw.ellipse(image, (194, 166, 139), (11, 6, 4, 5))
        p(dark, 12, 7)
        p((218, 183, 153), 14, 9, 2, 1)
        for x in (5, 10):
            p((98, 75, 60), x, 12, 1, 3)
    elif species == "chicken":
        pygame.draw.ellipse(image, (236, 231, 211), (3, 6, 10, 7))
        pygame.draw.ellipse(image, (236, 231, 211), (8, 3, 6, 6))
        p((181, 57, 53), 9, 1, 2, 2)
        p((181, 57, 53), 12, 2)
        pygame.draw.polygon(image, (235, 167, 55), [(13, 5), (16, 6), (13, 7)])
        p(dark, 12, 4)
        p((223, 169, 57), 6, 12, 1, 3)
        p((223, 169, 57), 10, 12, 1, 3)
        pygame.draw.polygon(image, (209, 207, 190), [(3, 7), (0, 4), (1, 9)])
    elif species == "rabbit":
        pygame.draw.ellipse(image, (213, 204, 183), (3, 8, 10, 6))
        pygame.draw.ellipse(image, (231, 222, 202), (8, 5, 6, 6))
        p((198, 187, 171), 8, 0, 2, 7)
        p((198, 187, 171), 11, 1, 2, 6)
        p((46, 40, 39), 12, 7)
        p((218, 126, 134), 13, 9)
        pygame.draw.circle(image, (239, 234, 223), (3, 12), 2)
    elif species == "deer":
        pygame.draw.ellipse(image, (166, 112, 70), (2, 7, 10, 6))
        pygame.draw.ellipse(image, (177, 126, 79), (9, 4, 5, 6))
        pygame.draw.polygon(image, (177, 126, 79), [(11, 4), (10, 1), (12, 3)])
        pygame.draw.polygon(image, (177, 126, 79), [(13, 4), (15, 1), (15, 5)])
        p((50, 41, 35), 13, 6)
        pygame.draw.line(image, (107, 79, 52), (11, 2), (9, 0), 1)
        pygame.draw.line(image, (107, 79, 52), (11, 2), (12, 0), 1)
        for x in (4, 9):
            p((104, 72, 48), x, 12, 1, 3)
    elif species == "fox":
        pygame.draw.polygon(image, (198, 98, 43), [(2, 8), (6, 5), (11, 6), (14, 9), (10, 13), (4, 12)])
        pygame.draw.polygon(image, (222, 125, 55), [(10, 6), (12, 2), (15, 5), (15, 10)])
        pygame.draw.polygon(image, (245, 235, 214), [(12, 8), (16, 8), (14, 11), (11, 10)])
        pygame.draw.polygon(image, (230, 229, 215), [(2, 8), (0, 5), (1, 12), (5, 12)])
        p(dark, 13, 6)
        for x in (5, 10):
            p((99, 62, 43), x, 11, 1, 4)
    elif species == "boar":
        pygame.draw.ellipse(image, (114, 75, 49), (2, 6, 12, 8))
        pygame.draw.ellipse(image, (138, 91, 57), (10, 5, 5, 6))
        p((223, 205, 164), 13, 9, 3, 2)
        pygame.draw.polygon(image, (225, 212, 183), [(11, 9), (12, 12), (13, 9)])
        pygame.draw.polygon(image, (225, 212, 183), [(14, 9), (15, 12), (15, 9)])
        p(dark, 13, 7)
        for x in (4, 10):
            p((66, 49, 39), x, 12, 1, 3)
    elif species == "bear":
        pygame.draw.ellipse(image, (112, 75, 51), (2, 4, 12, 11))
        pygame.draw.ellipse(image, (133, 91, 61), (8, 2, 7, 8))
        pygame.draw.circle(image, (133, 91, 61), (9, 3), 2)
        pygame.draw.circle(image, (133, 91, 61), (14, 3), 2)
        pygame.draw.ellipse(image, (198, 154, 113), (11, 7, 4, 3))
        p(dark, 12, 5)
        for x in (4, 11):
            p((75, 51, 38), x, 12, 2, 3)
    elif species == "snake":
        pygame.draw.line(image, (74, 143, 78), (2, 13), (5, 10), 3)
        pygame.draw.line(image, (74, 143, 78), (5, 10), (9, 12), 3)
        pygame.draw.line(image, (74, 143, 78), (9, 12), (11, 8), 3)
        pygame.draw.ellipse(image, (91, 162, 87), (9, 4, 6, 5))
        p((223, 200, 91), 12, 5)
        p(dark, 14, 5)
        p((211, 70, 75), 15, 7)
    else:
        # Unknown species stays a clear, neutral fallback instead of a person.
        pygame.draw.ellipse(image, (126, 126, 126), (3, 5, 10, 9))


def _draw_chest(image: pygame.Surface) -> None:
    p = lambda color, x, y, w=1, h=1: pygame.draw.rect(
        image, color, (x, y, w, h)
    )
    p((88, 53, 35), 2, 7, 12, 7)
    p((153, 93, 49), 2, 6, 12, 4)
    p((187, 125, 67), 3, 5, 10, 3)
    p((217, 177, 97), 7, 7, 2, 7)
    p((231, 207, 139), 7, 9, 2, 2)
    p((55, 45, 39), 2, 13, 12, 2)


def _draw_caravan(image: pygame.Surface) -> None:
    """A pack horse silhouette marks the travelling merchant caravan."""
    pygame.draw.ellipse(image, (130, 82, 49), (2, 7, 11, 6))
    pygame.draw.polygon(image, (143, 92, 56), [(9, 8), (11, 3), (14, 3), (15, 8)])
    pygame.draw.polygon(image, (83, 53, 39), [(12, 3), (12, 1), (14, 3)])
    pygame.draw.polygon(image, (98, 60, 44), [(3, 8), (0, 5), (1, 11)])
    for x in (4, 10):
        pygame.draw.rect(image, (76, 52, 39), (x, 12, 2, 3))
    pygame.draw.rect(image, (105, 67, 129), (4, 4, 7, 5))
    pygame.draw.rect(image, (224, 179, 81), (5, 5, 5, 2))
    pygame.draw.rect(image, (224, 179, 81), (8, 7, 2, 2))


def _draw_grass(image: pygame.Surface, variant: int = 0) -> None:
    """Paint a softly varied meadow tile with small hand-placed pixel details."""
    palettes = (
        ((76, 132, 72), (104, 157, 80), (55, 105, 61)),
        ((81, 139, 75), (113, 164, 84), (60, 111, 63)),
        ((73, 128, 70), (101, 153, 78), (52, 100, 58)),
        ((84, 141, 78), (119, 168, 87), (63, 114, 65)),
    )
    base, light, shade = palettes[int(variant) % len(palettes)]
    image.fill(base)
    flecks = (
        ((1, 2), (5, 5), (12, 2), (9, 12), (3, 14), (14, 10)),
        ((3, 1), (10, 4), (14, 7), (6, 10), (1, 12), (11, 14)),
        ((2, 4), (7, 1), (13, 5), (4, 9), (12, 12), (7, 14)),
        ((1, 7), (5, 2), (10, 3), (14, 11), (7, 9), (2, 14)),
    )[int(variant) % 4]
    for index, (x, y) in enumerate(flecks):
        image.set_at((x, y), light if index % 2 == 0 else shade)
        if index % 3 == 0 and y < 14:
            image.set_at((x, y + 1), shade)
    # A couple of short grass blades break up the tiled, checkerboard feel.
    for x, y in ((2 + variant % 3, 8), (10, 6 + variant % 2)):
        image.set_at((x, y), light)
        image.set_at((x + 1, y - 1), light)
    if int(variant) == 2:
        # Rare tiny meadow flowers; their density stays intentionally low.
        for x, y, petal in ((4, 4, (231, 207, 143)), (13, 13, (230, 218, 175))):
            image.set_at((x, y), petal)
            image.set_at((x + 1, y), (239, 226, 177))
            image.set_at((x, y + 1), (239, 226, 177))
            image.set_at((x, y + 1), (222, 178, 91))


# Cardinal neighbour bits used to join walls and cliffs into continuous forms.
EDGE_N, EDGE_E, EDGE_S, EDGE_W = 1, 2, 4, 8


def _draw_stone_floor(image: pygame.Surface, variant: int = 0,
                      dungeon: bool = False) -> None:
    """A continuous stone surface with subtle, irregular seams and no grass underlay."""
    if dungeon:
        palettes = (
            ((68, 69, 68), (82, 82, 77), (54, 58, 59), (104, 99, 85)),
            ((64, 67, 68), (77, 80, 78), (50, 55, 59), (96, 94, 84)),
            ((72, 71, 66), (88, 85, 77), (57, 60, 59), (111, 101, 83)),
            ((66, 69, 65), (81, 82, 75), (52, 57, 56), (99, 99, 87)),
        )
    else:
        palettes = (
            ((104, 100, 87), (125, 119, 101), (81, 82, 76), (148, 137, 111)),
            ((99, 98, 87), (119, 116, 99), (76, 79, 73), (143, 133, 108)),
            ((110, 104, 89), (132, 123, 101), (85, 84, 76), (153, 139, 111)),
            ((101, 99, 91), (121, 117, 103), (79, 81, 76), (144, 135, 115)),
        )
    base, light, shade, sparkle = palettes[int(variant) % 4]
    image.fill(base)
    patterns = (
        (((1, 5), (7, 2), (14, 6)), ((4, 11), (10, 9), (13, 14))),
        (((3, 2), (11, 4), (6, 7)), ((1, 12), (9, 13), (14, 10))),
        (((2, 8), (8, 3), (13, 5)), ((5, 13), (11, 11), (14, 14))),
        (((1, 3), (6, 6), (12, 2)), ((3, 13), (9, 10), (14, 12))),
    )
    seams, flecks = patterns[int(variant) % 4]
    for index, (x, y) in enumerate(seams):
        image.set_at((x, y), shade)
        if x + 1 < 16:
            image.set_at((x + 1, y), light)
        if y + 1 < 16 and index != 1:
            image.set_at((x, y + 1), base)
    for index, (x, y) in enumerate(flecks):
        image.set_at((x, y), sparkle if index == 0 else light)
        if index == 2:
            image.set_at((x, y - 1), shade)
    if variant in (1, 3):
        pygame.draw.line(image, shade, (4, 4), (5, 5), 1)
        pygame.draw.line(image, light, (5, 5), (6, 5), 1)
    else:
        pygame.draw.line(image, shade, (10, 6), (11, 7), 1)
        pygame.draw.line(image, light, (11, 7), (12, 7), 1)


def _draw_rock_wall(image: pygame.Surface, edge_mask: int,
                    variant: int = 0, dungeon: bool = False) -> None:
    """Draw connected solid cliff/wall cells with bevels only on exposed edges."""
    if dungeon:
        palettes = (
            ((37, 44, 50), (52, 61, 66), (28, 34, 41), (82, 91, 91)),
            ((40, 47, 53), (56, 64, 68), (30, 36, 43), (87, 94, 92)),
            ((34, 42, 48), (49, 58, 64), (26, 32, 39), (77, 87, 89)),
            ((39, 46, 51), (54, 62, 66), (29, 35, 41), (84, 90, 88)),
        )
    else:
        palettes = (
            ((51, 62, 57), (70, 82, 74), (35, 44, 42), (102, 113, 93)),
            ((55, 65, 59), (75, 86, 76), (38, 47, 43), (109, 116, 96)),
            ((47, 58, 55), (67, 78, 71), (32, 41, 39), (98, 108, 91)),
            ((54, 63, 58), (73, 83, 75), (37, 45, 42), (106, 113, 94)),
        )
    base, facet, shadow, highlight = palettes[int(variant) % 4]
    image.fill(base)
    shapes = (
        [(1, 2), (7, 1), (12, 3), (14, 8), (10, 12), (3, 11), (1, 7)],
        [(2, 1), (10, 2), (14, 6), (12, 11), (6, 14), (2, 10)],
        [(1, 4), (5, 1), (12, 2), (15, 7), (11, 13), (4, 12)],
        [(3, 1), (11, 1), (14, 5), (13, 11), (7, 14), (2, 9)],
    )
    pygame.draw.polygon(image, facet, shapes[int(variant) % 4])
    pygame.draw.polygon(image, shadow,
                        [(3, 8), (7, 6), (13, 8), (12, 12), (6, 14), (2, 11)])
    for x, y in ((4, 4), (9, 3), (12, 6), (6, 10), (10, 12)):
        image.set_at((x, y), highlight if (x + variant) % 2 else base)
    if not edge_mask & EDGE_N:
        pygame.draw.line(image, shadow, (0, 0), (15, 0), 2)
        pygame.draw.line(image, highlight, (1, 2), (14, 2), 1)
    if not edge_mask & EDGE_E:
        pygame.draw.line(image, shadow, (15, 0), (15, 15), 2)
        pygame.draw.line(image, highlight, (13, 1), (13, 14), 1)
    if not edge_mask & EDGE_S:
        pygame.draw.line(image, shadow, (0, 15), (15, 15), 2)
        pygame.draw.line(image, highlight, (1, 13), (14, 13), 1)
    if not edge_mask & EDGE_W:
        pygame.draw.line(image, shadow, (0, 0), (0, 15), 2)
        pygame.draw.line(image, highlight, (2, 1), (2, 14), 1)


def _draw_house_wall(image: pygame.Surface, edge_mask: int,
                     variant: int = 0) -> None:
    """A continuous timber-and-plaster wall segment, never a miniature house."""
    wood_dark = (91, 57, 39)
    wood = (139, 88, 52)
    wood_light = (184, 126, 73)
    plaster = (188, 151, 105)
    plaster_light = (211, 177, 128)
    image.fill(wood_dark)
    horizontal = bool(edge_mask & EDGE_E and edge_mask & EDGE_W)
    vertical = bool(edge_mask & EDGE_N and edge_mask & EDGE_S)
    if horizontal:
        pygame.draw.rect(image, wood, (0, 1, 16, 14))
        pygame.draw.rect(image, plaster, (0, 4, 16, 8))
        pygame.draw.line(image, wood_dark, (0, 3), (15, 3), 1)
        pygame.draw.line(image, wood_light, (0, 4), (15, 4), 1)
        pygame.draw.line(image, wood_dark, (0, 11), (15, 11), 1)
        pygame.draw.line(image, wood_light, (0, 12), (15, 12), 1)
        image.set_at((4 + variant * 2, 7), plaster_light)
        image.set_at((10, 9 - variant % 2), (173, 135, 94))
    elif vertical:
        pygame.draw.rect(image, wood, (1, 0, 14, 16))
        pygame.draw.rect(image, plaster, (4, 0, 8, 16))
        pygame.draw.line(image, wood_dark, (3, 0), (3, 15), 1)
        pygame.draw.line(image, wood_light, (4, 0), (4, 15), 1)
        pygame.draw.line(image, wood_dark, (11, 0), (11, 15), 1)
        pygame.draw.line(image, wood_light, (12, 0), (12, 15), 1)
        image.set_at((7, 4 + variant * 2), plaster_light)
    else:
        pygame.draw.rect(image, wood, (1, 1, 14, 14))
        pygame.draw.rect(image, plaster, (4, 4, 8, 8))
        pygame.draw.rect(image, wood_light, (2, 2, 12, 1))
        pygame.draw.rect(image, wood_dark, (2, 13, 12, 1))
        image.set_at((7, 7 + variant % 2), plaster_light)
    if not edge_mask & EDGE_N:
        pygame.draw.line(image, (54, 39, 31), (0, 0), (15, 0), 2)
        pygame.draw.line(image, wood_light, (1, 2), (14, 2), 1)
    if not edge_mask & EDGE_E:
        pygame.draw.line(image, (54, 39, 31), (15, 0), (15, 15), 2)
        pygame.draw.line(image, wood_light, (13, 1), (13, 14), 1)
    if not edge_mask & EDGE_S:
        pygame.draw.line(image, (54, 39, 31), (0, 15), (15, 15), 2)
        pygame.draw.line(image, wood_light, (1, 13), (14, 13), 1)
    if not edge_mask & EDGE_W:
        pygame.draw.line(image, (54, 39, 31), (0, 0), (0, 15), 2)
        pygame.draw.line(image, wood_light, (2, 1), (2, 14), 1)


def _draw_house_door(image: pygame.Surface, side: str) -> None:
    """Doorway integrated into the wall plane, with its threshold on the outside."""
    wall_mask = EDGE_E | EDGE_W if side in ("n", "s") else EDGE_N | EDGE_S
    _draw_house_wall(image, wall_mask, 0)
    dark = (46, 35, 29)
    wood = (113, 67, 42)
    wood_light = (181, 121, 65)
    if side == "s":
        pygame.draw.rect(image, dark, (4, 8, 8, 8))
        pygame.draw.rect(image, wood_light, (3, 7, 10, 2))
        pygame.draw.rect(image, wood, (5, 9, 6, 5))
        pygame.draw.line(image, wood_light, (6, 10), (6, 13), 1)
        pygame.draw.line(image, (214, 171, 100), (4, 14), (11, 14), 1)
    elif side == "n":
        pygame.draw.rect(image, dark, (4, 0, 8, 8))
        pygame.draw.rect(image, wood_light, (3, 6, 10, 2))
        pygame.draw.rect(image, wood, (5, 2, 6, 5))
        pygame.draw.line(image, wood_light, (6, 2), (6, 5), 1)
        pygame.draw.line(image, (214, 171, 100), (4, 1), (11, 1), 1)
    elif side == "e":
        pygame.draw.rect(image, dark, (8, 4, 8, 8))
        pygame.draw.rect(image, wood_light, (7, 3, 2, 10))
        pygame.draw.rect(image, wood, (9, 5, 5, 6))
        pygame.draw.line(image, wood_light, (10, 6), (13, 6), 1)
        pygame.draw.line(image, (214, 171, 100), (14, 4), (14, 11), 1)
    else:
        pygame.draw.rect(image, dark, (0, 4, 8, 8))
        pygame.draw.rect(image, wood_light, (7, 3, 2, 10))
        pygame.draw.rect(image, wood, (2, 5, 5, 6))
        pygame.draw.line(image, wood_light, (2, 6), (5, 6), 1)
        pygame.draw.line(image, (214, 171, 100), (1, 4), (1, 11), 1)


def _draw_forest_ground(image: pygame.Surface, variant: int = 0) -> None:
    """Leaf-litter and moss floor for dense woodland, kept distinct from meadow grass."""
    palettes = (
        ((57, 91, 57), (77, 111, 65), (42, 73, 49), (105, 118, 70)),
        ((60, 94, 59), (82, 115, 69), (44, 77, 49), (111, 121, 75)),
        ((53, 86, 55), (73, 105, 62), (39, 68, 46), (99, 113, 69)),
        ((63, 96, 60), (86, 119, 70), (47, 78, 50), (119, 126, 78)),
    )
    base, leaf, shadow, moss = palettes[int(variant) % 4]
    image.fill(base)
    leaves = (
        ((2, 3), (7, 6), (12, 2), (4, 12), (13, 13), (9, 10)),
        ((3, 2), (11, 5), (6, 9), (1, 13), (13, 11), (8, 14)),
        ((1, 6), (5, 2), (10, 4), (14, 8), (4, 13), (11, 14)),
        ((2, 2), (8, 4), (13, 5), (5, 8), (1, 12), (11, 13)),
    )[int(variant) % 4]
    for index, (x, y) in enumerate(leaves):
        image.set_at((x, y), leaf if index % 2 == 0 else shadow)
        if index in (1, 4):
            image.set_at((x + 1, y), moss)
    # Low contrast patches of moss break up large areas without looking noisy.
    pygame.draw.line(image, moss, (2, 10), (4, 9), 1)
    if variant % 2:
        pygame.draw.line(image, shadow, (10, 2), (12, 3), 1)
    if variant == 3:
        # One tiny mushroom cluster, intentionally rare.
        image.set_at((6, 5), (219, 190, 143))
        image.set_at((7, 5), (231, 207, 164))
        image.set_at((6, 6), (225, 216, 181))
        image.set_at((6, 7), (166, 136, 91))


def _draw_tree(image: pygame.Surface, variant: int = 0) -> None:
    """Four readable top-down woodland silhouettes with a shared art direction."""
    _draw_forest_ground(image, variant)
    pygame.draw.ellipse(image, (24, 47, 35, 135), (0, 9, 16, 6))
    if variant % 4 == 1:
        # Pine: stepped triangular tiers, darkest at the outer silhouette.
        pygame.draw.rect(image, (91, 62, 40), (7, 9, 3, 6))
        pygame.draw.polygon(image, (27, 65, 48), [
            (8, 0), (4, 5), (6, 5), (2, 9), (5, 9), (1, 13),
            (15, 13), (11, 9), (14, 9), (10, 5), (12, 5),
        ])
        pygame.draw.polygon(image, (46, 103, 67), [
            (8, 2), (5, 6), (7, 6), (3, 10), (8, 11), (13, 10), (9, 6), (11, 6),
        ])
        pygame.draw.line(image, (111, 151, 82), (8, 3), (8, 7), 1)
        pygame.draw.line(image, (111, 151, 82), (5, 10), (7, 10), 1)
    elif variant % 4 == 3:
        # Birch: pale segmented trunk beneath a loose crown.
        pygame.draw.rect(image, (198, 184, 143), (7, 7, 3, 8))
        pygame.draw.line(image, (75, 65, 49), (7, 9), (9, 9), 1)
        pygame.draw.line(image, (75, 65, 49), (7, 12), (9, 12), 1)
        pygame.draw.polygon(image, (37, 82, 55), [
            (3, 7), (2, 4), (5, 1), (9, 1), (13, 4), (14, 8),
            (11, 11), (5, 11),
        ])
        pygame.draw.polygon(image, (80, 135, 72), [
            (4, 5), (7, 2), (11, 3), (12, 6), (9, 9), (5, 8),
        ])
        for x, y in ((5, 5), (10, 4), (8, 7), (12, 8)):
            image.set_at((x, y), (143, 171, 91))
    else:
        # Broadleaf oak / maple crown with several overlapping lobes.
        pygame.draw.rect(image, (101, 64, 39), (7, 8, 3, 7))
        pygame.draw.polygon(image, (28, 70, 46), [
            (2, 7), (1, 4), (4, 2), (6, 1), (9, 1), (13, 3),
            (15, 7), (13, 11), (9, 13), (4, 12),
        ])
        pygame.draw.polygon(image, (48, 112, 61), [
            (3, 6), (4, 3), (7, 2), (10, 3), (13, 5), (12, 9),
            (9, 11), (5, 10),
        ])
        pygame.draw.ellipse(image, (86, 145, 70), (4, 2, 7, 5))
        if variant % 4 == 2:
            # Autumn-tinted tree, still within the woodland palette.
            pygame.draw.polygon(image, (135, 128, 59), [
                (8, 3), (12, 4), (14, 7), (12, 10), (9, 8),
            ])
            image.set_at((10, 5), (194, 154, 73))
        else:
            for x, y in ((4, 6), (8, 3), (11, 7), (7, 9)):
                image.set_at((x, y), (130, 164, 81))
    image.set_at((8, 13), (133, 86, 49))


def _draw_path(image: pygame.Surface, edge_mask: int, variant: int = 0) -> None:
    """Build a continuous footpath from connected arms, with grassy verges."""
    _draw_grass(image, variant)
    dark = (100, 72, 49)
    soil = ((164, 126, 83), (157, 121, 81), (170, 132, 88), (153, 118, 80))[variant % 4]
    light = (198, 160, 111)

    # Dark edging first, then a compact warm dirt track over it.
    pygame.draw.ellipse(image, dark, (2, 2, 12, 12))
    pygame.draw.ellipse(image, soil, (3, 3, 10, 10))
    arms = (
        (EDGE_N, (3, 0, 10, 9), (5, 0, 6, 9)),
        (EDGE_E, (7, 3, 9, 10), (7, 5, 9, 6)),
        (EDGE_S, (3, 7, 10, 9), (5, 7, 6, 9)),
        (EDGE_W, (0, 3, 9, 10), (0, 5, 9, 6)),
    )
    for bit, outer, inner in arms:
        if edge_mask & bit:
            pygame.draw.rect(image, dark, outer)
            pygame.draw.rect(image, soil, inner)

    # Subtle gravel, pressed earth and a few warm flecks.
    specks = (
        ((4, 5), (10, 8), (7, 11)),
        ((5, 4), (11, 7), (8, 12)),
        ((3, 8), (9, 5), (12, 10)),
        ((5, 10), (8, 4), (12, 7)),
    )[variant % 4]
    for x, y in specks:
        image.set_at((x, y), light)
    image.set_at((6 + variant % 3, 7), (125, 91, 60))


def _draw_fence(image: pygame.Surface, edge_mask: int, variant: int = 0,
                gate: bool = False) -> None:
    """Connected wooden rails; posts appear at ends and junctions, not every cell."""
    _draw_grass(image, variant)
    dark = (83, 54, 37)
    wood = (154, 104, 61)
    highlight = (211, 158, 94)
    horizontal = bool(edge_mask & EDGE_E or edge_mask & EDGE_W)
    vertical = bool(edge_mask & EDGE_N or edge_mask & EDGE_S)
    if horizontal:
        pygame.draw.rect(image, dark, (0, 5, 16, 3))
        pygame.draw.rect(image, wood, (0, 5, 16, 2))
        pygame.draw.rect(image, dark, (0, 10, 16, 3))
        pygame.draw.rect(image, wood, (0, 10, 16, 2))
        pygame.draw.line(image, highlight, (0, 5), (15, 5), 1)
    if vertical:
        pygame.draw.rect(image, dark, (5, 0, 3, 16))
        pygame.draw.rect(image, wood, (5, 0, 2, 16))
        pygame.draw.rect(image, dark, (10, 0, 3, 16))
        pygame.draw.rect(image, wood, (10, 0, 2, 16))
        pygame.draw.line(image, highlight, (5, 0), (5, 15), 1)
    # A post is visible where a run starts or ends. At a junction a single
    # central post ties all rails together.
    if not horizontal and not vertical:
        pygame.draw.rect(image, dark, (5, 3, 6, 11))
        pygame.draw.rect(image, wood, (6, 4, 4, 9))
    elif horizontal and not (edge_mask & EDGE_E and edge_mask & EDGE_W):
        pygame.draw.rect(image, dark, (6, 3, 4, 11))
        pygame.draw.rect(image, wood, (7, 4, 2, 9))
    elif vertical and not (edge_mask & EDGE_N and edge_mask & EDGE_S):
        pygame.draw.rect(image, dark, (3, 6, 11, 4))
        pygame.draw.rect(image, wood, (4, 7, 9, 2))
    if gate:
        pygame.draw.line(image, (69, 46, 33), (4, 5), (11, 12), 2)
        pygame.draw.rect(image, highlight, (10, 8, 2, 2))



def _draw_held_item(image: pygame.Surface, item_id: str) -> None:
    """Draw a compact top-down weapon/tool silhouette pointing to the right."""
    dark = (65, 48, 39)
    wood = (126, 79, 48)
    wood_light = (190, 137, 79)
    metal = (151, 165, 164)
    metal_light = (224, 231, 216)
    gold = (224, 181, 83)

    def line(color, start, end, width=1):
        pygame.draw.line(image, color, start, end, width)

    if item_id in ("sword", "king_blade"):
        blade = gold if item_id == "king_blade" else metal
        shine = (255, 226, 139) if item_id == "king_blade" else metal_light
        pygame.draw.rect(image, dark, (2, 7, 4, 3))
        pygame.draw.rect(image, wood, (3, 7, 3, 2))
        pygame.draw.rect(image, gold, (6, 5, 2, 7))
        pygame.draw.polygon(image, blade, [(7, 6), (13, 6), (16, 8), (13, 10), (7, 10)])
        line(shine, (8, 7), (13, 7))
    elif item_id in ("axe", "hatchet"):
        line(wood, (3, 13), (12, 4), 2)
        line(wood_light, (4, 12), (11, 4), 1)
        pygame.draw.polygon(image, metal, [(9, 3), (14, 2), (15, 5), (13, 9), (9, 7)])
        line(metal_light, (11, 4), (14, 3))
    elif item_id == "hammer":
        line(wood, (3, 13), (11, 5), 2)
        pygame.draw.rect(image, dark, (9, 2, 6, 5))
        pygame.draw.rect(image, metal, (9, 2, 5, 3))
        line(metal_light, (10, 3), (13, 3))
    elif item_id == "spear":
        line(dark, (1, 9), (13, 9), 3)
        line(wood_light, (2, 8), (13, 8), 1)
        pygame.draw.polygon(image, metal, [(12, 5), (16, 8), (12, 11), (13, 8)])
        line(metal_light, (13, 7), (15, 8))
    elif item_id == "bow":
        pygame.draw.lines(image, dark, False, [(4, 1), (9, 3), (12, 8), (9, 13), (4, 15)], 3)
        pygame.draw.lines(image, wood, False, [(4, 1), (9, 3), (12, 8), (9, 13), (4, 15)], 2)
        line(metal_light, (4, 1), (4, 15))
        line((220, 214, 184), (4, 8), (12, 8))
        pygame.draw.rect(image, wood_light, (8, 7, 3, 2))
    elif item_id == "crossbow":
        line(dark, (2, 8), (14, 8), 4)
        line(wood, (3, 8), (13, 8), 2)
        line(metal, (8, 3), (14, 8), 2)
        line(metal, (14, 8), (8, 13), 2)
        line(metal_light, (8, 3), (8, 13))
        line(wood_light, (8, 7), (13, 7))
    elif item_id == "stone_weapon":
        line(wood, (3, 10), (10, 6), 2)
        pygame.draw.polygon(image, (133, 139, 133), [(9, 4), (13, 4), (15, 7), (13, 10), (9, 9)])
        pygame.draw.line(image, (199, 202, 190), (10, 5), (13, 5), 1)
    elif item_id == "pickaxe":
        line(dark, (4, 13), (12, 4), 3)
        line(wood_light, (5, 12), (12, 4), 1)
        line(metal, (7, 3), (15, 4), 3)
        line(metal_light, (9, 3), (14, 3))
        pygame.draw.polygon(image, metal, [(7, 3), (9, 1), (11, 3), (8, 5)])
    elif item_id == "shovel":
        line(dark, (3, 13), (12, 4), 3)
        line(wood_light, (4, 12), (11, 4), 1)
        pygame.draw.polygon(image, metal, [(10, 2), (15, 3), (14, 8), (11, 7)])
        line(metal_light, (11, 3), (14, 4))
    elif item_id == "rake":
        line(dark, (3, 13), (12, 4), 3)
        line(wood_light, (4, 12), (11, 4), 1)
        line(metal, (9, 2), (15, 7), 2)
        for x, y in ((10, 2), (12, 3), (14, 5), (15, 7)):
            pygame.draw.rect(image, metal_light, (x, y, 1, 2))
    else:
        # Any future tool still gets a recognisable wooden shaft and metal head.
        line(dark, (3, 13), (12, 4), 3)
        line(wood_light, (4, 12), (11, 4), 1)
        pygame.draw.rect(image, metal, (10, 2, 5, 3))
        line(metal_light, (11, 2), (14, 2))


def make_sprite(kind: str, *, frame: int = 0, variant: int = 0) -> pygame.Surface:
    image = pygame.Surface((16, 16), pygame.SRCALPHA)
    p = lambda color, x, y, w=1, h=1: pygame.draw.rect(image, color, (x, y, w, h))

    if kind in ("player", *NPC_SPRITES.values(), "npc_resident",
                "npc_farmer", "npc_herder", "npc_trader", "npc_guard",
                "entity_b", "entity_g", "entity_G"):
        role = {
            "player": "player",
            "npc_resident": "npc_resident",
            "npc_farmer": "npc_farmer",
            "npc_herder": "npc_herder",
            "npc_trader": "npc_trader",
            "npc_guard": "npc_guard",
            "npc_elder": "npc_elder",
            "entity_b": "bandit",
            "entity_g": "goblin",
            "entity_G": "goblin_king",
        }[kind]
        _draw_person(image, role)
    elif kind.startswith("held_"):
        _draw_held_item(image, kind[5:])
    elif kind == "elder":
        _draw_person(image, "npc_elder")
    elif kind == "entity_caravan":
        _draw_caravan(image)
    elif kind == "entity_C":
        _draw_chest(image)
    elif kind.startswith("entity_"):
        species = {
            "entity_r": "rat", "entity_w": "wolf",
            "entity_c": "cow", "entity_o": "sheep", "entity_h": "chicken",
            "entity_k": "rabbit", "entity_d": "deer", "entity_e": "fox",
            "entity_p": "boar", "entity_z": "bear", "entity_s": "snake",
        }.get(kind, "unknown")
        _draw_animal(image, species)
    elif kind == "grass":
        _draw_grass(image, variant)
    elif kind == "tree":
        _draw_tree(image, variant)
    elif kind == "forest_floor":
        _draw_forest_ground(image, variant)
    elif kind.startswith("path_"):
        edge_mask = int(kind.rsplit("_", 1)[1]) & 15
        _draw_path(image, edge_mask, variant)
    elif kind.startswith("fence_gate_") or (
        kind.startswith("fence_") and kind.rsplit("_", 1)[1].isdigit()
    ):
        edge_mask = int(kind.rsplit("_", 1)[1]) & 15
        _draw_fence(image, edge_mask, variant, gate=kind.startswith("fence_gate_"))
    elif kind == "rock":
        _draw_rock_wall(image, 0, variant, dungeon=False)
    elif kind == "water":
        water = (
            ((49, 111, 145), (81, 155, 176), (132, 199, 197)),
            ((48, 106, 143), (74, 148, 171), (126, 194, 194)),
            ((54, 116, 148), (88, 161, 181), (142, 205, 200)),
            ((46, 103, 139), (77, 145, 169), (120, 188, 190)),
        )[int(variant) % 4]
        deep, mid, sparkle = water
        image.fill(deep)
        # Uneven horizontal bands make the water feel like a surface, not a flat fill.
        for x, y, width in ((1, 2, 5), (8, 5, 6), (3, 10, 7), (10, 13, 4)):
            pygame.draw.line(image, mid, (x, y), (min(15, x + width), y), 1)
        ripple_y = 5 if int(frame) % 2 == 0 else 6
        pygame.draw.line(image, sparkle, (2 + variant % 3, ripple_y),
                         (5 + variant % 3, ripple_y), 1)
        pygame.draw.line(image, sparkle, (10, 10 + variant % 3), (13, 10 + variant % 3), 1)
        image.set_at(((7 + variant) % 15, 3 + variant % 2), (167, 215, 205))
    elif kind in ("cave", "cave_floor"):
        _draw_stone_floor(image, variant, dungeon=False)
    elif kind == "dungeon_floor":
        _draw_stone_floor(image, variant, dungeon=True)
    elif kind.startswith("mountain_rock_"):
        edge_mask = int(kind.rsplit("_", 1)[1]) & 15
        _draw_rock_wall(image, edge_mask, variant, dungeon=False)
    elif kind.startswith("dungeon_wall_"):
        edge_mask = int(kind.rsplit("_", 1)[1]) & 15
        _draw_rock_wall(image, edge_mask, variant, dungeon=True)
    elif kind.startswith("house_wall_"):
        edge_mask = int(kind.rsplit("_", 1)[1]) & 15
        _draw_house_wall(image, edge_mask, variant)
    elif kind.startswith("house_door_"):
        side = kind.rsplit("_", 1)[1]
        _draw_house_door(image, side if side in ("n", "e", "s", "w") else "s")
    elif kind in ("house", "door"):
        if kind == "house":
            _draw_house_wall(image, 0, variant)
        else:
            _draw_house_door(image, "s")
    elif kind in ("road", "floor"):
        if kind == "road":
            _draw_path(image, 0, variant)
        else:
            image.fill((105, 98, 84))
            for y in (3, 8, 13):
                pygame.draw.line(image, (76, 72, 67), (1, y), (14, y), 1)
                pygame.draw.line(image, (143, 132, 111), (2, y - 1), (13, y - 1), 1)
            pygame.draw.line(image, (77, 71, 64), (6, 0), (6, 4), 1)
            pygame.draw.line(image, (77, 71, 64), (11, 9), (11, 13), 1)
    elif kind in ("dirt", "farmland"):
        image.fill((125, 83, 55) if kind == "dirt" else (100, 69, 49))
        for y in (3, 8, 13):
            pygame.draw.line(image, (77, 54, 42), (0, y), (15, y), 1)
            pygame.draw.line(image, (157, 109, 67), (1, y + 1), (14, y + 1), 1)
        for x, y in ((3, 5), (12, 11), (7, 1)):
            image.set_at((x, y), (184, 132, 77) if kind == "dirt" else (130, 88, 57))
        if kind == "farmland":
            pygame.draw.line(image, (67, 48, 39), (0, 6), (15, 6), 1)
    elif kind in ("fence", "fence_gate"):
        _draw_fence(image, 0, variant, gate=(kind == "fence_gate"))
    elif kind in ("stairs_down", "stairs_up"):
        image.fill((72, 76, 77))
        pygame.draw.rect(image, (45, 49, 54), (2, 2, 12, 12))
        for y in (4, 7, 10, 13):
            pygame.draw.line(image, (164, 157, 139), (3, y), (12, y), 2)
            pygame.draw.line(image, (103, 105, 102), (3, y + 1), (12, y + 1), 1)
        if kind == "stairs_up":
            pygame.draw.polygon(image, (214, 188, 127), [(8, 3), (5, 7), (7, 7), (7, 12), (9, 12), (9, 7), (11, 7)])
        else:
            pygame.draw.polygon(image, (214, 188, 127), [(5, 8), (7, 8), (7, 4), (9, 4), (9, 8), (11, 8), (8, 12)])
    elif kind in ("campfire", "workbench", "forge"):
        _draw_forest_ground(image, variant)
        pygame.draw.ellipse(image, (25, 44, 32, 130), (1, 11, 15, 5))
        if kind == "campfire":
            # Charred crossed logs inside an irregular ring of pale field stones.
            for x, y in ((3, 8), (11, 7), (4, 12), (12, 11), (7, 3), (8, 13)):
                pygame.draw.rect(image, (126, 119, 99), (x, y, 2, 2))
                image.set_at((x, y), (169, 161, 133))
            pygame.draw.line(image, (81, 52, 36), (4, 11), (12, 7), 2)
            pygame.draw.line(image, (81, 52, 36), (5, 7), (11, 12), 2)
            flame_y = 5 if int(frame) % 2 == 0 else 4
            pygame.draw.polygon(image, (192, 71, 34), [
                (5, 10), (5, flame_y + 2), (8, flame_y - 2),
                (11, flame_y + 1), (11, 10), (8, 12),
            ])
            pygame.draw.polygon(image, (244, 143, 48), [
                (7, 10), (7, flame_y + 1), (9, flame_y),
                (10, 9), (8, 11),
            ])
            image.set_at((8, flame_y + 1), (255, 218, 104))
        elif kind == "workbench":
            # Top-down carpenter's bench with a plank top, legs and hand tools.
            pygame.draw.rect(image, (75, 47, 32), (2, 3, 12, 11))
            pygame.draw.rect(image, (139, 83, 48), (3, 3, 10, 10))
            for y in (5, 8, 11):
                pygame.draw.line(image, (101, 59, 38), (3, y), (12, y), 1)
                pygame.draw.line(image, (187, 128, 73), (4, y - 1), (11, y - 1), 1)
            # A small steel hammer and a square of unfinished timber.
            pygame.draw.line(image, (68, 57, 46), (6, 5), (9, 9), 1)
            pygame.draw.rect(image, (158, 164, 153), (5, 4, 3, 2))
            pygame.draw.rect(image, (213, 165, 91), (9, 9, 3, 2))
            pygame.draw.rect(image, (76, 47, 32), (2, 3, 12, 1))
            pygame.draw.line(image, (213, 165, 91), (3, 4), (12, 4), 1)
        else:
            # Compact stone forge: masonry body, iron rim and glowing firebox.
            pygame.draw.rect(image, (44, 49, 51), (2, 3, 12, 12))
            pygame.draw.rect(image, (111, 107, 93), (3, 3, 10, 2))
            pygame.draw.rect(image, (76, 81, 79), (3, 5, 10, 8))
            pygame.draw.rect(image, (35, 34, 33), (5, 7, 6, 5))
            pygame.draw.line(image, (166, 157, 132), (3, 6), (12, 6), 1)
            pygame.draw.polygon(image, (205, 83, 40), [
                (6, 11), (6, 9), (8, 7), (10, 9), (10, 11),
            ])
            pygame.draw.polygon(image, (246, 168, 65), [
                (7, 10), (8, 8), (9, 10), (8, 11),
            ])
            image.set_at((4, 4), (139, 135, 117))
            image.set_at((11, 4), (139, 135, 117))
    elif kind.startswith("crop_"):
        _draw_grass(image, variant)
        pygame.draw.ellipse(image, (48, 83, 47, 90), (3, 12, 10, 3))
        if kind == "crop_young":
            pygame.draw.line(image, (71, 103, 49), (8, 14), (8, 10), 2)
            pygame.draw.polygon(image, (91, 158, 73), [
                (8, 12), (4, 9), (5, 7), (9, 10),
            ])
        else:
            pygame.draw.line(image, (71, 103, 49), (8, 14), (8, 7), 2)
            pygame.draw.polygon(image, (72, 136, 63), [(8, 10), (3, 7), (4, 5), (8, 8)])
            pygame.draw.polygon(image, (91, 158, 73), [(8, 8), (11, 3), (14, 4), (10, 9)])
            pygame.draw.polygon(image, (115, 175, 77), [(7, 12), (3, 11), (4, 9), (8, 10)])
            if kind == "crop_mature":
                pygame.draw.ellipse(image, (226, 183, 73), (6, 2, 4, 5))
                image.set_at((7, 3), (255, 220, 115))
                image.set_at((10, 5), (167, 112, 49))
    else:
        image.fill((83, 145, 75))
    animated_actor = (
        kind == "player" or kind in NPC_SPRITES.values()
        or kind.startswith("entity_")
    )
    if int(frame) % 2 and animated_actor:
        # Shift only the lower silhouette by one pixel: a crisp, pixel-art
        # step pose that works for humanoids and quadrupeds alike.
        lower_body = image.subsurface((0, 10, 16, 6)).copy()
        image.fill((0, 0, 0, 0), (0, 10, 16, 6))
        image.blit(lower_body, (1, 10))
    return image
