"""
Configuration Management
Loads config.yaml into typed dataclasses for safe access throughout NOVA.
"""

import yaml
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, List

logger = logging.getLogger(__name__)


@dataclass
class WakeWordConfig:
    mode: str
    keyword: str
    model_path: Optional[str]
    clap_threshold: int = 3000
    min_clap_gap: float = 0.15
    max_clap_gap: float = 1.2


@dataclass
class SpeechConfig:
    model_size: str
    language: str
    device: Optional[str]
    silence_threshold: int
    silence_duration: float
    initial_prompt: Optional[str] = None
    conversation_mode: str = "wake_word"
    continuous_timeout: float = 8.0


@dataclass
class TTSConfig:
    rate: int
    volume: float
    voice_index: int


@dataclass
class LLMConfig:
    """Local-first LLM settings. `model` is the cloud fallback model name."""

    model: str
    max_retries: int
    retry_delay: float
    timeout: float
    backend: str = "local"         # "local" | "auto" (local first, capped free-tier cloud fallback)
    local_url: str = "http://127.0.0.1:8090"
    local_model: str = "qwen3.5-4b"
    vision: bool = True
    cloud_fallback: bool = True
    cloud_daily_cap: int = 40


@dataclass
class ContextConfig:
    max_history: int


@dataclass
class UserProfileConfig:
    name: str = ""
    title: str = ""
    role: str = ""
    preferences: List[str] = field(default_factory=list)
    personality: str = ""


@dataclass
class FileManagerConfig:
    forbidden_paths: List[str] = field(default_factory=list)
    extra_roots: List[str] = field(default_factory=list)   # writable roots besides $HOME


@dataclass
class LoggingConfig:
    level: str
    log_to_file: bool
    log_file: str


@dataclass
class NOVAConfig:
    wake_word: WakeWordConfig
    speech: SpeechConfig
    tts: TTSConfig
    llm: LLMConfig
    context: ContextConfig
    user_profile: UserProfileConfig
    file_manager: FileManagerConfig
    logging: LoggingConfig
    custom_apps: dict = field(default_factory=dict)  # spoken name → exe path


def load_config(path: Optional[str] = None) -> NOVAConfig:
    """
    Load config.yaml and return a typed NOVAConfig object.

    Args:
        path: Path to config.yaml. Defaults to config/config.yaml
              relative to this file's directory.

    Returns:
        NOVAConfig with all settings loaded.

    Raises:
        FileNotFoundError: If config.yaml does not exist.
        ValueError: If a required field is missing.
    """
    if path is None:
        config_path = Path(__file__).parent / "config.yaml"
    else:
        config_path = Path(path)

    if not config_path.exists():
        raise FileNotFoundError(
            f"Config file not found: {config_path}\n"
            "Expected at: config/config.yaml"
        )

    with open(config_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    try:
        ww = data["wake_word"]
        sp = data["speech"]
        tts = data["tts"]
        llm = data["llm"]
        ctx = data["context"]
        up = data.get("user_profile", {})
        fm = data.get("file_manager", {})
        log = data["logging"]

        return NOVAConfig(
            wake_word=WakeWordConfig(
                mode=ww.get("mode", "clap"),
                keyword=ww.get("keyword", "nova"),
                model_path=ww.get("model_path"),
                clap_threshold=int(ww.get("clap_threshold", 3000)),
                min_clap_gap=float(ww.get("min_clap_gap", 0.15)),
                max_clap_gap=float(ww.get("max_clap_gap", 1.2)),
            ),
            speech=SpeechConfig(
                model_size=sp.get("model_size", "large-v3-turbo"),
                language=sp["language"],
                device=sp.get("device"),
                silence_threshold=sp["silence_threshold"],
                silence_duration=sp["silence_duration"],
                initial_prompt=sp.get("initial_prompt"),
                conversation_mode=sp.get("conversation_mode", "wake_word"),
                continuous_timeout=float(sp.get("continuous_timeout", 8.0)),
            ),
            tts=TTSConfig(
                rate=tts["rate"],
                volume=tts["volume"],
                voice_index=tts["voice_index"],
            ),
            llm=LLMConfig(
                model=llm["model"],
                max_retries=llm["max_retries"],
                retry_delay=llm["retry_delay"],
                timeout=llm["timeout"],
                backend=llm.get("backend", "local"),
                local_url=llm.get("local_url", "http://127.0.0.1:8090"),
                local_model=llm.get("local_model", "qwen3.5-4b"),
                vision=bool(llm.get("vision", True)),
                cloud_fallback=bool(llm.get("cloud_fallback", True)),
                cloud_daily_cap=int(llm.get("cloud_daily_cap", 40)),
            ),
            context=ContextConfig(
                max_history=ctx["max_history"],
            ),
            user_profile=UserProfileConfig(
                name=up.get("name", ""),
                title=up.get("title", ""),
                role=up.get("role", ""),
                preferences=up.get("preferences", []),
                personality=up.get("personality", ""),
            ),
            file_manager=FileManagerConfig(
                forbidden_paths=fm.get("forbidden_paths", []),
                extra_roots=fm.get("extra_roots", []),
            ),
            logging=LoggingConfig(
                level=log["level"],
                log_to_file=log["log_to_file"],
                log_file=log["log_file"],
            ),
            custom_apps={k.lower(): v for k, v in data.get("custom_apps", {}).items()},
        )

    except KeyError as e:
        raise ValueError(f"Missing required config key: {e}") from e


def setup_logging(config: LoggingConfig) -> None:
    """
    Configure logging with two separate handlers:
    - File handler: always on, DEBUG level, full verbose format
    - Stream handler: WARNING and above only, clean single-line format
    This keeps the terminal free of INFO/DEBUG spam from httpx, google_genai, etc.
    """
    # File handler — always enabled, full debug output
    log_path = Path(config.log_file)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)-8s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))

    # Stream handler — WARNING+ only so terminal stays clean
    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(logging.WARNING)
    stream_handler.setFormatter(logging.Formatter("  [WARN] %(message)s"))

    logging.basicConfig(
        level=logging.DEBUG,
        handlers=[file_handler, stream_handler],
        force=True,
    )
