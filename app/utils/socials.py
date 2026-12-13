import re
from urllib.parse import quote

PLATFORM_DOMAINS = {
    "twitch": ["twitch.tv"],
    "telegram": ["t.me", "telegram.me", "telegram.org"],
    "youtube": ["youtube.com", "youtu.be", "youtube-nocookie.com"],
    "discord": ["discord.gg", "discord.com", "discordapp.com"],
    "vk": ["vk.com", "vk.ru"],
    "tiktok": ["tiktok.com"],
}

PATH_PREFIXES = ["invite", "c", "channel", "user", "users", "@"]


def normalize_social_handle(platform: str, raw_value: str) -> str:
    if raw_value is None:
        return ""
    value = str(raw_value).strip()
    if not value:
        return ""

    value = value.split("?", 1)[0].split("#", 1)[0]
    value = re.sub(r"^https?://", "", value, flags=re.IGNORECASE)
    value = re.sub(r"^www\.", "", value, flags=re.IGNORECASE)

    domains = PLATFORM_DOMAINS.get(platform, [])
    for domain in domains:
        value = re.sub(rf"^{re.escape(domain)}(?:/|$)", "", value, flags=re.IGNORECASE, count=1)

    # remove common path prefixes
    for prefix in PATH_PREFIXES:
        value = re.sub(rf"^{re.escape(prefix)}/", "", value, flags=re.IGNORECASE)

    # if there is still a path, take the last non-empty segment
    segments = [segment for segment in value.split("/") if segment]
    if segments:
        value = segments[-1]

    value = value.lstrip("@").strip("/").strip()
    return value


def build_social_url(platform: str, handle: str) -> str:
    clean = normalize_social_handle(platform, handle)
    if not clean:
        return ""
    safe_handle = quote(clean, safe="._-")
    urls = {
        "twitch": f"https://twitch.tv/{safe_handle}",
        "telegram": f"https://t.me/{safe_handle}",
        "youtube": f"https://youtube.com/@{safe_handle}",
        "discord": f"https://discord.gg/{safe_handle}",
        "vk": f"https://vk.com/{safe_handle}",
        "tiktok": f"https://www.tiktok.com/@{safe_handle}",
    }
    return urls.get(platform, "")
