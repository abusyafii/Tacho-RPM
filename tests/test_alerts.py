"""Unit tests for threshold alert manager (cooldown, hysteresis, disable toggle)."""

import unittest

from tray_monitor.alerts import ThresholdAlertManager
from tray_monitor.config import AppConfig
from tray_monitor.metrics import (
    CpuMetrics,
    DiskMetrics,
    MemoryMetrics,
    NetworkMetrics,
    ProcessInfo,
    ProcessSummary,
    ResourceSnapshot,
)


def _make_snapshot(cpu: float = 20.0, ram: float = 30.0, disk: float = 40.0) -> ResourceSnapshot:
    d = DiskMetrics("/dev/sda1", "/", "ext4", 500 * 1024**3, int(500 * 1024**3 * disk / 100.0), 100 * 1024**3, disk)
    proc = ProcessInfo(999, "stress-ng", "alice", "R", cpu, 4 * 1024**3, ram, 4, "stress-ng --cpu 4")
    return ResourceSnapshot(
        timestamp=1.0,
        cpu=CpuMetrics(cpu, (cpu,), 4, (1.0, 1.0, 1.0), 65.0),
        memory=MemoryMetrics(
            total_bytes=8 * 1024**3,
            available_bytes=int(8 * 1024**3 * (100.0 - ram) / 100.0),
            used_bytes=int(8 * 1024**3 * ram / 100.0),
            free_bytes=1 * 1024**3,
            cached_bytes=1 * 1024**3,
            buffers_bytes=256 * 1024**2,
            percent=ram,
            swap_total_bytes=0,
            swap_used_bytes=0,
            swap_percent=0.0,
        ),
        disks=(d,),
        primary_disk=d,
        network=NetworkMetrics(),
        processes=ProcessSummary(total_count=1, running_count=1, processes=(proc,)),
    )


class TestThresholdAlerts(unittest.TestCase):
    def test_triggers_respects_cooldown_and_hysteresis(self) -> None:
        now = [100.0]
        mgr = ThresholdAlertManager(clock=lambda: now[0])
        cfg = AppConfig(
            alerts_enabled=True,
            cpu_alert_threshold=85,
            ram_alert_threshold=85,
            disk_alert_threshold=90,
            alert_cooldown_seconds=60,
        )

        # Normal load: no alerts
        self.assertEqual(mgr.evaluate(_make_snapshot(cpu=50.0, ram=50.0, disk=50.0), cfg), [])

        # CPU + Disk breach simultaneously
        events = mgr.evaluate(_make_snapshot(cpu=92.0, ram=60.0, disk=95.0), cfg)
        self.assertEqual({e.resource for e in events}, {"cpu", "disk"})
        self.assertIn("stress-ng", events[0].body)

        # Immediate repeat within cooldown: suppressed
        now[0] = 110.0
        self.assertEqual(mgr.evaluate(_make_snapshot(cpu=95.0, ram=60.0, disk=95.0), cfg), [])

        # Drop below hysteresis and spike again while still inside cooldown: still suppressed
        now[0] = 120.0
        self.assertEqual(mgr.evaluate(_make_snapshot(cpu=40.0, ram=60.0, disk=70.0), cfg), [])
        now[0] = 130.0
        self.assertEqual(mgr.evaluate(_make_snapshot(cpu=91.0, ram=60.0, disk=91.0), cfg), [])

        # After cooldown elapses: fires again
        now[0] = 161.0
        events2 = mgr.evaluate(_make_snapshot(cpu=91.0, ram=88.0, disk=50.0), cfg)
        self.assertEqual({e.resource for e in events2}, {"cpu", "ram"})

    def test_disabled_alerts_emit_nothing(self) -> None:
        mgr = ThresholdAlertManager(clock=lambda: 100.0)
        cfg = AppConfig(alerts_enabled=False)
        self.assertEqual(mgr.evaluate(_make_snapshot(cpu=99.0, ram=99.0, disk=99.0), cfg), [])


if __name__ == "__main__":
    unittest.main()
