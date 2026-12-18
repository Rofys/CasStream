"""Season state and mutations. The caller holds the season write lock until commit."""
from app import db
from app.models import Season, TreeBranch, TreeItem, TreeOffer, TreeParticipant, TreePlacement
from app.services.tree_rewards import grant_souvenirs, track_reward
from app.utils.time import utcnow

POINTS = (
    (46, 21), (59, 27), (34, 33), (50, 38), (66, 42), (25, 46), (41, 49),
    (57, 53), (75, 55), (32, 59), (48, 63), (65, 65), (19, 68), (35, 72),
    (53, 75), (76, 77), (22, 83), (40, 85), (61, 86), (83, 85),
)
SLOTS = {f"a{i}": dict(slot_id=f"a{i}", x=x / 100, y=y / 100)
         for i, (x, y) in enumerate(POINTS, 1)}
LIMIT = 5
MAX_CAPACITY = 2000


class WinterError(Exception):
    def __init__(self, status, code, error, **extra):
        self.status = status
        self.body = dict(code=code, error=error, **extra)


def require(condition):
    if not condition:
        raise WinterError(422, "validation_error", "Проверьте поля запроса.")


def number(value):
    return type(value) is int and 0 <= value <= 2147483647


def now():
    return utcnow().replace(tzinfo=None)


def current_season(streamer_id):
    seasons = Season.query.filter_by(streamer_id=streamer_id, enabled=True)
    return (seasons.filter(Season.ends_at > now()).order_by(Season.starts_at).first()
            or seasons.order_by(Season.ends_at.desc()).first())


def phase(season):
    stamp = now()
    if not season.enabled or stamp >= season.ends_at:
        return "closed"
    if stamp < season.starts_at:
        return "scheduled"
    return "paused" if season.paused else "active"


def version(season, status):
    return season.version + {"scheduled": 0, "active": 1, "paused": 1, "closed": 2}[status]


def placements(person):
    return TreePlacement.query.filter_by(participant_id=person.id).order_by(TreePlacement.id).all()


def branch_for(person):
    return TreeBranch.query.filter_by(participant_id=person.id).first()


def me(season, user, person, status, purchases_enabled):
    items = TreeItem.query.filter_by(streamer_id=season.streamer_id, user_id=user.id).order_by(TreeItem.id).all()
    rows = placements(person) if person else []
    branch = branch_for(person) if person else None
    free = not person or not person.free_claimed
    actions = []
    if status == "active" and not (person and person.hidden):
        room = branch or TreeBranch.query.filter_by(season_id=season.id).count() < season.capacity
        spare = len(items) > len(rows)
        if season.placements_enabled and room and len(rows) < LIMIT and (free or spare):
            actions.append("place")
        if season.placements_enabled and rows:
            actions.extend(["move", "remove", "set_main"])
            if spare:
                actions.append("replace")
        available = TreeOffer.query.filter(
            TreeOffer.streamer_id == season.streamer_id, TreeOffer.enabled.is_(True),
            db.or_(TreeOffer.season_id.is_(None), TreeOffer.season_id == season.id),
            TreeOffer.design.notin_([i.design for i in items] + ["red"]),
            ~TreeOffer.design.startswith("souvenir"))
        if purchases_enabled and available.first():
            actions.append("buy")
    return dict(revision=person.revision if person else 0, participant_id=person.id if person else None,
                hidden=bool(person and person.hidden),
                limit=LIMIT, free_available=free, main_placement_id=branch.placement_id if branch else None,
                public_tree_number=branch.tree_number if branch else None,
                public_slot_id=branch.slot_id if branch else None,
                placements=[dict(id=r.id, item_id=r.item_id, slot_id=r.slot_id) for r in rows],
                items=[dict(item_id=i.id, design=i.design, title=i.title) for i in items],
                actions=actions, achievements=["participant"] if person else [])


def check_slot(slot, occupied, scope):
    require(isinstance(slot, str) and slot in SLOTS)
    if slot in occupied:
        suggestion = next((key for key in SLOTS if key not in occupied), None)
        if not suggestion:
            raise WinterError(409, "tree_full", "На общей ёлке нет мест.")
        raise WinterError(409, "slot_taken", "Место уже занято.", scope=scope, suggested_slot_id=suggestion)


def tree_count(capacity):
    return (capacity + len(SLOTS) - 1) // len(SLOTS)


def tree_slots(capacity, tree_number):
    size = capacity - (tree_number - 1) * len(SLOTS)
    return list(SLOTS)[:max(0, size)]


def tree_summary(capacity, counts):
    return [dict(tree_number=n, capacity=len(tree_slots(capacity, n)), occupied=counts.get(n, 0))
            for n in range(1, tree_count(capacity) + 1)]


def occupancy(season_id):
    return (db.session.query(TreeBranch.tree_number, db.func.count().label("occupied"))
            .filter_by(season_id=season_id).group_by(TreeBranch.tree_number))


def resize(season, capacity):
    require(number(capacity) and 1 <= capacity <= MAX_CAPACITY)
    if capacity < season.capacity:
        last = tree_count(capacity)
        allowed = tree_slots(capacity, last)
        blocked = (TreeBranch.query.filter(TreeBranch.season_id == season.id,
                   db.or_(TreeBranch.tree_number > last,
                          db.and_(TreeBranch.tree_number == last, TreeBranch.slot_id.notin_(allowed))))
                   .order_by(TreeBranch.tree_number.desc()).first())
        if blocked:
            raise WinterError(409, "capacity_in_use", "На удаляемых ветках есть игрушки.",
                              tree_number=blocked.tree_number, slot_id=blocked.slot_id)
    season.capacity = capacity


