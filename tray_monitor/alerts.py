"""Desktop threshold alerts via native org.freedesktop.Notifications D-Bus API."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Callable, Dict, List, Optional

from . import __app_name__
from .config import AppConfig
from .metrics import ResourceSnapshot, format_bytes


LOG = logging.getLogger(__name__)

NOTIFICATIONS_BUS_NAME = "org.freedesktop.Notifications"
NOTIFICATIONS_OBJECT_PATH = "/org/freedesktop/Notifications"
NOTIFICATIONS_INTERFACE = "org.freedesktop.Notifications"

HYSTERESIS_MARGIN = 5.0


@dataclass(frozen=True)
class AlertEvent:
    """Represents a triggered resource threshold alert."""

    resource: str  # "cpu", "ram", "disk"
    title: str
    body: str
    urgency: int = 2  # 0=low, 1=normal, 2=critical


def send_dbus_notification(
    connection,
    event: AlertEvent,
    icon_path: str = "",
) -> None:
    """Send a non-blocking freedesktop desktop notification over Gio.DBusConnection."""
    if connection is None:
        return
    try:
        from gi.repository import Gio, GLib

        hints = {
            "urgency": GLib.Variant("y", max(0, min(2, event.urgency))),
            "category": GLib.Variant("s", "device.error"),
        }
        params = GLib.Variant(
            "(susssasa{sv}i)",
            (
                __app_name__,
                0,
                icon_path,
                event.title,
                event.body,
                [],
                hints,
                7000,
            ),
        )
        connection.call(
            NOTIFICATIONS_BUS_NAME,
            NOTIFICATIONS_OBJECT_PATH,
            NOTIFICATIONS_INTERFACE,
            "Notify",
            params,
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
            _on_notify_done,
        )
    except Exception as exc:  # pragma: no cover - defensive D-Bus guard
        LOG.debug("Could not dispatch desktop notification: %s", exc)


def _on_notify_done(conn, res) -> None:  # pragma: no cover - async D-Bus callback
    try:
        conn.call_finish(res)
    except Exception as exc:
        LOG.debug("Desktop notification daemon unavailable: %s", exc)


class ThresholdAlertManager:
    """Tracks resource alert thresholds with per-resource cooldown and hysteresis."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        self._active: Dict[str, bool] = {}
        self._last_notified: Dict[str, float] = {}

    def reset(self) -> None:
        self._active.clear()
        self._last_notified.clear()

    def _should_fire(
        self,
        key: str,
        value: float,
        threshold: float,
        cooldown: float,
        now: float,
    ) -> bool:
        if value >= threshold:
            last = self._last_notified.get(key)
            cooldown_elapsed = (last is None) or ((now - last) >= cooldown)
            if cooldown_elapsed:
                self._active[key] = True
                self._last_notified[key] = now
                return True
            self._active[key] = True
            return False

        if value <= (threshold - HYSTERESIS_MARGIN):
            self._active[key] = False
        return False

    def evaluate(self, snapshot: ResourceSnapshot, config: AppConfig) -> List[AlertEvent]:
        """Evaluate a ResourceSnapshot against configured thresholds and return due alerts."""
        if not config.alerts_enabled:
            return []

        now = self._clock()
        cooldown = float(config.alert_cooldown_seconds)
        events: List[AlertEvent] = []

        # CPU alert
        cpu_pct = snapshot.cpu.percent
        if self._should_fire("cpu", cpu_pct, float(config.cpu_alert_threshold), cooldown, now):
            top = snapshot.processes.top_cpu(1)
            top_hint = f" Top process: {top[0].name} ({top[0].cpu_percent:.1f}%)." if top else ""
            events.append(
                AlertEvent(
                    resource="cpu",
                    title=f"{__app_name__}: High CPU Usage ({cpu_pct:.0f}%)",
                    body=f"CPU load reached {cpu_pct:.1f}% (threshold {config.cpu_alert_threshold}%).{top_hint}",
                    urgency=2,
                )
            )

        # RAM alert
        ram_pct = snapshot.memory.percent
        if self._should_fire("ram", ram_pct, float(config.ram_alert_threshold), cooldown, now):
            top_m = snapshot.processes.top_memory(1)
            top_hint = (
                f" Top process: {top_m[0].name} ({format_bytes(top_m[0].memory_bytes, short=True)})."
                if top_m
                else ""
            )
            events.append(
                AlertEvent(
                    resource="ram",
                    title=f"{__app_name__}: High RAM Usage ({ram_pct:.0f}%)",
                    body=(
                        f"Memory reached {format_bytes(snapshot.memory.used_bytes)} / "
                        f"{format_bytes(snapshot.memory.total_bytes)} ({ram_pct:.1f}%).{top_hint}"
                    ),
                    urgency=2,
                )
            )

        # Disk alert (primary disk)
        disk = snapshot.primary_disk
        if disk is not None:
            if self._should_fire("disk", disk.percent, float(config.disk_alert_threshold), cooldown, now):
                events.append(
                    AlertEvent(
                        resource="disk",
                        title=f"{__app_name__}: Low Disk Space ({disk.mountpoint})",
                        body=(
                            f"Storage on {disk.mountpoint} is {disk.percent:.1f}% full "
                            f"({format_bytes(disk.free_bytes)} free)."
                        ),
                        urgency=2,
                    )
                )

        return events
