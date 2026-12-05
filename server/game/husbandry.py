"""Животноводство: покупка, кормление и получение продукции."""
from config import GRASS, RNG
from data import ITEMS, LIVESTOCK, MAX_LIVESTOCK
from entities import spawn


LIVESTOCK_FEED_ID = 'hay'

def _feed_item_id(animal):
    """Return the feed configured for this species, with legacy hay fallback."""
    cfg = LIVESTOCK.get(getattr(animal, 'livestock_type', None), {})
    return cfg.get('feed_item', LIVESTOCK_FEED_ID)


def _missing_feed_message(feed_item):
    if feed_item == 'hay':
        return 'Нет сена. Его можно купить в лавке.'
    if feed_item == 'wheat':
        return 'Нет пшеницы. Вырасти её на поле.'
    name = ITEMS.get(feed_item, {}).get('name', feed_item)
    return f'Нет корма: {name.lower()}.'




def owned_livestock(state, *, account=None):
    """Возвращает домашних животных текущего игрока на поверхности.

    Для сетевых сессий используется явный account / player.account и поле
    owner_account. В одиночном режиме сохраняется прежняя привязка через
    owner_net_id (у локального игрока обычно None).
    """
    player = state['player']
    if account is None:
        account = getattr(player, 'account', None)

    if account is not None:
        return [
            entity for entity in state['world'].entities
            if entity.kind == 'livestock'
            and getattr(entity, 'owner_account', None) == account
        ]

    player_id = getattr(player, 'net_id', None)
    return [
        entity for entity in state['world'].entities
        if entity.kind == 'livestock'
        and getattr(entity, 'owner_net_id', None) == player_id
    ]


def _player_village(world, player):
    """Возвращает прямоугольник деревни, в которой находится игрок."""
    for village in world.villages:
        _cx, _cy, x0, y0, x1, y1 = village
        if x0 <= player.x <= x1 and y0 <= player.y <= y1:
            return x0, y0, x1, y1
    return None


def _free_animal_tile(world, player, village, other_players=()):
    """Выбирает свободную траву и не размещает животное на другом игроке."""
    x0, y0, x1, y1 = village
    occupied = {(entity.x, entity.y) for entity in world.entities}
    occupied.add((player.x, player.y))
    occupied.update((other.x, other.y) for other in other_players)
    animals = [entity for entity in world.entities if entity.kind == 'livestock']
    village_fields = {
        tuple(pos)
        for settlement in getattr(world, 'settlements', ())
        for pos in getattr(settlement, 'farm_plots', ())
    }

    # Сначала ищем место в самой деревне, затем — неподалёку от её границ.
    regions = [
        (max(x0, 0), max(y0, 0), min(x1, world.w - 1), min(y1, world.h - 1)),
        (max(0, player.x - 8), max(0, player.y - 8),
         min(world.w - 1, player.x + 8), min(world.h - 1, player.y + 8)),
    ]

    for min_player_distance, min_animal_distance in ((3, 2), (2, 1)):
        candidates = []
        visited = set()
        for rx0, ry0, rx1, ry1 in regions:
            for y in range(ry0, ry1 + 1):
                for x in range(rx0, rx1 + 1):
                    pos = (x, y)
                    if pos in visited:
                        continue
                    visited.add(pos)
                    if pos in occupied or world.grid[y][x] != GRASS:
                        continue
                    if pos in getattr(world, 'crops', {}):
                        continue
                    if pos in village_fields:
                        continue
                    player_distance = max(abs(x - player.x), abs(y - player.y))
                    if player_distance < min_player_distance:
                        continue
                    animal_distance = min(
                        (max(abs(x - animal.x), abs(y - animal.y)) for animal in animals),
                        default=99,
                    )
                    if animal_distance < min_animal_distance:
                        continue
                    manhattan = abs(x - player.x) + abs(y - player.y)
                    candidates.append((player_distance, -animal_distance,
                                       manhattan, y, x))
        if candidates:
            _distance, _spacing, _manhattan, y, x = min(candidates)
            return x, y

    return None


def buy_livestock(state, livestock_id, *, other_players=(), account=None):
    """Покупает животное и размещает его на свободной клетке в деревне."""
    player = state['player']
    world = state['world']
    if state['current'] is not world:
        return 'Животных можно покупать только на поверхности.'
    cfg = LIVESTOCK.get(livestock_id)
    if cfg is None:
        return 'Неизвестный вид животного.'
    # Keep the quota lookup and new animal ownership on the same account.
    # In single-player mode, owned_livestock retains the owner_net_id fallback.
    owner_account = account
    if owner_account is None:
        owner_account = getattr(player, 'account', None)
    animals = owned_livestock(state, account=owner_account)
    if len(animals) >= MAX_LIVESTOCK:
        return f'На ферме уже максимум животных: {MAX_LIVESTOCK}.'
    village = _player_village(world, player)
    if village is None:
        return 'Покупать животных можно только в деревне.'
    position = _free_animal_tile(world, player, village, other_players)
    if position is None:
        return 'Рядом нет свободного места для животного.'
    if player.gold < cfg['price']:
        return f'Не хватает золота: нужно {cfg["price"]}.'

    player.gold -= cfg['price']
    animal = spawn(*position, cfg['char'])
    animal.kind = 'livestock'
    animal.owner = 'player'
    animal.owner_name = owner_account or 'Ты'
    if owner_account is not None:
        animal.owner_account = owner_account
    animal.home = position
    animal.livestock_type = livestock_id
    animal.fed = False
    animal.product_progress = 0
    animal.product_ready = False
    world.entities.append(animal)
    return f'Куплено: {cfg["name"].lower()}. Животное поселилось на свободном месте и будет гулять неподалёку.'


