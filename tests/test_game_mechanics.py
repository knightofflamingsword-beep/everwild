"""Regression tests for core player-facing game mechanics."""
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

GAME_DIR = Path(__file__).resolve().parents[1] / "server" / "game"
sys.path.insert(0, str(GAME_DIR))

from config import GRASS  # noqa: E402
from entities import Level, Player, spawn  # noqa: E402
from husbandry import (  # noqa: E402
    advance_livestock, buy_livestock, collect_livestock, feed_all_livestock,
    feed_livestock,
)
from inventory import Inventory  # noqa: E402
from mechanics import hit  # noqa: E402
from leveling import gain_xp, xp_to_next  # noqa: E402
from skills import spend_skill_point  # noqa: E402
from trading import (  # noqa: E402
    buy_potion, craft_food, quest_action, sell_item, upgrade_weapon,
)


@pytest.fixture
def player():
    result = Player(10, 10)
    result.inventory = Inventory()
    result.gold = 100
    result.hp = result.maxhp = 20
    return result


@pytest.fixture
def state(player):
    return {"player": player, "log": []}


def test_inventory_add_remove_and_zero_stack(player):
    inv = player.inventory
    inv.add("wood", 4)
    assert inv.count("wood") == 4
    assert inv.remove("wood", 3) is True
    assert inv.count("wood") == 1
    assert inv.remove("wood", 1) is True
    assert inv.count("wood") == 0


def test_inventory_failed_remove_does_not_change_stack(player):
    player.inventory.add("wood", 2)
    assert player.inventory.remove("wood", 3) is False
    assert player.inventory.count("wood") == 2


def test_inventory_unknown_item_is_rejected(player):
    with pytest.raises(KeyError):
        player.inventory.add("not_an_item", 1)


def test_inventory_stacks_exclude_currency(player):
    player.inventory.add("gold", 30)
    player.inventory.add("wood", 2)
    player.inventory.add("potion", 1)
    stacks = player.inventory.stacks()
    assert ("gold", 30) not in stacks
    assert ("wood", 2) in stacks
    assert ("potion", 1) in stacks


def test_buy_potion_spends_gold_and_adds_potion(state, player):
    result = buy_potion(state)
    assert result == "Куплено зелье лечения."
    assert player.gold == 85
    assert player.potions == 1


def test_buy_potion_without_gold_is_atomic(state, player):
    player.gold = 14
    before = player.potions
    assert buy_potion(state) == "Не хватает золота."
    assert player.gold == 14
    assert player.potions == before


def test_weapon_upgrade_spends_price_and_increments_rank(state, player):
    player.gold = 40
    assert upgrade_weapon(state) == "Оружие улучшено: +1 к урону."
    assert player.gold == 0
    assert player.weapon == 1


def test_weapon_upgrade_without_gold_changes_nothing(state, player):
    player.gold = 39
    assert upgrade_weapon(state) == "Не хватает золота."
    assert (player.gold, player.weapon) == (39, 0)


def test_craft_food_consumes_exact_ingredients(state, player):
    player.inventory.add("wheat", 3)
    player.inventory.add("wood", 2)
    result = craft_food(state, "bread")
    assert result == "Приготовлено: Хлеб x1."
    assert player.inventory.count("wheat") == 1
    assert player.inventory.count("wood") == 1
    assert player.inventory.count("bread") == 1


def test_craft_food_missing_ingredient_preserves_inventory(state, player):
    player.inventory.add("wheat", 2)
    before = dict(player.inventory._items)
    assert craft_food(state, "bread").startswith("Не хватает:")
    assert player.inventory._items == before


def test_unknown_recipe_is_rejected_without_changes(state, player):
    player.inventory.add("wood", 1)
    before = dict(player.inventory._items)
    assert craft_food(state, "unknown") == "Неизвестный рецепт."
    assert player.inventory._items == before


def test_sell_item_adds_gold_and_removes_requested_amount(state, player):
    player.inventory.add("wood", 4)
    assert sell_item(state, "wood", 3) == "Продано: Древесина x3 (+9 золота)."
    assert player.gold == 109
    assert player.inventory.count("wood") == 1


