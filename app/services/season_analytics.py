"""Owner-only season aggregates. Never expose viewer identities or receipt contents."""
from datetime import datetime

from sqlalchemy import distinct, func

from app import db
from app.models import SeasonVisit, Transaction, TreeOffer, TreeParticipant, Wallet
from app.services.winter import now, phase
from app.utils.time import ensure_utc


def _day(column, *, aware=False):
    if db.session.get_bind().dialect.name == "sqlite":
        # Avoid rounding fractional seconds up into the next day.
        return func.substr(column, 1, 10)
    return func.date(func.timezone("UTC", column) if aware else column)


def _ledger(channel, start, end):
    return (db.session.query(Transaction).join(Wallet, Wallet.id == Transaction.wallet_id)
            .filter(Wallet.streamer_id == channel.id, Transaction.created_at >= ensure_utc(start),
                    Transaction.created_at < ensure_utc(end)))


def _summary(query, start, end):
    amount = Transaction.amount
    purchase = Transaction.tx_type == "tree_purchase"
    credits, debits, n_in, n_out, cases, toys, orders, buyers = query.with_entities(
        func.sum(amount).filter(amount > 0), func.sum(amount).filter(amount < 0),
        func.count().filter(amount > 0), func.count().filter(amount < 0),
        func.sum(amount).filter(Transaction.tx_type == "case_open", amount < 0),
        func.sum(amount).filter(purchase), func.count().filter(purchase),
        func.count(distinct(Wallet.user_id)).filter(purchase)).one()
    credits, debits = int(credits or 0), -int(debits or 0)
    # Compare non-game Twitch credits per recipient, not individual reward events.
    per_viewer = (query.filter(Transaction.tx_type == "twitch_redeem", amount > 0)
                  .with_entities(func.sum(amount).label("credits"))
                  .group_by(Wallet.user_id).subquery())
    ranked = db.select(per_viewer.c.credits,
                       func.row_number().over(order_by=per_viewer.c.credits).label("pos"),
                       func.count().over().label("total")).subquery()
    middle = db.session.scalars(db.select(ranked.c.credits).where(
        2 * ranked.c.pos >= ranked.c.total, 2 * ranked.c.pos <= ranked.c.total + 2)).all()
    median = round(sum(map(int, middle)) / len(middle), 2) if middle else None
    return dict(starts_at=start.isoformat() + "Z", ends_at=end.isoformat() + "Z",
                median_twitch_credit_per_recipient=median,
                credits=credits, debits=debits, avg_credit=round(credits / n_in, 2) if n_in else None,
                avg_debit=round(debits / n_out, 2) if n_out else None, case_spend=-int(cases or 0),
                toy_spend=-int(toys or 0), purchases=orders, buyers=buyers)


def analytics(channel, season):
    start = season.starts_at
    end = max(start, min(season.ends_at, now()))
    prior = start - (end - start) if end - start <= start - datetime.min else None
    ledger = _ledger(channel, start, end)
    sales = ledger.filter(Transaction.tx_type == "tree_purchase")
    participants = TreeParticipant.query.filter_by(season_id=season.id)
    count = participants.count()
    converted = (sales.join(TreeParticipant, (TreeParticipant.user_id == Wallet.user_id)
                           & (TreeParticipant.season_id == season.id))
                 .with_entities(func.count(distinct(Wallet.user_id))).scalar())

    visits = SeasonVisit.query.filter_by(season_id=season.id)
    by_user = (visits.with_entities(func.count().label("days")).group_by(SeasonVisit.user_id).subquery())
    visitors, returning = db.session.query(func.count(), func.count().filter(by_user.c.days > 1)).select_from(by_user).one()
    daily = {}

    def activity(day):
        key = str(day)
        return daily.setdefault(key, dict(day=key, visitors=0, participants=0, purchases=0, buyers=0, toy_spend=0))

    for day, n in visits.with_entities(SeasonVisit.day, func.count()).group_by(SeasonVisit.day):
        activity(day)["visitors"] = n
    joined = _day(TreeParticipant.created_at)
    # Imported participants without an original timestamp still count in the overall total.
    for day, n in (participants.filter(TreeParticipant.created_at >= start, TreeParticipant.created_at < end)
                   .with_entities(joined, func.count()).group_by(joined)):
        activity(day)["participants"] = n
    bought = _day(Transaction.created_at, aware=True)
    for day, n, coins, buyers in sales.with_entities(
            bought, func.count(), func.sum(Transaction.amount), func.count(distinct(Wallet.user_id))).group_by(bought):
        activity(day).update(purchases=n, buyers=buyers, toy_spend=-int(coins))

    ranking = (sales.join(TreeOffer, TreeOffer.id == Transaction.metadata_json["offer_id"].as_integer())
               .filter(TreeOffer.streamer_id == channel.id)
               .with_entities(TreeOffer.design, func.count(), func.sum(Transaction.amount))
               .group_by(TreeOffer.design).order_by(func.count().desc(), TreeOffer.design).limit(10))
    return dict(season_id=season.id, status=phase(season), participants=count,
                visitors=visitors, returning_visitors=returning, participant_buyers=converted,
                conversion_pct=round(100 * converted / count, 2) if count else None,
                current=_summary(ledger, start, end),
                previous=_summary(_ledger(channel, prior, start), prior, start) if prior else None,
                daily=[daily[key] for key in sorted(daily)],
                top_designs=[dict(design=d, units=n, coins=-int(coins)) for d, n, coins in ranking])
