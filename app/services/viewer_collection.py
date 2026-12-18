"""Personal channel inventory, including archived placements and participation."""
from app import db
from app.models import (PilotBadge, Season, Streamer, TreeBranch, TreeItem,
                        TreeParticipant, TreePlacement, User)
from app.services.tree_rewards import new_year
from app.services.winter import phase


def viewer_collection(user_id):
    inventory = (TreeItem.query.filter_by(user_id=user_id)
                 .order_by(TreeItem.acquired_at.desc(), TreeItem.id.desc()).all())
    # A season purchase does not require joining the tree. Conversely, removing
    # every placement does not invalidate a participant badge.
    acquisitions = {(i.season_id, i.streamer_id) for i in inventory if i.season_id is not None}
    joined = db.select(TreeParticipant.season_id).where(TreeParticipant.user_id == user_id)
    activity = (db.session.query(Season, TreeParticipant, PilotBadge)
                .outerjoin(TreeParticipant, db.and_(TreeParticipant.season_id == Season.id,
                                                     TreeParticipant.user_id == user_id))
                .outerjoin(PilotBadge, db.and_(PilotBadge.season_id == Season.id,
                                               PilotBadge.user_id == user_id))
                .filter(db.or_(Season.id.in_(joined),
                               db.tuple_(Season.id, Season.streamer_id).in_(acquisitions)))
                .order_by(Season.starts_at.desc(), Season.id.desc()).all())
    ids = {i.streamer_id for i in inventory} | {s.streamer_id for s, _, _ in activity}
    owners = (db.session.query(Streamer.id, Streamer.slug, Streamer.is_active,
                               User.display_name, User.username)
              .join(User, User.id == Streamer.user_id).filter(Streamer.id.in_(ids))
              .order_by(Streamer.slug))
    channels = {sid: dict(slug=slug, active=active, display_name=name or login)
                for sid, slug, active, name, login in owners}
    items = {i.id: dict(item_id=i.id, channel=channels[i.streamer_id]["slug"],
                        design=i.design, title=i.title, source=i.source,
                        acquired_at=i.acquired_at.isoformat() + "Z",
                        season_id=i.season_id, placements=[]) for i in inventory}
    seasons, badges = [], []
    for season, person, pilot in activity:
        ref = dict(channel=channels[season.streamer_id]["slug"], season_id=season.id)
        seasons.append(dict(**ref, status=phase(season), starts_at=season.starts_at.isoformat() + "Z",
                            ends_at=season.ends_at.isoformat() + "Z"))
        if person:
            badges.append(dict(**ref, code="participant", title=f"Встречаем {new_year(season)}",
                               acquired_at=person.created_at.isoformat() + "Z"))
            if pilot:
                badges.append(dict(**ref, code="first_tester", title="Первый тестировщик",
                                   rank=pilot.rank, acquired_at=pilot.created_at.isoformat() + "Z"))

    rows = (db.session.query(TreePlacement, TreeParticipant, TreeBranch)
            .select_from(TreeParticipant)
            .join(TreePlacement, TreePlacement.participant_id == TreeParticipant.id)
            .outerjoin(TreeBranch, TreeBranch.placement_id == TreePlacement.id)
            .join(Season, Season.id == TreeParticipant.season_id)
            .join(TreeItem, TreeItem.id == TreePlacement.item_id)
            .filter(TreeParticipant.user_id == user_id, TreeItem.user_id == user_id,
                    TreeItem.streamer_id == Season.streamer_id)
            .order_by(Season.starts_at.desc(), TreePlacement.id.desc()))
    for placement, person, branch in rows:
        # A concurrent purchase can appear after the initial inventory snapshot.
        if placement.item_id not in items:
            continue
        public = branch and not person.hidden
        items[placement.item_id]["placements"].append(dict(
            season_id=person.season_id, slot_id=placement.slot_id, hidden=person.hidden,
            public_tree_number=branch.tree_number if public else None,
            public_slot_id=branch.slot_id if public else None))
    return dict(channels=list(channels.values()), seasons=seasons,
                items=list(items.values()), badges=badges)
