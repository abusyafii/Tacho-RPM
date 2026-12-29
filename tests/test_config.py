"""Unit tests for configuration persistence, migration, and XDG autostart helpers."""

from pathlib import Path
import json
import tempfile
import unittest

from tray_monitor.config import (
    AppConfig,
    get_autostart_path,
    get_config_path,
    is_autostart_enabled,
    load_config,
    save_config,
    set_autostart,
)


class TestConfigAndAutostart(unittest.TestCase):
    def test_sanitize_invalid_values(self) -> None:
        cfg = AppConfig(
            interval_seconds=-5,
            label_format="bogus",
            primary_mount="   ",
            cpu_alert_threshold=10,
            ram_alert_threshold=150,
            disk_alert_threshold=999,
            alert_cooldown_seconds=1,
        ).sanitize()
        self.assertEqual(cfg.interval_seconds, 2)
        self.assertEqual(cfg.label_format, "compact")
        self.assertEqual(cfg.primary_mount, "/")
        self.assertEqual(cfg.cpu_alert_threshold, 50)
        self.assertEqual(cfg.ram_alert_threshold, 100)
        self.assertEqual(cfg.disk_alert_threshold, 100)
        self.assertEqual(cfg.alert_cooldown_seconds, 300)

    def test_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(
                interval_seconds=5,
                label_format="detailed",
                primary_mount="/home",
                show_net_in_tray=False,
                primary_net_interface="wlp3s0",
                alerts_enabled=False,
                cpu_alert_threshold=80,
                ram_alert_threshold=90,
                disk_alert_threshold=95,
                alert_cooldown_seconds=120,
            )
            self.assertTrue(save_config(cfg, base_dir=tmp))
            loaded = load_config(base_dir=tmp)
            self.assertEqual(loaded, cfg)

    def test_legacy_tacho_rm_config_migration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            legacy_dir = Path(tmp) / "tacho-rm"
            legacy_dir.mkdir(parents=True, exist_ok=True)
            (legacy_dir / "config.json").write_text(
                json.dumps({"interval_seconds": 5, "label_format": "detailed", "show_net_in_tray": False}),
                encoding="utf-8",
            )
            loaded = load_config(base_dir=tmp)
            self.assertEqual(loaded.interval_seconds, 5)
            self.assertEqual(loaded.label_format, "detailed")
            self.assertFalse(loaded.show_net_in_tray)
            self.assertTrue(loaded.alerts_enabled)

    def test_corrupt_config_falls_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = get_config_path(base_dir=tmp)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{not valid json", encoding="utf-8")
            loaded = load_config(base_dir=tmp)
            self.assertEqual(loaded, AppConfig())

    def test_autostart_toggle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(is_autostart_enabled(base_dir=tmp))
            ok = set_autostart(True, exec_path="/usr/bin/tacho-rpm", icon_path="/tmp/tacho-rpm.png", base_dir=tmp)
            self.assertTrue(ok)
            self.assertTrue(is_autostart_enabled(base_dir=tmp))

            content = Path(get_autostart_path(base_dir=tmp)).read_text(encoding="utf-8")
            self.assertIn("Name=Tacho-RPM", content)
            self.assertIn("Exec=/usr/bin/tacho-rpm", content)
            self.assertIn("Icon=/tmp/tacho-rpm.png", content)
            self.assertIn("X-GNOME-Autostart-enabled=true", content)

            ok = set_autostart(False, exec_path="/usr/bin/tacho-rpm", icon_path="/tmp/tacho-rpm.png", base_dir=tmp)
            self.assertTrue(ok)
            self.assertFalse(is_autostart_enabled(base_dir=tmp))


if __name__ == "__main__":
    unittest.main()