def feed_livestock(state, animal):
    """Кормит одно животное его видовым кормом и запускает цикл продукции."""
    if animal not in state['world'].entities or animal.kind != 'livestock':
        return 'Это животное не принадлежит твоей ферме.'
    if animal.product_ready:
        return 'Сначала забери готовую продукцию.'
    if animal.fed:
        return 'Животное уже накормлено.'
    feed_item = _feed_item_id(animal)
    if not state['player'].inventory.remove(feed_item, 1):
        return _missing_feed_message(feed_item)
    animal.fed = True
    animal.product_progress = 0
    cfg = LIVESTOCK[animal.livestock_type]
    return f'{cfg["name"]} накормлена. Продукция будет готова через {cfg["product_ticks"]} тиков.'


def feed_all_livestock(state, *, account=None):
    """Кормит каждое доступное животное его собственным видом корма."""
    animals = [animal for animal in owned_livestock(state, account=account)
               if not animal.fed and not animal.product_ready]
    fed = 0
    missing = set()
    for animal in animals:
        feed_item = _feed_item_id(animal)
        if not state['player'].inventory.remove(feed_item, 1):
            missing.add(feed_item)
            continue
        animal.fed = True
        animal.product_progress = 0
        fed += 1
    if not animals:
        return 'Нет голодных животных.'
    if fed:
        if missing:
            names = ', '.join(
                ITEMS.get(item, {}).get('name', item).lower()
                for item in sorted(missing)
            )
            return f'Накормлено животных: {fed}. Не хватает корма: {names}.'
        return f'Накормлено животных: {fed}.'
    if len(missing) == 1:
        return _missing_feed_message(next(iter(missing)))
    names = ', '.join(
        ITEMS.get(item, {}).get('name', item).lower()
        for item in sorted(missing)
    )
    return f'Не хватает корма: {names}.'


def collect_livestock(state, animal):
    """Забирает готовую продукцию у одного животного."""
    if animal not in state['world'].entities or animal.kind != 'livestock':
        return 'Это животное не принадлежит твоей ферме.'
    if not animal.product_ready:
        cfg = LIVESTOCK[animal.livestock_type]
        if animal.fed:
            remaining = max(0, cfg['product_ticks'] - animal.product_progress)
            return f'Продукция ещё готовится: осталось {remaining} тиков.'
        feed_name = ITEMS.get(_feed_item_id(animal), {}).get('name', 'корм').lower()
        return f'Животное голодно. Сначала покорми его: {feed_name}.'
    cfg = LIVESTOCK[animal.livestock_type]
    amount = RNG.randint(*cfg['yield_range'])
    state['player'].inventory.add(cfg['product'], amount)
    animal.product_ready = False
    animal.fed = False
    animal.product_progress = 0
    return f'Получено: {ITEMS[cfg["product"]]["name"].lower()} x{amount}.'


def collect_all_livestock(state, *, account=None):
    """Собирает продукцию у всех животных, у которых она созрела."""
    ready = [animal for animal in owned_livestock(state, account=account)
             if animal.product_ready]
    if not ready:
        return 'Пока нет готовой продукции.'
    totals = {}
    for animal in ready:
        cfg = LIVESTOCK[animal.livestock_type]
        amount = RNG.randint(*cfg['yield_range'])
        state['player'].inventory.add(cfg['product'], amount)
        totals[cfg['product']] = totals.get(cfg['product'], 0) + amount
        animal.product_ready = False
        animal.fed = False
        animal.product_progress = 0
    summary = ', '.join(
        f'{ITEMS[item_id]["name"].lower()} x{amount}'
        for item_id, amount in totals.items())
    return 'Собрано: ' + summary + '.'


def advance_livestock(state):
    """Продвигает производство на один игровой тик у всего скота мира.

    В сетевом режиме один общий world_tick должен продвигать и животных
    остальных игроков, а не только животных персонажа, запустившего тик.
    """
    for animal in (e for e in state['world'].entities if e.kind == 'livestock'):
        if not animal.fed or animal.product_ready:
            continue
        cfg = LIVESTOCK[animal.livestock_type]
        animal.product_progress += 1
        if animal.product_progress >= cfg['product_ticks']:
            animal.product_progress = cfg['product_ticks']
            animal.product_ready = True
            animal.fed = False
            message = (
                f'{cfg["name"]}: продукция готова ({ITEMS[cfg["product"]]["name"].lower()}). '
                'Нажми m, чтобы забрать её.'
            )
            owner = getattr(animal, 'owner_account', None)
            if owner:
                state.setdefault('_livestock_notifications', []).append((owner, message))
            else:
                state['log'].append(message)


def livestock_status(animal):
    """Короткое описание состояния для окна фермы."""
    cfg = LIVESTOCK[animal.livestock_type]
    if animal.product_ready:
        return f'Готово: {ITEMS[cfg["product"]]["name"]}'
    if animal.fed:
        return f'Производство: {animal.product_progress}/{cfg["product_ticks"]}'
    feed_name = ITEMS.get(_feed_item_id(animal), {}).get('name', 'корм')
    return f'Голодное — требуется: {feed_name.lower()}'