def public_slot(season, data, person, current_tree=1):
    """Choose a public location under the season lock, never moving an explicit choice silently."""
    slot = data["public_slot_id"]
    selected = data.get("public_tree_number", current_tree)
    require(number(selected) and 1 <= selected <= tree_count(season.capacity))
    keys = tree_slots(season.capacity, selected)
    require(slot is None or (isinstance(slot, str) and slot in keys))
    others = TreeBranch.query.filter(TreeBranch.season_id == season.id,
                                      TreeBranch.participant_id != person.id)

    def available(n, slots):
        taken = {key for key, in others.filter_by(tree_number=n).with_entities(TreeBranch.slot_id)}
        return [key for key in slots if key not in taken]

    free = available(selected, keys)
    if slot in free:
        return selected, slot
    suggested = selected
    if not free:
        counts = dict(occupancy(season.id).filter(TreeBranch.participant_id != person.id).all())
        for tree in tree_summary(season.capacity, counts):
            if tree["occupied"] < tree["capacity"]:
                suggested = tree["tree_number"]
                free = available(suggested, tree_slots(season.capacity, suggested))
                break
    if not free:
        raise WinterError(409, "tree_full", "На всех ёлках закончились места.")
    if slot is None:
        return suggested, free[0]
    raise WinterError(409, "slot_taken", "Место уже занято.", scope="public",
                      suggested_tree_number=suggested, suggested_slot_id=free[0])


def resolve_item(season, person, key):
    owned = TreeItem.query.filter_by(streamer_id=season.streamer_id, user_id=person.user_id)
    if key is not None:
        require(number(key) and key > 0)
        item = owned.filter_by(id=key).first()
        if not item:
            raise WinterError(404, "not_found", "Предмет не найден.")
    else:
        if person.free_claimed:
            raise WinterError(409, "already_owned", "Бесплатный шар уже получен.")
        item = owned.filter_by(design="red").first()
        if not item:
            item = TreeItem(streamer_id=season.streamer_id, user_id=person.user_id,
                            design="red", title="Рубин", season_id=season.id, source="free")
            db.session.add(item)
            db.session.flush()
    if item.design == "red":
        person.free_claimed = True
    return item.id


def change(season, user, person, method, data, target, slug):
    revision = data.get("revision")
    require(number(revision))
    if person and person.hidden:
        raise WinterError(403, "placement_hidden", "Размещения скрыты модератором.")
    if revision != (person.revision if person else 0):
        raise WinterError(409, "revision_changed", "Обновите личную ёлку.")
    first_entry = person is None and method == "POST"
    if first_entry:
        person = TreeParticipant(season_id=season.id, user_id=user.id,
                                 nickname=user.display_name or user.username)
        db.session.add(person)
        db.session.flush()
    if not person:
        raise WinterError(404, "not_found", "Участник не найден.")
    rows = placements(person)
    branch = branch_for(person)
    fields = data.keys() - {"revision"}
    if method == "PUT":
        require({"placement_id"} <= fields <= {"placement_id", "public_slot_id", "public_tree_number"})
        require("public_tree_number" not in fields or "public_slot_id" in fields)
        target = data["placement_id"]
    if method != "POST":
        require(number(target) and target > 0)
        row = next((r for r in rows if r.id == target), None)
        if not row:
            raise WinterError(404, "not_found", "Размещение не найдено.")

    if method in ("POST", "PATCH"):
        if method == "POST":
            if branch:
                require(fields == {"slot_id", "item_id"})
            else:
                require(fields - {"public_tree_number"} == {"slot_id", "item_id", "public_slot_id"})
            if len(rows) >= LIMIT:
                raise WinterError(409, "placement_limit", "Можно разместить до пяти игрушек.")
            row = TreePlacement(participant_id=person.id)
        else:
            require(fields in ({"slot_id"}, {"item_id"}))
            require("item_id" not in fields or data["item_id"] is not None)
        if "slot_id" in fields:
            check_slot(data["slot_id"], {r.slot_id for r in rows if r != row}, "personal")
            row.slot_id = data["slot_id"]
        if "item_id" in fields:
            item_id = resolve_item(season, person, data["item_id"])
            if any(r.item_id == item_id and r != row for r in rows):
                raise WinterError(409, "item_placed", "Игрушка уже размещена.")
            row.item_id = item_id
        db.session.add(row)
        db.session.flush()
        if not branch:
            tree, slot = public_slot(season, data, person)
            db.session.add(TreeBranch(season_id=season.id, participant_id=person.id,
                                      tree_number=tree, slot_id=slot, placement_id=row.id))
            season.version += 1
        elif branch.placement_id == row.id and "item_id" in fields:
            season.version += 1
    elif method == "PUT":
        if "public_slot_id" in fields:
            branch.tree_number, branch.slot_id = public_slot(season, data, person, branch.tree_number)
        branch.placement_id = row.id
        season.version += 1
    else:
        if branch.placement_id == row.id:
            other = next((r for r in rows if r != row), None)
            if other:
                branch.placement_id = other.id
            else:
                db.session.delete(branch)
            db.session.flush()
            season.version += 1
        db.session.delete(row)
    person.revision += 1
    db.session.flush()
    if first_entry:
        with track_reward(slug):
            grant_souvenirs(season, person.id)
    return person
