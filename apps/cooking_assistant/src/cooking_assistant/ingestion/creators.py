from __future__ import annotations

from urllib.parse import urlparse

CREATOR_LABELS: tuple[str, ...] = (
    "Vismai Food",
    "Hebbar's Kitchen",
    "Amma Cheti Vanta",
)

_HOSTNAME_TO_CREATOR: dict[str, str] = {
    "hebbarskitchen.com": "Hebbar's Kitchen",
    "www.hebbarskitchen.com": "Hebbar's Kitchen",
    "vismaifood.com": "Vismai Food",
    "www.vismaifood.com": "Vismai Food",
    "ammachetivanta.com": "Amma Cheti Vanta",
    "www.ammachetivanta.com": "Amma Cheti Vanta",
}

_CHANNEL_HINT_TO_CREATOR: dict[str, str] = {
    "vismai": "Vismai Food",
    "hebbar": "Hebbar's Kitchen",
    "ammachetivanta": "Amma Cheti Vanta",
    "amma cheti": "Amma Cheti Vanta",
}


def creator_from_url(url: str | None) -> str | None:
    if not url:
        return None
    host = urlparse(url).hostname
    if not host:
        return None
    host_lower = host.lower()
    if host_lower in _HOSTNAME_TO_CREATOR:
        return _HOSTNAME_TO_CREATOR[host_lower]
    if "hebbarskitchen" in host_lower:
        return "Hebbar's Kitchen"
    if "vismaifood" in host_lower:
        return "Vismai Food"
    if "ammachetivanta" in host_lower:
        return "Amma Cheti Vanta"
    if "youtube.com" in host_lower or host_lower == "youtu.be":
        return None
    return None


def creator_from_channel_metadata(channel_name: str | None, channel_id: str | None) -> str | None:
    haystack = " ".join(filter(None, [channel_name, channel_id])).lower()
    if not haystack:
        return None
    for hint, label in _CHANNEL_HINT_TO_CREATOR.items():
        if hint in haystack:
            return label
    return None


def resolve_source_creator(
    *,
    url: str | None,
    explicit: str | None = None,
    channel_name: str | None = None,
    channel_id: str | None = None,
) -> str | None:
    if explicit:
        return explicit
    from_channel = creator_from_channel_metadata(channel_name, channel_id)
    if from_channel:
        return from_channel
    return creator_from_url(url)