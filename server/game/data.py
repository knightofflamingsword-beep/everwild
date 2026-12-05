"""Игровые данные: предметы, опыт, навыки, существа и квесты."""

ITEMS = {
    'gold': dict(name='Золото', kind='currency'),
    'potion': dict(name='Зелье лечения', kind='consumable', heal=12,
                   desc='Восстанавливает 12 HP.',
                   use_text='Ты выпиваешь зелье: +12 HP.',
                   empty_text='Зелий нет — загляни к жителям.'),
    'meat': dict(name='Мясо', kind='consumable', heal=5,
                 desc='Восстанавливает 5 HP.',
                 use_text='Ты съедаешь мясо: +5 HP.',
                 empty_text='Мяса нет.'),
    'hay': dict(name='Сено', kind='material', price=5, shop_tier=0,
                desc='Корм для коров и овец. Одной порции хватает на один цикл продукции.'),
    'hide': dict(name='Шкура', kind='material',
                 desc='Трофей охоты. Можно продать торговцу.'),
    'egg': dict(name='Яйцо', kind='consumable', heal=2,
                desc='Продукт от курицы. Восстанавливает 2 HP.',
                use_text='Ты съедаешь яйцо: +2 HP.'),
    'milk': dict(name='Молоко', kind='consumable', heal=4,
                 desc='Продукт от коровы. Восстанавливает 4 HP.',
                 use_text='Ты выпиваешь молоко: +4 HP.'),
    'wool': dict(name='Шерсть', kind='material',
                 desc='Продукт от овцы. Можно продать или использовать в ремесле.'),

    # Боевые предметы. Топор для рубки имеет отдельный id: hatchet.
    'sword': dict(name='Меч', kind='weapon', atk=(4, 7), range=1,
                  price=45, shop_tier=0,
                  desc='Надёжное оружие ближнего боя.'),
    'spear': dict(name='Копьё', kind='weapon', atk=(4, 6), range=2,
                  price=55, shop_tier=0,
                  desc='Атакует по прямой на расстоянии до 2 клеток.'),
    'axe': dict(name='Топор', kind='weapon', atk=(6, 9), range=1,
                price=65, shop_tier=1,
                desc='Тяжёлое оружие с высоким уроном.'),
    'hammer': dict(name='Молот', kind='weapon', atk=(7, 10), range=1,
                   price=110, shop_tier=2, effect='stun', stun_chance=0.20,
                   desc='Сильный удар. 20% шанс оглушить врага.'),
    'bow': dict(name='Лук', kind='weapon', atk=(3, 6), range=5,
                ammo='arrow', price=75, shop_tier=0,
                desc='Дальний бой. Требует стрел.'),
    'crossbow': dict(name='Арбалет', kind='weapon', atk=(5, 8), range=6,
                     ammo='bolt', price=130, shop_tier=2,
                     desc='Мощный дальний выстрел. Требует болтов.'),
    'stone_weapon': dict(name='Метательный камень', kind='weapon', atk=(2, 4),
                         range=4, ammo='stone', price=10, shop_tier=0,
                         desc='Слабое, но дешёвое метательное оружие.'),
    'king_blade': dict(name='Клинок Короля гоблинов', kind='weapon',
                       atk=(9, 13), range=1,
                       desc='Трофей из логова гоблинов. Лучший клинок в игре.'),

    # Инструменты экипируются отдельно от боевого оружия.
    'pickaxe': dict(name='Кирка', kind='tool', tool_action='mine',
                    price=50, shop_tier=0,
                    desc='Добывает железную руду из скал.'),
    'hatchet': dict(name='Топор лесоруба', kind='tool', tool_action='chop',
                    price=35, shop_tier=0,
                    desc='Рубит деревья и даёт древесину.'),
    'shovel': dict(name='Лопата', kind='tool', tool_action='dig',
                   price=25, shop_tier=0,
                   desc='Перекапывает травянистую землю.'),
    'rake': dict(name='Грабли', kind='tool', tool_action='rake',
                 price=20, shop_tier=0,
                 desc='Разравнивает вскопанную землю под грядки.'),

    # Боеприпасы и добываемые ресурсы хранятся стопками в материалах.
    'arrow': dict(name='Стрела', kind='material', price=2, shop_tier=0,
                  desc='Боеприпас для лука.'),
    'bolt': dict(name='Болт', kind='material', price=3, shop_tier=1,
                 desc='Боеприпас для арбалета.'),
    'stone': dict(name='Камень', kind='material', price=1, shop_tier=0,
                  desc='Боеприпас для метательного камня.'),
    'iron_ore': dict(name='Железная руда', kind='material',
                     desc='Руда, добытая киркой.'),
    'wood': dict(name='Древесина', kind='material',
                 desc='Древесина, полученная при рубке деревьев.'),
    'soil': dict(name='Земля', kind='material',
                 desc='Земля, выкопанная лопатой.'),
    'wheat_seed': dict(name='Семена пшеницы', kind='material', price=3,
                       shop_tier=0,
                       desc='Посади на подготовленную грядку клавишей z.'),
    'wheat': dict(name='Пшеница', kind='material',
                  desc='Урожай. Можно испечь хлеб или продать торговцу.'),
    'carrot_seed': dict(name='Семена моркови', kind='material', price=4,
                        shop_tier=0, desc='Семена моркови для посадки.'),
    'potato_seed': dict(name='Семена картофеля', kind='material', price=5,
                        shop_tier=0, desc='Семена картофеля для посадки.'),
    'carrot': dict(name='Морковь', kind='material',
                   desc='Овощной урожай. Можно продать или приготовить.'),
    'potato': dict(name='Картофель', kind='material',
                   desc='Овощной урожай. Можно продать или приготовить.'),
    'fertilizer': dict(name='Удобрение', kind='material', price=8,
                       shop_tier=0, desc='Увеличивает урожай с одной грядки.'),
    'watering_can': dict(name='Лейка', kind='tool', tool_action='water',
                         price=35, shop_tier=0,
                         desc='Поливает посевы. Наполняется у воды; 5 применений.'),
    'bread': dict(name='Хлеб', kind='consumable', heal=8,
                  desc='Восстанавливает 8 HP.',
                  use_text='Ты съедаешь хлеб: +8 HP.'),
    'vegetable_stew': dict(name='Овощное рагу', kind='consumable', heal=12,
                           desc='Восстанавливает 12 HP.',
                           use_text='Ты съедаешь овощное рагу: +12 HP.'),
}

