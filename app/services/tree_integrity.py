"""Read-only integrity plan and explicit, transaction-local seasonal recovery."""
from collections import defaultdict, deque

from app import db
from app.models import PilotBadge, TreeBranch, TreeItem, TreeParticipant, TreePlacement
from app.services.tree_rewards import grant_souvenirs
from app.services.winter import LIMIT, SLOTS, phase, tree_count, tree_slots


def inspect_tree(season):
    issues, repairs = [], []
    active = phase(season) in ("active", "paused")
    people = {p.id: p for p in TreeParticipant.query.filter_by(season_id=season.id)
              .order_by(TreeParticipant.id)}
    users = {p.user_id for p in people.values()}
    branches = {b.participant_id: b for b in TreeBranch.query.filter_by(season_id=season.id)
                .order_by(TreeBranch.id)}
    slots = [(n, key) for n in range(1, tree_count(season.capacity) + 1)
             for key in tree_slots(season.capacity, n)]
    used = {(b.tree_number, b.slot_id) for b in branches.values()}
    free = deque(pos for pos in slots if pos not in used)
    valid = set(slots)
    rows = defaultdict(list)
    for row, item in (db.session.query(TreePlacement, TreeItem)
                      .join(TreeParticipant, TreeParticipant.id == TreePlacement.participant_id)
                      .outerjoin(TreeItem, TreeItem.id == TreePlacement.item_id)
                      .filter(TreeParticipant.season_id == season.id).order_by(TreePlacement.id)):
        rows[row.participant_id].append((row, item))

    design = f"souvenir_{season.id}"
    threshold = next((g["threshold"] for g in season.goals if g["reward"] == "souvenir"), None)
    earned = threshold is not None and len(people) >= threshold
    owned = {}
    for item in (TreeItem.query.filter(TreeItem.streamer_id == season.streamer_id,
                 db.or_(TreeItem.design.in_(["red", design]),
                        db.and_(TreeItem.source == "reward", TreeItem.season_id == season.id)))
                 .order_by(TreeItem.id)):
        owned[item.user_id, item.design] = item
        if item.design != "red" and (item.design != design or item.source != "reward"
                                    or item.season_id != season.id or not earned or item.user_id not in users):
            issues.append(dict(code="unexpected_reward", item_id=item.id))
    for badge in PilotBadge.query.filter_by(season_id=season.id).order_by(PilotBadge.rank):
        if badge.user_id not in users:
            issues.append(dict(code="badge_without_participant", rank=badge.rank))
    for pid, branch in branches.items():
        if pid not in people:
            issues.append(dict(code="orphan_branch", branch_id=branch.id))

    for pid, person in people.items():
        context = dict(participant_id=pid, revision=person.revision)
        if earned and (person.user_id, design) not in owned:
            issues.append(dict(code="missing_reward", **context))
            repairs.append(dict(code="grant_souvenir", **context))

        placements = rows[pid]
        safe = len(placements) <= LIMIT
        if not safe:
            issues.append(dict(code="placement_limit", **context))
        positions = {row.slot_id for row, _ in placements}
        spare = deque(key for key in SLOTS if key not in positions)
        for row, item in placements:
            if not item or item.streamer_id != season.streamer_id or item.user_id != person.user_id:
                issues.append(dict(code="invalid_ownership", placement_id=row.id, **context))
                safe = False
            if row.slot_id not in SLOTS:
                issues.append(dict(code="invalid_personal_slot", placement_id=row.id, **context))
        if person.free_claimed and (person.user_id, "red") not in owned:
            issues.append(dict(code="missing_free_item", **context))
            if safe:
                repairs.append(dict(code="grant_free_item", **context))
        if safe and active:
            for row, _ in placements:
                if row.slot_id not in SLOTS:
                    repairs.append(dict(code="move_placement", placement_id=row.id,
                                        slot_id=spare.popleft(), **context))

        branch = branches.get(pid)
        if person.hidden:
            if branch:
                issues.append(dict(code="hidden_branch", branch_id=branch.id, **context))
                if active:
                    repairs.append(dict(code="remove_hidden_branch", branch_id=branch.id, **context))
            continue
        if branch:
            if branch.placement_id not in {r.id for r, _ in placements}:
                issues.append(dict(code="invalid_main", branch_id=branch.id, **context))
                continue
            if (branch.tree_number, branch.slot_id) in valid:
                continue
            issues.append(dict(code="invalid_public_slot", branch_id=branch.id, **context))
        elif placements:
            issues.append(dict(code="missing_branch", **context))
        else:
            # Removing the final item deliberately leaves the participant and badge.
            continue
        if active and safe and free:
            n, key = free.popleft()
            repairs.append(dict(code="move_branch" if branch else "restore_branch",
                                placement_id=branch.placement_id if branch else placements[0][0].id,
                                tree_number=n, slot_id=key, **context))
    return dict(issues=issues, repairs=repairs)


def apply_repairs(season, repairs):
    """Caller holds channel and season locks and commits the audit with these writes."""
    if repairs != inspect_tree(season)["repairs"]:
        raise ValueError("План восстановления устарел.")
    changed = set()
    rewards = 0
    for step in repairs:
        code, pid = step["code"], step["participant_id"]
        if code == "grant_souvenir":
            rewards += 1
            continue
        if code == "grant_free_item":
            person = db.session.get(TreeParticipant, pid)
            db.session.add(TreeItem(streamer_id=season.streamer_id, user_id=person.user_id,
                                    design="red", title="Рубин", source="free", season_id=season.id))
            continue
        changed.add(pid)
        if code == "move_placement":
            db.session.get(TreePlacement, step["placement_id"]).slot_id = step["slot_id"]
        elif code == "remove_hidden_branch":
            db.session.delete(db.session.get(TreeBranch, step["branch_id"]))
        else:
            if code == "restore_branch":
                branch = TreeBranch(season_id=season.id, participant_id=pid, placement_id=step["placement_id"])
                db.session.add(branch)
            else:
                branch = TreeBranch.query.filter_by(season_id=season.id, participant_id=pid).one()
            branch.tree_number, branch.slot_id = step["tree_number"], step["slot_id"]
    if rewards and grant_souvenirs(season) != rewards:
        raise ValueError("Количество наград изменилось.")
    if changed:
        for pid in changed:
            db.session.get(TreeParticipant, pid).revision += 1
        season.version += 1
    db.session.flush()
