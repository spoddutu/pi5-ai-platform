from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

PaperSize = Literal["letter", "a4"]
PdfTemplate = Literal["compact_card", "step_guide"]


@dataclass(frozen=True)
class SessionConfig:
    idle_timeout_seconds: float = 120.0
    listen_timeout_seconds: float = 8.0
    audio_cooldown_seconds: float = 0.25


@dataclass(frozen=True)
class PdfIncludeConfig:
    scaled_ingredients: bool = True
    substitutions: bool = True
    cooker_notes: bool = False
    source_attribution: bool = True
    timers_and_temps: bool = True
    nutrition_estimates: bool = True
    allergen_tags: bool = True
    qr_code: bool = True


@dataclass(frozen=True)
class PdfPrivacyConfig:
    redact_profile_names: bool = True
    redact_cook_history: bool = True


@dataclass(frozen=True)
class LanQrChannel:
    enabled: bool = True
    ttl_seconds: int = 900


@dataclass(frozen=True)
class EmailChannel:
    enabled: bool = False
    require_ui_confirm: bool = True
    allowed_recipients: tuple[str, ...] = ()


@dataclass(frozen=True)
class WebhookChannel:
    enabled: bool = False
    require_ui_confirm: bool = True
    endpoint_url: str = ""


@dataclass(frozen=True)
class PrintSpoolChannel:
    enabled: bool = False
    printer_name: str = ""
    copies: int = 1


@dataclass(frozen=True)
class PdfChannelsConfig:
    lan_qr: LanQrChannel = field(default_factory=LanQrChannel)
    email: EmailChannel = field(default_factory=EmailChannel)
    webhook: WebhookChannel = field(default_factory=WebhookChannel)
    print_spool: PrintSpoolChannel = field(default_factory=PrintSpoolChannel)


@dataclass(frozen=True)
class PdfSharingConfig:
    default_template: PdfTemplate = "compact_card"
    paper_size: PaperSize = "letter"
    output_dir: Path = Path("data/exports/recipes")
    include: PdfIncludeConfig = field(default_factory=PdfIncludeConfig)
    privacy: PdfPrivacyConfig = field(default_factory=PdfPrivacyConfig)
    channels: PdfChannelsConfig = field(default_factory=PdfChannelsConfig)


@dataclass(frozen=True)
class ConversationLanguageEntry:
    code: str
    label_english: str
    piper_model: str | None = None
    piper_model_env: str | None = None


@dataclass(frozen=True)
class UserPreferencesConfig:
    default_conversation_language: str = "en"
    conversation_languages: tuple[ConversationLanguageEntry, ...] = (
        ConversationLanguageEntry(
            code="en",
            label_english="English",
            piper_model_env="PI5_PIPER_MODEL",
        ),
        ConversationLanguageEntry(
            code="es",
            label_english="Spanish",
            piper_model="~/.local/share/piper/es_ES-sharvard-medium.onnx",
        ),
        ConversationLanguageEntry(
            code="hi",
            label_english="Hindi",
            piper_model="~/.local/share/piper/hi_IN-medium.onnx",
        ),
        ConversationLanguageEntry(
            code="te",
            label_english="Telugu",
            piper_model="~/.local/share/piper/te_IN-medium.onnx",
        ),
    )


@dataclass(frozen=True)
class IngestionConfig:
    user_agent: str = (
        "pi5-cooking-assistant/1.0 (+https://github.com/local/pi5-ai-platform)"
    )
    timeout_seconds: float = 30.0
    rate_limit_seconds: float = 1.0
    respect_robots_txt: bool = True


@dataclass(frozen=True)
class CookingAssistantConfig:
    session: SessionConfig = field(default_factory=SessionConfig)
    user_preferences: UserPreferencesConfig = field(default_factory=UserPreferencesConfig)
    ingestion: IngestionConfig = field(default_factory=IngestionConfig)
    pdf_sharing: PdfSharingConfig = field(default_factory=PdfSharingConfig)

    @staticmethod
    def defaults() -> CookingAssistantConfig:
        return CookingAssistantConfig()


class ConfigError(ValueError):
    """Raised when config/cooking_assistant.yaml is invalid."""