# Параметры культур: семена, урожай, срок роста и символ зрелого растения.
CROPS = {
    'wheat': dict(name='Пшеница', seed='wheat_seed', product='wheat',
                  grow_ticks=30, yield_range=(3, 5), mature_glyph='🌾'),
    'carrot': dict(name='Морковь', seed='carrot_seed', product='carrot',
                   grow_ticks=24, yield_range=(2, 4), mature_glyph='🥕'),
    'potato': dict(name='Картофель', seed='potato_seed', product='potato',
                   grow_ticks=36, yield_range=(3, 5), mature_glyph='🥔'),
}
CROP_SEED_TO_ID = {cfg['seed']: crop_id for crop_id, cfg in CROPS.items()}

# Животные покупаются на ферме в деревне. Каждое кормление запускает
# один цикл производства; готовую продукцию нужно забрать вручную.
LIVESTOCK = {
    'chicken': dict(name='Курица', char='h', price=45, product='egg',
                    product_ticks=18, yield_range=(1, 2), feed_item='wheat',
                    meat_yield=(1, 2)),
    'cow': dict(name='Корова', char='c', price=140, product='milk',
                product_ticks=24, yield_range=(1, 1), feed_item='hay',
                meat_yield=(3, 5)),
    'sheep': dict(name='Овца', char='o', price=95, product='wool',
                  product_ticks=30, yield_range=(1, 2), feed_item='hay',
                  meat_yield=(2, 3)),
}
MAX_LIVESTOCK = 12

# Параметры поведения диких травоядных.
WILDLIFE_PROFILES = {
    'rabbit': dict(flee_radius=6, flee_ticks=3, graze_ticks=4, forage_radius=5),
    'deer': dict(flee_radius=8, flee_ticks=5, graze_ticks=8, forage_radius=8),
}

# Рецепты: древесина расходуется как топливо для приготовления.
FOOD_RECIPES = {
    'bread': dict(name='Испечь хлеб', ingredients={'wheat': 2, 'wood': 1},
                 result='bread', amount=1),
    'vegetable_stew': dict(
        name='Приготовить овощное рагу',
        ingredients={'carrot': 1, 'potato': 1, 'wood': 1},
        result='vegetable_stew', amount=1),
}

WATERING_CAN_CAPACITY = 5
WATER_DURATION = 8
FERTILIZER_YIELD_BONUS = 2


