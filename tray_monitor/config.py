"""Persistent user configuration and XDG autostart management."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import logging
import os
from pathlib import Path
from typing import Optional

from . import __app_id__, __app_name__, __app_subtitle__


LOG = logging.getLogger(__name__)

VALID_LABEL_FORMATS = ("compact", "detailed", "icon-only")
VALID_INTERVALS = (1, 2, 5, 10)
LEGACY_APP_IDS = ("tacho-rm", "tray-resource-monitor")


def _clamp_threshold(value: object, default: int) -> int:
    try:
        iv = int(value)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        return default
    if iv < 50:
        return 50
    if iv > 100:
        return 100
    return iv


@dataclass
class AppConfig:
    """User preferences persisted in ~/.config/tacho-rpm/config.json."""

    interval_seconds: int = 2
    label_format: str = "compact"
    primary_mount: str = "/"
    show_net_in_tray: bool = True
    primary_net_interface: str = "auto"
    alerts_enabled: bool = True
    cpu_alert_threshold: int = 85
    ram_alert_threshold: int = 85
    disk_alert_threshold: int = 90
    alert_cooldown_seconds: int = 300

    def sanitize(self) -> "AppConfig":
        if isinstance(self.interval_seconds, bool) or not isinstance(self.interval_seconds, int) or self.interval_seconds < 1:
            self.interval_seconds = 2
        elif self.interval_seconds > 60:
            self.interval_seconds = 60

        if self.label_format not in VALID_LABEL_FORMATS:
            self.label_format = "compact"

        if not isinstance(self.primary_mount, str) or not self.primary_mount.strip():
            self.primary_mount = "/"

        self.show_net_in_tray = bool(self.show_net_in_tray)

        if not isinstance(self.primary_net_interface, str) or not self.primary_net_interface.strip():
            self.primary_net_interface = "auto"

        self.alerts_enabled = bool(self.alerts_enabled)
        self.cpu_alert_threshold = _clamp_threshold(self.cpu_alert_threshold, 85)
        self.ram_alert_threshold = _clamp_threshold(self.ram_alert_threshold, 85)
        self.disk_alert_threshold = _clamp_threshold(self.disk_alert_threshold, 90)

        if (
            isinstance(self.alert_cooldown_seconds, bool)
            or not isinstance(self.alert_cooldown_seconds, int)
            or self.alert_cooldown_seconds < 10
        ):
            self.alert_cooldown_seconds = 300
        elif self.alert_cooldown_seconds > 86400:
            self.alert_cooldown_seconds = 86400
        return self


def _config_root(base_dir: Optional[str] = None) -> Path:
    if base_dir:
        return Path(base_dir)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return Path(xdg) if xdg else Path.home() / ".config"


def get_config_dir(base_dir: Optional[str] = None) -> Path:
    return _config_root(base_dir) / __app_id__


def get_config_path(base_dir: Optional[str] = None) -> Path:
    return get_config_dir(base_dir) / "config.json"


def load_config(base_dir: Optional[str] = None) -> AppConfig:
    path = get_config_path(base_dir)
    if not path.is_file():
        # Seamless migration: if an older tacho-rm config exists, load it as initial defaults
        root = _config_root(base_dir)
        for legacy_id in LEGACY_APP_IDS:
            legacy_path = root / legacy_id / "config.json"
            if legacy_path.is_file():
                path = legacy_path
                break
        else:
            return AppConfig()
    try:
        with path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return AppConfig()
        cfg = AppConfig(
            interval_seconds=int(raw.get("interval_seconds", 2)),
            label_format=str(raw.get("label_format", "compact")),
            primary_mount=str(raw.get("primary_mount", "/")),
            show_net_in_tray=bool(raw.get("show_net_in_tray", True)),
            primary_net_interface=str(raw.get("primary_net_interface", "auto")),
            alerts_enabled=bool(raw.get("alerts_enabled", True)),
            cpu_alert_threshold=_clamp_threshold(raw.get("cpu_alert_threshold", 85), 85),
            ram_alert_threshold=_clamp_threshold(raw.get("ram_alert_threshold", 85), 85),
            disk_alert_threshold=_clamp_threshold(raw.get("disk_alert_threshold", 90), 90),
            alert_cooldown_seconds=int(raw.get("alert_cooldown_seconds", 300)),
        )
        return cfg.sanitize()
    except (OSError, ValueError, TypeError) as exc:
        LOG.warning("Could not load config from %s: %s", path, exc)
        return AppConfig()


def save_config(cfg: AppConfig, base_dir: Optional[str] = None) -> bool:
    cfg.sanitize()
    path = get_config_path(base_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".json.tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(asdict(cfg), f, indent=2)
            f.write("\n")
        os.replace(tmp_path, path)
        return True
    except OSError as exc:
        LOG.warning("Could not save config to %s: %s", path, exc)
        return False


def get_autostart_path(base_dir: Optional[str] = None) -> Path:
    return _config_root(base_dir) / "autostart" / f"{__app_id__}.desktop"


def render_desktop_entry(exec_path: str, icon_path: str, autostart: bool = False) -> str:
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={__app_name__}",
        f"GenericName={__app_subtitle__}",
        "Comment=Real-time CPU, RAM, Storage, Network, and Process monitor in the system tray",
        f"Exec={exec_path}",
        f"Icon={icon_path}",
        "Terminal=false",
        "Categories=System;Monitor;",
        "StartupNotify=false",
    ]
    if autostart:
        lines.append("X-GNOME-Autostart-enabled=true")
        lines.append("X-GNOME-Autostart-Delay=3")
    return "\n".join(lines) + "\n"


def is_autostart_enabled(base_dir: Optional[str] = None) -> bool:
    return get_autostart_path(base_dir).is_file()


def set_autostart(enabled: bool, exec_path: str, icon_path: str, base_dir: Optional[str] = None) -> bool:
    target = get_autostart_path(base_dir)
    try:
        if enabled:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                render_desktop_entry(exec_path=exec_path, icon_path=icon_path, autostart=True),
                encoding="utf-8",
            )
            # Clean up legacy autostart entries if present
            for legacy_id in LEGACY_APP_IDS:
                legacy_file = target.parent / f"{legacy_id}.desktop"
                if legacy_file.exists():
                    legacy_file.unlink()
        else:
            if target.exists():
                target.unlink()
            for legacy_id in LEGACY_APP_IDS:
                legacy_file = target.parent / f"{legacy_id}.desktop"
                if legacy_file.exists():
                    legacy_file.unlink()
        return True
    except OSError as exc:
        LOG.warning("Failed to update autostart (%s): %s", target, exc)
        return False