def _expect_mapping(data: Any, *, context: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ConfigError(f"{context} must be a mapping, got {type(data).__name__}")
    return data


def _parse_bool(value: Any, *, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "on"}:
            return True
        if lowered in {"false", "no", "off"}:
            return False
    raise ConfigError(f"{field_name} must be a boolean, got {value!r}")


def _parse_float(value: Any, *, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{field_name} must be a number, got {value!r}")
    return float(value)


def _parse_int(value: Any, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{field_name} must be an integer, got {value!r}")
    return value


def _parse_str_list(value: Any, *, field_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigError(f"{field_name} must be a list, got {type(value).__name__}")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ConfigError(f"{field_name} entries must be strings, got {item!r}")
        out.append(item)
    return tuple(out)


def _load_yaml_mapping(text: str) -> dict[str, Any]:
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        return _load_yaml_mapping_minimal(text)
    loaded = yaml.safe_load(text)
    if loaded is None:
        return {}
    return _expect_mapping(loaded, context="root")


def _load_yaml_mapping_minimal(text: str) -> dict[str, Any]:
    """Parse a small YAML subset (maps, scalars, lists) without PyYAML."""

    root: dict[str, Any] = {}
    stack: list[tuple[int, dict[str, Any] | list[Any]]] = [(-1, root)]
    key_stack: list[str | None] = [None]

    def current_container() -> dict[str, Any] | list[Any]:
        return stack[-1][1]

    def parse_scalar(raw: str) -> Any:
        stripped = raw.strip()
        if not stripped:
            return ""
        if stripped.startswith('"') and stripped.endswith('"'):
            return stripped[1:-1]
        if stripped.startswith("'") and stripped.endswith("'"):
            return stripped[1:-1]
        lowered = stripped.lower()
        if lowered in {"true", "yes", "on"}:
            return True
        if lowered in {"false", "no", "off"}:
            return False
        if lowered == "null" or lowered == "~":
            return None
        if stripped.isdigit() or (stripped.startswith("-") and stripped[1:].isdigit()):
            return int(stripped)
        try:
            if "." in stripped:
                return float(stripped)
        except ValueError:
            pass
        if stripped.startswith("[") and stripped.endswith("]"):
            inner = stripped[1:-1].strip()
            if not inner:
                return []
            return [parse_scalar(part.strip()) for part in inner.split(",")]
        return stripped.split("#", 1)[0].rstrip()

    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        content = line.strip()
        if content.startswith("- "):
            while len(stack) > 1 and indent <= stack[-1][0]:
                stack.pop()
                key_stack.pop()
            container = current_container()
            if not isinstance(container, list):
                parent = stack[-2][1]
                key = key_stack[-1]
                if not isinstance(parent, dict) or key is None:
                    raise ConfigError("Invalid YAML list structure")
                new_list: list[Any] = []
                parent[key] = new_list
                stack[-1] = (stack[-1][0], new_list)
                container = new_list
            container.append(parse_scalar(content[2:]))
            continue

        if ":" not in content:
            raise ConfigError(f"Invalid config line: {line!r}")
        key, raw_value = content.split(":", 1)
        key = key.strip()
        value_part = raw_value.strip()

        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
            key_stack.pop()

        container = current_container()
        if not isinstance(container, dict):
            raise ConfigError(f"Expected mapping for key {key!r}")

        if value_part == "":
            new_map: dict[str, Any] = {}
            container[key] = new_map
            stack.append((indent, new_map))
            key_stack.append(key)
        else:
            container[key] = parse_scalar(value_part)

    return root


def _parse_user_preferences(data: Any) -> UserPreferencesConfig:
    defaults = UserPreferencesConfig()
    if data is None:
        return defaults
    mapping = _expect_mapping(data, context="user_preferences")
    default_lang = str(
        mapping.get("default_conversation_language", defaults.default_conversation_language)
    ).strip().lower()
    languages_raw = mapping.get("conversation_languages", ())
    if not isinstance(languages_raw, list):
        raise ConfigError("user_preferences.conversation_languages must be a list")
    languages: list[ConversationLanguageEntry] = []
    for index, item in enumerate(languages_raw):
        entry_map = _expect_mapping(item, context=f"conversation_languages[{index}]")
        code = str(entry_map.get("code", "")).strip().lower()
        label = str(entry_map.get("label_english", "")).strip()
        if not code or not label:
            raise ConfigError("conversation_languages entries require code and label_english")
        languages.append(
            ConversationLanguageEntry(
                code=code,
                label_english=label,
                piper_model=(
                    str(entry_map["piper_model"]).strip()
                    if entry_map.get("piper_model")
                    else None
                ),
                piper_model_env=(
                    str(entry_map["piper_model_env"]).strip()
                    if entry_map.get("piper_model_env")
                    else None
                ),
            )
        )
    if not languages:
        raise ConfigError("user_preferences.conversation_languages must not be empty")
    return UserPreferencesConfig(
        default_conversation_language=default_lang,
        conversation_languages=tuple(languages),
    )


def _parse_ingestion(data: Any) -> IngestionConfig:
    defaults = IngestionConfig()
    if data is None:
        return defaults
    mapping = _expect_mapping(data, context="ingestion")
    return IngestionConfig(
        user_agent=str(mapping.get("user_agent", defaults.user_agent)),
        timeout_seconds=_parse_float(
            mapping.get("timeout_seconds", defaults.timeout_seconds),
            field_name="ingestion.timeout_seconds",
        ),
        rate_limit_seconds=_parse_float(
            mapping.get("rate_limit_seconds", defaults.rate_limit_seconds),
            field_name="ingestion.rate_limit_seconds",
        ),
        respect_robots_txt=_parse_bool(
            mapping.get("respect_robots_txt", defaults.respect_robots_txt),
            field_name="ingestion.respect_robots_txt",
        ),
    )


def _parse_session(data: Any) -> SessionConfig:
    if data is None:
        return SessionConfig()
    mapping = _expect_mapping(data, context="session")
    return SessionConfig(
        idle_timeout_seconds=_parse_float(
            mapping.get("idle_timeout_seconds", SessionConfig.idle_timeout_seconds),
            field_name="session.idle_timeout_seconds",
        ),
        listen_timeout_seconds=_parse_float(
            mapping.get("listen_timeout_seconds", SessionConfig.listen_timeout_seconds),
            field_name="session.listen_timeout_seconds",
        ),
        audio_cooldown_seconds=_parse_float(
            mapping.get("audio_cooldown_seconds", SessionConfig.audio_cooldown_seconds),
            field_name="session.audio_cooldown_seconds",
        ),
    )


def _parse_pdf_sharing(data: Any) -> PdfSharingConfig:
    defaults = PdfSharingConfig()
    if data is None:
        return defaults
    mapping = _expect_mapping(data, context="pdf_sharing")
    include_raw = mapping.get("include", {})
    include_map = _expect_mapping(include_raw, context="pdf_sharing.include")
    privacy_raw = mapping.get("privacy", {})
    privacy_map = _expect_mapping(privacy_raw, context="pdf_sharing.privacy")
    channels_raw = mapping.get("channels", {})
    channels_map = _expect_mapping(channels_raw, context="pdf_sharing.channels")

    lan_raw = _expect_mapping(channels_map.get("lan_qr", {}), context="channels.lan_qr")
    email_raw = _expect_mapping(channels_map.get("email", {}), context="channels.email")
    webhook_raw = _expect_mapping(channels_map.get("webhook", {}), context="channels.webhook")
    print_raw = _expect_mapping(
        channels_map.get("print_spool", {}),
        context="channels.print_spool",
    )

    template = str(mapping.get("default_template", defaults.default_template))
    paper = str(mapping.get("paper_size", defaults.paper_size))
    if template not in ("compact_card", "step_guide"):
        raise ConfigError(f"pdf_sharing.default_template invalid: {template!r}")
    if paper not in ("letter", "a4"):
        raise ConfigError(f"pdf_sharing.paper_size invalid: {paper!r}")

    return PdfSharingConfig(
        default_template=template,  # type: ignore[arg-type]
        paper_size=paper,  # type: ignore[arg-type]
        output_dir=Path(str(mapping.get("output_dir", defaults.output_dir))),
        include=PdfIncludeConfig(
            scaled_ingredients=_parse_bool(
                include_map.get("scaled_ingredients", True),
                field_name="include.scaled_ingredients",
            ),
            substitutions=_parse_bool(
                include_map.get("substitutions", True),
                field_name="include.substitutions",
            ),
            cooker_notes=_parse_bool(
                include_map.get("cooker_notes", False),
                field_name="include.cooker_notes",
            ),
            source_attribution=_parse_bool(
                include_map.get("source_attribution", True),
                field_name="include.source_attribution",
            ),
            timers_and_temps=_parse_bool(
                include_map.get("timers_and_temps", True),
                field_name="include.timers_and_temps",
            ),
            nutrition_estimates=_parse_bool(
                include_map.get("nutrition_estimates", True),
                field_name="include.nutrition_estimates",
            ),
            allergen_tags=_parse_bool(
                include_map.get("allergen_tags", True),
                field_name="include.allergen_tags",
            ),
            qr_code=_parse_bool(
                include_map.get("qr_code", True),
                field_name="include.qr_code",
            ),
        ),
        privacy=PdfPrivacyConfig(
            redact_profile_names=_parse_bool(
                privacy_map.get("redact_profile_names", True),
                field_name="privacy.redact_profile_names",
            ),
            redact_cook_history=_parse_bool(
                privacy_map.get("redact_cook_history", True),
                field_name="privacy.redact_cook_history",
            ),
        ),
        channels=PdfChannelsConfig(
            lan_qr=LanQrChannel(
                enabled=_parse_bool(lan_raw.get("enabled", True), field_name="lan_qr.enabled"),
                ttl_seconds=_parse_int(
                    lan_raw.get("ttl_seconds", 900),
                    field_name="lan_qr.ttl_seconds",
                ),
            ),
            email=EmailChannel(
                enabled=_parse_bool(email_raw.get("enabled", False), field_name="email.enabled"),
                require_ui_confirm=_parse_bool(
                    email_raw.get("require_ui_confirm", True),
                    field_name="email.require_ui_confirm",
                ),
                allowed_recipients=_parse_str_list(
                    email_raw.get("allowed_recipients"),
                    field_name="email.allowed_recipients",
                ),
            ),
            webhook=WebhookChannel(
                enabled=_parse_bool(
                    webhook_raw.get("enabled", False),
                    field_name="webhook.enabled",
                ),
                require_ui_confirm=_parse_bool(
                    webhook_raw.get("require_ui_confirm", True),
                    field_name="webhook.require_ui_confirm",
                ),
                endpoint_url=str(webhook_raw.get("endpoint_url", "")),
            ),
            print_spool=PrintSpoolChannel(
                enabled=_parse_bool(
                    print_raw.get("enabled", False),
                    field_name="print_spool.enabled",
                ),
                printer_name=str(print_raw.get("printer_name", "")),
                copies=_parse_int(print_raw.get("copies", 1), field_name="print_spool.copies"),
            ),
        ),
    )


def load_cooking_assistant_config(path: Path | None = None) -> CookingAssistantConfig:
    if path is None:
        path = _default_config_path()
    if not path.is_file():
        return CookingAssistantConfig.defaults()
    raw = _load_yaml_mapping(path.read_text(encoding="utf-8"))
    root = _expect_mapping(raw, context="root")
    return CookingAssistantConfig(
        session=_parse_session(root.get("session")),
        user_preferences=_parse_user_preferences(root.get("user_preferences")),
        ingestion=_parse_ingestion(root.get("ingestion")),
        pdf_sharing=_parse_pdf_sharing(root.get("pdf_sharing")),
    )


def _default_config_path() -> Path:
    # apps/cooking_assistant/src/cooking_assistant/config.py → repo root
    return Path(__file__).resolve().parents[4] / "config" / "cooking_assistant.yaml"


def export_channel_allowed(
    config: PdfSharingConfig,
    channel: Literal["lan_qr", "email", "webhook", "print_spool"],
    *,
    ui_confirmed: bool,
) -> bool:
    """Gate external PDF channels per spec §8 (config flags + UI confirm)."""
    channels = config.channels
    if channel == "lan_qr":
        return channels.lan_qr.enabled
    if channel == "email":
        return channels.email.enabled and (
            not channels.email.require_ui_confirm or ui_confirmed
        )
    if channel == "webhook":
        return channels.webhook.enabled and (
            not channels.webhook.require_ui_confirm or ui_confirmed
        )
    if channel == "print_spool":
        return channels.print_spool.enabled and ui_confirmed
    return False