POTION_PRICE = 15
MEAT_SELL_PRICE = 4

# Цена, по которой торговцы покупают одну единицу предмета.
# Все предметы рюкзака, кроме золота, можно продать.
SELL_PRICES = {
    'potion': 7, 'meat': 4,
    'sword': 22, 'spear': 27, 'axe': 32, 'hammer': 55,
    'bow': 37, 'crossbow': 65, 'stone_weapon': 5,
    'king_blade': 150,
    'pickaxe': 25, 'hatchet': 18, 'shovel': 13, 'rake': 10,
    'arrow': 1, 'bolt': 1, 'stone': 1,
    'iron_ore': 8, 'wood': 3, 'soil': 1,
    'wheat_seed': 1, 'wheat': 4,
    'carrot_seed': 2, 'potato_seed': 2,
    'carrot': 3, 'potato': 3, 'fertilizer': 3,
    'watering_can': 17, 'bread': 5, 'vegetable_stew': 8,
    'hay': 2, 'egg': 3, 'milk': 5, 'wool': 8, 'hide': 7,
}

# Рост идёт игровыми тиками мира (один тик примерно 0,6 секунды реального времени).
WHEAT_GROW_TICKS = 30

KIND_ORDER = ('consumable', 'weapon', 'tool', 'material')
KIND_NAMES = {
    'consumable': 'Расходуемое',
    'weapon': 'Оружие',
    'tool': 'Инструменты',
    'material': 'Материалы',
}

XP_BASE = 20
XP_STEP = 10
LEVEL_HP_BONUS = 2
LEVEL_SKILL_POINTS = 1

SKILLS = {
    'power_strike': dict(name='Мощный удар', desc='+1 к урону за ранг.',
                         max_rank=3, unlock_level=2),
    'thick_skin': dict(name='Толстая кожа', desc='+1 к защите за ранг.',
                       max_rank=3, unlock_level=2),
    'vitality': dict(name='Живучесть', desc='+4 к максимуму HP за ранг.',
                     max_rank=3, unlock_level=3),
}

TYPES = {
    'r': dict(name='Крыса', hp=4, atk=(1, 2), verb='кусает', kind='enemy',
              gold=(1, 3), xp=3, drops=[('stone', 0.15, (1, 2))]),
    'g': dict(name='Гоблин', hp=8, atk=(2, 4), verb='бьёт', kind='enemy',
              gold=(3, 7), xp=6,
              drops=[('arrow', 0.25, (1, 3)), ('potion', 0.08, (1, 1))]),
    'b': dict(name='Разбойник', hp=12, atk=(3, 5), verb='грабит', kind='enemy',
              gold=(6, 12), xp=10,
              drops=[('arrow', 0.20, (1, 4)), ('bolt', 0.25, (1, 3)),
                     ('potion', 0.20, (1, 1))]),
    'w': dict(name='Волк', hp=6, atk=(2, 3), verb='кусает', kind='enemy',
              gold=(0, 1), xp=5, meat=1),
    'v': dict(name='Житель', hp=10, atk=(2, 3), verb='бьёт', kind='peaceful',
              gold=(2, 6)),
    'f': dict(name='Фермер', hp=8, atk=(1, 2), verb='бьёт', kind='peaceful',
              gold=(1, 3)),
    'c': dict(name='Корова', hp=6, atk=(1, 2), verb='бодает', kind='animal',
              meat=2),
    'o': dict(name='Овца', hp=3, atk=(1, 1), verb='бодает', kind='animal',
              meat=1),
    'h': dict(name='Курица', hp=4, atk=(0, 0), verb='', kind='animal',
              meat=1),
    # Дикая фауна. skittish — добыча, которая убегает от игрока.
    'k': dict(name='Кролик', hp=2, atk=(0, 0), verb='', kind='animal',
              meat=1, skittish=True, wildlife_profile='rabbit'),
    'd': dict(name='Олень', hp=7, atk=(1, 2), verb='бодает', kind='animal',
              meat=3, skittish=True, wildlife_profile='deer',
              drops=[('hide', 0.5, (1, 1))]),
    'e': dict(name='Лиса', hp=4, atk=(1, 2), verb='кусает', kind='animal',
              meat=1, skittish=True, drops=[('hide', 0.4, (1, 1))]),
    'p': dict(name='Кабан', hp=11, atk=(2, 4), verb='таранит', kind='enemy',
              gold=(0, 2), xp=8, meat=3, drops=[('hide', 0.5, (1, 1))]),
    'z': dict(name='Медведь', hp=24, atk=(4, 6), verb='бьёт лапой',
              kind='enemy', gold=(0, 3), xp=22, meat=4,
              drops=[('hide', 1.0, (1, 2)), ('potion', 0.15, (1, 1))]),
    's': dict(name='Змея', hp=3, atk=(1, 3), verb='жалит', kind='enemy',
              xp=3),
    'G': dict(name='Король гоблинов', hp=35, atk=(4, 7), verb='сокрушает',
              kind='enemy', gold=(60, 100), xp=80, boss=True,
              drops=[('king_blade', 1.0, (1, 1)), ('potion', 1.0, (2, 3))]),
    'C': dict(name='Сундук', hp=1, atk=(0, 0), verb='', kind='chest'),
}

