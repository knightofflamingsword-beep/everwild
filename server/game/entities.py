"""Существа и уровни."""
from config import VIEW_DUNGEON, VIEW_WORLD
from data import TYPES
from inventory import Inventory


class Entity:
    def __init__(self, x, y, char, name, hp, atk, verb='бьёт', kind='enemy', reach=1):
        self.x, self.y = x, y
        self.char, self.name = char, name
        self.hp, self.maxhp = hp, hp
        self.atk, self.verb, self.kind = atk, verb, kind
        self.home = (x, y)
        self.angry = False
        self.weapon = self.armor = 0
        self.elder = False
        self.village = -1
        self.tier = 1
        self.reach = reach

        # Память и текущее состояние ИИ. Значения сохраняются вместе с сущностью.
        self.ai_state = 'idle'
        identity = str(char) + str(kind)
        identity_score = sum((index + 1) * ord(value)
                             for index, value in enumerate(identity))
        self.ai_schedule_seed = int(x) * 31 + int(y) * 17 + identity_score
        self.ai_state_since = 0
        self.ai_state_reason = 'spawned'
        self.ai_transition_count = 0
        self.ai_last_transition = None
        self.ai_last_seen_position = None
        self.ai_last_seen_tick = None
        self.ai_memory_confidence = 0.0
        self.ai_patrol_index = 0
        self.ai_cached_path = None
        self.ai_cached_path_goal = None
        self.ai_cached_path_from = None
        self.ai_cached_path_max_dist = None
        self.ai_cached_path_grid = None
        self.ai_returning_home = False
        self.ai_graze_until = 0
        self.ai_hunger = 1.0
        self.ai_needs_tick = None
        self.ai_energy = 1.0
        self.ai_energy_tick = None
        self.wildlife_profile = None

        # Профессия, рабочее место и расписание NPC деревни.
        self.profession = None
        self.profession_name = None
        self.settlement_id = None
        self.home_pos = (x, y)
        self.work_pos = (x, y)
        self.schedule_phase = None
        self.schedule_target = (x, y)
        self.current_task = None
        self.patrol_route = []
        self.ai_generated_patrol_route = None

        # Состояние торгового каравана. Груз хранится в поселении и
        # разделяется с entity.cargo по ссылке, чтобы не было дублирования.
        self.cargo = {}
        self.caravan_active = False
        self.caravan_status = None  # None | outbound | returning
        self.caravan_source = None
        self.caravan_destination = None
        self.caravan_path = []
        self.caravan_last_move = 0
        self.caravan_blocked = 0
        self.caravan_route_record = None

        # Отношение к игроку и владелец — разные свойства.
        # Дикие/мирские животные из мира считаются чужим скотом местных жителей;
        # купленные животные получают owner='player' в husbandry.buy_livestock().
        self.owner = None
        self.owner_name = None

        # Поля домашнего скота (kind == 'livestock').
        self.livestock_type = None
        self.fed = False
        self.product_progress = 0
        self.product_ready = False

        # Состояние скота, принадлежащего поселению (kind == 'animal').
        self.pen_bounds = None
        self.pen_id = None
        self.pen_species = None
        self.village_fed = False
        self.village_product_progress = 0
        self.born_day = 1
        self.breeding_stock = False

    @property
    def attitude(self):
        """Текущее отношение: зависит от типа, гнева и принадлежности."""
        if self.owner == 'player' or self.kind == 'livestock':
            return 'owned'
        if self.kind == 'enemy' or (self.kind == 'peaceful' and self.angry):
            return 'hostile'
        if self.kind == 'peaceful':
            return 'friendly'
        return 'neutral'


def attitude_label(entity):
    """Русское название отношения для интерфейса."""
    return {
        'hostile': 'Враждебное',
        'neutral': 'Нейтральное',
        'friendly': 'Дружественное',
        'owned': 'Твоё',
    }.get(entity.attitude, 'Нейтральное')


def _inventory_property(item_id):
    """Свойство-ярлык: player.gold читает и пишет рюкзак."""
    def get(self):
        return self.inventory.count(item_id)

    def set_(self, value):
        self.inventory.set(item_id, value)

    return property(get, set_)


class Player(Entity):
    def __init__(self, x, y):
        super().__init__(x, y, '@', 'Ты', 20, (3, 5), 'бьёшь', 'player')
        self.inventory = Inventory({'gold': 10, 'potion': 1, 'sword': 1})
        self.equipped_weapon = 'sword'
        self.equipped_tool = None
        self.selected_crop = 'wheat'
        self.watering_can_uses = 0
        self.kills = 0
        self.quest = None
        self.quest_progress = 0
        self.quests_done = set()
        # Отдельная сюжетная цепочка, независимая от обычной доски заданий.
        self.story_quest = None
        self.story_quests_done = set()
        self.won = False
        self.level = 1
        self.xp = 0
        self.skill_points = 0
        self.skills = {}

    gold = _inventory_property('gold')
    potions = _inventory_property('potion')
    meat = _inventory_property('meat')


def spawn(x, y, ch):
    t = TYPES[ch]
    e = Entity(x, y, ch, t['name'], t['hp'], t['atk'], t['verb'],
               t['kind'], t.get('range', 1))
    e.skittish = bool(t.get('skittish', False))
    e.wildlife_profile = t.get('wildlife_profile')
    return e


class Level:
    def __init__(self, name, grid, depth=0, is_dungeon=False,
                 biomes=None, villages=None):
        self.name = name
        self.grid = grid
        self.depth = depth
        self.is_dungeon = is_dungeon
        self.biomes = biomes
        self.villages = villages or []
        self.settlements = []  # Экономические состояния деревень, создаются после worldgen.
        self.entities = []
        self.seen = set()
        # Координаты грядок -> тип культуры, рост, влажность и удобрение.
        self.crops = {}
        self.up_stair = None
        self.down_stair = None
        self.cave_pos = None
        self.player_start = None
        self.h = len(grid)
        self.w = len(grid[0]) if grid else 0

    @property
    def view_radius(self):
        return VIEW_DUNGEON if self.is_dungeon else VIEW_WORLD
