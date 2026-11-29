import re

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

THEME_PRESETS = {
    "twitch_violet": {
        "label": "Twitch Неон",
        "accent": "#9146ff",
        "accent_secondary": "#5865f2",
        "bg_tint": "#1a1129",
        "slots_skin": "neon",
        "pattern": "/static/vendor/patterns/grid-dots.svg",
    },
    "cyber_crimson": {
        "label": "Кибер-Кримсон",
        "accent": "#ff2e63",
        "accent_secondary": "#ff7b54",
        "bg_tint": "#261018",
        "slots_skin": "cyber",
        "pattern": "/static/vendor/patterns/diagonal-mesh.svg",
    },
    "emerald_arcade": {
        "label": "Изумрудная Аркада",
        "accent": "#10b981",
        "accent_secondary": "#06b6d4",
        "bg_tint": "#0d221c",
        "slots_skin": "neon",
        "pattern": "/static/vendor/patterns/arcade-chevrons.svg",
    },
    "solar_gold": {
        "label": "Золотой Джекпот",
        "accent": "#f59e0b",
        "accent_secondary": "#ef4444",
        "bg_tint": "#24190b",
        "slots_skin": "gold",
        "pattern": "/static/vendor/patterns/diagonal-mesh.svg",
    },
    "ice_cyan": {
        "label": "Ледяной Неон",
        "accent": "#00d4ff",
        "accent_secondary": "#6366f1",
        "bg_tint": "#0c1d29",
        "slots_skin": "cyber",
        "pattern": "/static/vendor/patterns/grid-dots.svg",
    },
    "retro_indigo": {
        "label": "Ретро Индиго",
        "accent": "#6c5ce7",
        "accent_secondary": "#dcd6c8",
        "bg_tint": "#171429",
        "slots_skin": "retro",
        "pattern": "/static/vendor/patterns/arcade-chevrons.svg",
    },
}

SLOTS_SKINS = {
    "neon": "Неоновый аркадный",
    "gold": "Золотой люкс",
    "cyber": "Кибер-матрица",
    "retro": "Ретро-автомат (Vintage)",
}


def normalize_hex_color(value: str | None) -> str | None:
    if not value:
        return None
    val = str(value).strip()
    if HEX_RE.match(val):
        return val.lower()
    return None


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _lighten_hex(hex_color: str, factor: float = 0.2) -> str:
    r, g, b = _hex_to_rgb(hex_color)
    r = min(255, int(r + (255 - r) * factor))
    g = min(255, int(g + (255 - g) * factor))
    b = min(255, int(b + (255 - b) * factor))
    return f"#{r:02x}{g:02x}{b:02x}"


def hex_to_rgba(hex_color: str, alpha: float) -> str:
    r, g, b = _hex_to_rgb(hex_color)
    return f"rgba({r}, {g}, {b}, {alpha})"


def normalize_theme_payload(preset: str | None, accent_color: str | None, slots_skin: str | None) -> dict:
    preset_key = preset if preset in THEME_PRESETS else "twitch_violet"
    base = THEME_PRESETS[preset_key]
    accent = normalize_hex_color(accent_color) or base["accent"]
    skin = slots_skin if slots_skin in SLOTS_SKINS else base["slots_skin"]
    return {
        "preset": preset_key,
        "accent": accent,
        "accent_secondary": base["accent_secondary"],
        "bg_tint": base["bg_tint"],
        "slots_skin": skin,
    }


def build_streamer_theme(streamer) -> dict:
    raw = (getattr(streamer, "theme_json", None) or {}) if streamer is not None else {}
    preset_key = raw.get("preset")
    if preset_key not in THEME_PRESETS:
        preset_key = "twitch_violet"
    base = THEME_PRESETS[preset_key]

    accent = normalize_hex_color(raw.get("accent")) or base["accent"]
    accent_secondary = normalize_hex_color(raw.get("accent_secondary")) or base["accent_secondary"]
    bg_tint = normalize_hex_color(raw.get("bg_tint")) or base["bg_tint"]
    slots_skin = raw.get("slots_skin")
    if slots_skin not in SLOTS_SKINS:
        slots_skin = base["slots_skin"]

    accent_hover = _lighten_hex(accent, 0.22)
    accent_soft = hex_to_rgba(accent, 0.16)
    accent_glow = hex_to_rgba(accent, 0.38)
    secondary_soft = hex_to_rgba(accent_secondary, 0.18)

    css_vars = (
        f"--accent: {accent}; "
        f"--accent-hover: {accent_hover}; "
        f"--accent-soft: {accent_soft}; "
        f"--accent-glow: {accent_glow}; "
        f"--channel-accent: {accent}; "
        f"--channel-secondary: {accent_secondary}; "
        f"--channel-secondary-soft: {secondary_soft}; "
        f"--channel-tint: {bg_tint};"
    )
    return {
        "preset": preset_key,
        "label": base["label"],
        "accent": accent,
        "accent_hover": accent_hover,
        "accent_secondary": accent_secondary,
        "accent_soft": accent_soft,
        "accent_glow": accent_glow,
        "bg_tint": bg_tint,
        "slots_skin": slots_skin,
        "pattern": base.get("pattern", "/static/vendor/patterns/grid-dots.svg"),
        "css_vars": css_vars,
    }