# Типы заданий (поле kind, по умолчанию 'kill'):
#   kill    — убить target существ типа key;
#   deliver — принести target штук предмета item (при сдаче предметы забираются);
#   chest   — открыть target сундуков после взятия задания.
QUESTS = {
    'rats': dict(text='Убей 5 крыс', target=5, key='r', reward=20, xp=15,
                 reward_items={'potion': 2}),
    'wheat': dict(text='Принеси Старейшине 6 пшеницы', kind='deliver',
                  item='wheat', target=6, reward=20, xp=12,
                  reward_items={'carrot_seed': 3, 'potato_seed': 3}),
    'wood': dict(text='Принеси Старейшине 8 древесины', kind='deliver',
                 item='wood', target=8, reward=25, xp=15,
                 reward_items={'fertilizer': 3}),
    'wolves': dict(text='Убей 3 волков', target=3, key='w', reward=28,
                   xp=20, reward_items={'potion': 1}),
    'goblins': dict(text='Убей 3 гоблинов', target=3, key='g', reward=35,
                    xp=30, reward_items={'bolt': 8, 'potion': 1}),
    'eggs': dict(text='Принеси Старейшине 4 яйца', kind='deliver',
                 item='egg', target=4, reward=30, xp=20,
                 reward_items={'hay': 6}),
    'bread': dict(text='Принеси Старейшине 3 хлеба', kind='deliver',
                  item='bread', target=3, reward=35, xp=25,
                  reward_items={'potion': 1}),
    'ore': dict(text='Принеси Старейшине 5 железной руды', kind='deliver',
                item='iron_ore', target=5, reward=45, xp=30,
                reward_items={'bolt': 6}),
    'chests': dict(text='Открой 3 сундука в подземельях', kind='chest',
                   target=3, reward=40, xp=35, reward_items={'potion': 2}),
    'bandits': dict(text='Убей 3 разбойников', target=3, key='b', reward=60,
                    xp=45, reward_items={'bolt': 6, 'potion': 2}),
    'goblin_horde': dict(text='Убей 8 гоблинов', target=8, key='g',
                         reward=80, xp=60, reward_items={'potion': 3}),
    'boss': dict(text='Победи Короля гоблинов в глубине пещер', target=1,
                 key='G', reward=120, xp=100),
}
QUEST_ORDER = ['rats', 'wheat', 'wood', 'wolves', 'goblins', 'eggs', 'bread',
               'ore', 'chests', 'bandits', 'goblin_horde', 'boss']

CHEST_LOOT = {
    1: dict(rolls=(1, 2), gold=(8, 20),
            table=[('potion', 30, (1, 2)), ('arrow', 25, (3, 6)),
                   ('stone', 10, (3, 6)), ('meat', 10, (1, 2)),
                   ('spear', 8, (1, 1)), ('bow', 8, (1, 1)),
                   ('axe', 5, (1, 1))]),
    2: dict(rolls=(1, 3), gold=(15, 35),
            table=[('potion', 25, (1, 3)), ('arrow', 20, (4, 8)),
                   ('bolt', 20, (3, 6)), ('axe', 10, (1, 1)),
                   ('hammer', 10, (1, 1)), ('crossbow', 8, (1, 1)),
                   ('bow', 7, (1, 1))]),
    3: dict(rolls=(2, 3), gold=(30, 60),
            table=[('potion', 30, (2, 3)), ('bolt', 20, (4, 8)),
                   ('arrow', 15, (5, 10)), ('hammer', 15, (1, 1)),
                   ('crossbow', 15, (1, 1)), ('axe', 5, (1, 1))]),
}
