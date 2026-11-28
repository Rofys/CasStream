from app import db
from app.utils.socials import normalize_social_handle
from app.models import Streamer, Currency


SOCIAL_FIELDS = ["twitch", "telegram", "youtube", "discord", "vk", "tiktok"]


def update_streamer_profile(streamer, bio=None, socials=None, currency_name=None, currency_symbol=None):
    if bio is not None:
        streamer.bio = bio

    if socials is not None:
        new_socials = dict(streamer.socials_json or {})
        for field in SOCIAL_FIELDS:
            if field in socials:
                normalized = normalize_social_handle(field, socials.get(field) or "")
                new_socials[field] = normalized if normalized else None
        streamer.socials_json = new_socials

    if currency_name is not None or currency_symbol is not None:
        currency = Currency.query.filter_by(streamer_id=streamer.id).first()
        if currency is None:
            currency = Currency(
                streamer_id=streamer.id,
                name=currency_name or "Монеты",
                symbol=currency_symbol or "🪙",
            )
            db.session.add(currency)
        else:
            if currency_name is not None:
                currency.name = currency_name
            if currency_symbol is not None:
                currency.symbol = currency_symbol

    db.session.commit()
    return streamer
