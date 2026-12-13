from app import db
from app.models import Currency, Streamer
from app.utils.socials import normalize_social_handle
from app.utils.themes import normalize_theme_payload
from app.utils.uploads import remove_uploaded_image

SOCIAL_FIELDS = ["twitch", "telegram", "youtube", "discord", "vk", "tiktok"]


def update_streamer_profile(streamer, bio=None, socials=None, currency_name=None, currency_symbol=None):
    if bio is not None:
        streamer.bio = str(bio).strip()[:2000]

    if socials is not None:
        new_socials = dict(streamer.socials_json or {})
        for field in SOCIAL_FIELDS:
            if field in socials:
                normalized = normalize_social_handle(field, socials.get(field) or "")[:100]
                new_socials[field] = normalized if normalized else None
        streamer.socials_json = new_socials

    if currency_name is not None or currency_symbol is not None:
        clean_name = None
        if currency_name is not None:
            clean_name = str(currency_name).strip()[:100]
            if not clean_name:
                raise ValueError("Название валюты обязательно")
        clean_symbol = None
        if currency_symbol is not None:
            clean_symbol = str(currency_symbol).strip()[:20]
            if not clean_symbol:
                raise ValueError("Символ валюты обязателен")

        currency = Currency.query.filter_by(streamer_id=streamer.id).first()
        if currency is None:
            currency = Currency(
                streamer_id=streamer.id,
                name=clean_name or "Монеты",
                symbol=clean_symbol or "🪙",
            )
            db.session.add(currency)
        else:
            if clean_name is not None:
                currency.name = clean_name
            if clean_symbol is not None:
                currency.symbol = clean_symbol

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return streamer


def update_streamer_appearance(
    streamer,
    preset=None,
    accent_color=None,
    slots_skin=None,
    new_avatar_url=None,
    reset_avatar=False,
    new_banner_url=None,
    remove_banner=False,
):
    if preset is not None or accent_color is not None or slots_skin is not None:
        current = dict(streamer.theme_json or {})
        streamer.theme_json = normalize_theme_payload(
            preset if preset is not None else current.get("preset"),
            accent_color if accent_color is not None else current.get("accent"),
            slots_skin if slots_skin is not None else current.get("slots_skin"),
        )

    files_to_remove = []

    if reset_avatar:
        if streamer.custom_avatar_url:
            files_to_remove.append(streamer.custom_avatar_url)
        streamer.custom_avatar_url = None
    elif new_avatar_url:
        old_url = streamer.custom_avatar_url
        streamer.custom_avatar_url = new_avatar_url
        if old_url and old_url != new_avatar_url:
            files_to_remove.append(old_url)

    if remove_banner:
        if streamer.banner_url:
            files_to_remove.append(streamer.banner_url)
        streamer.banner_url = None
    elif new_banner_url:
        old_banner = streamer.banner_url
        streamer.banner_url = new_banner_url
        if old_banner and old_banner != new_banner_url:
            files_to_remove.append(old_banner)

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    for old_file in files_to_remove:
        remove_uploaded_image(old_file)
    return streamer