@pytest.mark.parametrize(
    ("item_id", "amount", "message"),
    [
        ("gold", 1, "Валюту продавать нельзя."),
        ("wood", 0, "Некорректное количество."),
        ("wood", -1, "Некорректное количество."),
        ("wood", 1.5, "Некорректное количество."),
        ("missing", 1, "Неизвестный предмет."),
    ],
)
def test_invalid_sale_does_not_change_player(state, player, item_id, amount, message):
    player.inventory.add("wood", 2)
    before = (player.gold, dict(player.inventory._items))
    assert sell_item(state, item_id, amount) == message
    assert (player.gold, dict(player.inventory._items)) == before


def test_sell_last_equipped_weapon_unequips_it(state, player):
    player.inventory.add("sword", 1)
    player.equipped_weapon = "sword"
    sell_item(state, "sword")
    assert player.inventory.count("sword") == 0
    assert player.equipped_weapon is None


def test_delivery_quest_consumes_items_and_grants_rewards(state, player):
    player.quests_done.add("rats")
    player.inventory.add("wheat", 6)

    assert "Принеси Старейшине 6 пшеницы" in quest_action(state)
    assert player.quest == "wheat"
    assert player.quest_progress == 6

    result = quest_action(state)
    assert result.startswith("Задание выполнено!")
    assert player.quest is None
    assert player.quest_progress == 0
    assert player.inventory.count("wheat") == 0
    assert player.gold == 120
    assert player.inventory.count("carrot_seed") == 3
    assert player.inventory.count("potato_seed") == 3
    assert "wheat" in player.quests_done


def test_incomplete_delivery_quest_can_be_cancelled_without_rewards(state, player):
    player.quests_done.add("rats")
    player.inventory.add("wheat", 2)
    quest_action(state)
    before_gold = player.gold
    assert quest_action(state) == "Задание отменено."
    assert player.quest is None
    assert player.inventory.count("wheat") == 2
    assert player.gold == before_gold
    assert "wheat" not in player.quests_done


def test_xp_threshold_and_multiple_levelups(state, player):
    assert xp_to_next(1) == 20
    player.hp = 10
    assert gain_xp(state, 50) == 2
    assert player.level == 3
    assert player.xp == 0
    assert player.maxhp == 24
    assert player.hp == 14
    assert player.skill_points == 2


def test_nonpositive_xp_does_not_change_player(state, player):
    before = (player.xp, player.level, player.maxhp, player.skill_points)
    assert gain_xp(state, 0) == 0
    assert gain_xp(state, -10) == 0
    assert (player.xp, player.level, player.maxhp, player.skill_points) == before


def test_skill_requires_unlock_level_and_preserves_point(state, player):
    player.skill_points = 1
    before = (player.skill_points, dict(player.skills), player.maxhp)
    ok, _message = spend_skill_point(state, "vitality")
    assert ok is False
    assert (player.skill_points, player.skills, player.maxhp) == before


def test_vitality_increases_max_hp_and_heals_up_to_new_max(state, player):
    player.level = 3
    player.skill_points = 1
    player.hp = 19
    ok, _message = spend_skill_point(state, "vitality")
    assert ok is True
    assert player.skill_points == 0
    assert player.skills["vitality"] == 1
    assert player.maxhp == 24
    assert player.hp == 23


def test_skill_cannot_exceed_max_rank_or_spend_without_points(state, player):
    player.level = 2
    player.skills["power_strike"] = 3
    player.skill_points = 1
    before = (player.skill_points, dict(player.skills))
    ok, _message = spend_skill_point(state, "power_strike")
    assert ok is False
    assert (player.skill_points, player.skills) == before

    player.skills["power_strike"] = 0
    player.skill_points = 0
    ok, _message = spend_skill_point(state, "power_strike")
    assert ok is False
    assert player.skill_points == 0
    assert player.skills["power_strike"] == 0


def _farm_state(player):
    world = Level("Test world", [[GRASS] * 30 for _ in range(30)])
    world.villages = [(player.x, player.y, 2, 2, 25, 25)]
    return {"player": player, "world": world, "current": world, "log": []}


