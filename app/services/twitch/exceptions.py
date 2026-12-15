class TwitchError(ValueError):
    """Domain error for Twitch integration."""


class TwitchRewardExistsError(TwitchError):
    """Raised when a custom reward with the same title already exists on the channel."""


class TwitchAuthError(TwitchError):
    """Raised when Twitch OAuth configuration or token exchange fails."""


class TwitchSignatureError(PermissionError):
    """Raised when an EventSub webhook signature is missing or invalid."""


TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
TWITCH_HELIX_USERS_URL = "https://api.twitch.tv/helix/users"
TWITCH_HELIX_STREAMS_URL = "https://api.twitch.tv/helix/streams"
TWITCH_HELIX_REWARDS_URL = "https://api.twitch.tv/helix/channel_points/custom_rewards"
TWITCH_HELIX_REDEMPTIONS_URL = "https://api.twitch.tv/helix/channel_points/custom_rewards/redemptions"
TWITCH_HELIX_EVENTSUB_URL = "https://api.twitch.tv/helix/eventsub/subscriptions"