def test_buy_livestock_spends_gold_and_places_it_on_free_tile(player):
    state = _farm_state(player)
    player.gold = 100
    result = buy_livestock(state, "chicken")
    assert result.startswith("Куплено:")
    animal = next(e for e in state["world"].entities if e.kind == "livestock")
    assert player.gold == 55
    assert (animal.x, animal.y) != (player.x, player.y)
    assert animal.livestock_type == "chicken"
    assert animal.owner == "player"
    assert animal.fed is False


def test_buy_livestock_without_gold_does_not_spawn_animal(player):
    state = _farm_state(player)
    player.gold = 44
    assert buy_livestock(state, "chicken").startswith("Не хватает золота:")
    assert player.gold == 44
    assert state["world"].entities == []


def test_feed_livestock_requires_hay_and_does_not_change_animal(player):
    state = _farm_state(player)
    animal = spawn(12, 12, "c")
    animal.kind = "livestock"
    animal.livestock_type = "cow"
    state["world"].entities.append(animal)
    before = (animal.fed, animal.product_progress)
    assert feed_livestock(state, animal).startswith("Нет сена.")
    assert (animal.fed, animal.product_progress) == before


def test_chicken_uses_wheat_instead_of_hay_for_feed(player):
    state = _farm_state(player)
    chicken = spawn(12, 12, "h")
    chicken.kind = "livestock"
    chicken.livestock_type = "chicken"
    state["world"].entities.append(chicken)

    player.inventory.add("hay", 1)
    assert feed_livestock(state, chicken).startswith("Нет пшеницы.")
    assert player.inventory.count("hay") == 1
    assert chicken.fed is False

    player.inventory.add("wheat", 1)
    assert feed_livestock(state, chicken).startswith("Курица накормлена.")
    assert player.inventory.count("wheat") == 0
    assert player.inventory.count("hay") == 1
    assert chicken.fed is True


def test_feed_all_uses_each_animal_species_feed(player):
    state = _farm_state(player)
    chicken = spawn(12, 12, "h")
    chicken.kind = "livestock"
    chicken.livestock_type = "chicken"
    cow = spawn(13, 12, "c")
    cow.kind = "livestock"
    cow.livestock_type = "cow"
    state["world"].entities.extend((chicken, cow))
    player.inventory.add("wheat", 1)
    player.inventory.add("hay", 1)

    assert feed_all_livestock(state) == "Накормлено животных: 2."
    assert chicken.fed is True
    assert cow.fed is True
    assert player.inventory.count("wheat") == 0
    assert player.inventory.count("hay") == 0


def test_livestock_tick_makes_product_ready_and_collection_resets(monkeypatch, player):
    state = _farm_state(player)
    animal = spawn(12, 12, "c")
    animal.kind = "livestock"
    animal.livestock_type = "cow"
    animal.fed = True
    animal.product_progress = 23
    state["world"].entities.append(animal)
    player.inventory.add("hay", 1)

    advance_livestock(state)
    assert animal.product_ready is True
    assert animal.fed is False
    assert animal.product_progress == 24

    monkeypatch.setattr("config.RNG.randint", lambda _low, _high: 1)
    result = collect_livestock(state, animal)
    assert result.startswith("Получено:")
    assert player.inventory.count("milk") == 1
    assert animal.product_ready is False
    assert animal.fed is False
    assert animal.product_progress == 0


def test_collect_unready_livestock_does_not_add_product(player):
    state = _farm_state(player)
    animal = spawn(12, 12, "c")
    animal.kind = "livestock"
    animal.livestock_type = "cow"
    state["world"].entities.append(animal)
    assert collect_livestock(state, animal).startswith("Животное голодно.")
    assert player.inventory.count("milk") == 0



def test_hit_clamps_hp_and_does_not_damage_an_already_dead_defender(monkeypatch):
    import mechanics

    monkeypatch.setattr(mechanics.RNG, "randint", lambda _low, _high: 4)
    attacker = SimpleNamespace(atk=(4, 4), weapon=0, skills={})
    defender = SimpleNamespace(hp=2, armor=0, skills={})

    assert hit(attacker, defender) == 2
    assert defender.hp == 0

    assert hit(attacker, defender) == 0
    assert defender.hp == 0
