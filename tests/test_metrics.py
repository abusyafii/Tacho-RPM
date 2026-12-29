"""Unit tests for native Linux resource & process metrics collection and formatting."""

import os
import signal
import unittest

from tray_monitor.metrics import (
    CpuMetrics,
    CpuSample,
    DiskMetrics,
    MemoryMetrics,
    NetInterfaceMetrics,
    NetworkMetrics,
    ProcessInfo,
    ProcessSummary,
    ResourceSnapshot,
    SystemMetricsCollector,
    compute_cpu_percent,
    format_bytes,
    format_rate,
    format_tray_label,
    parse_proc_meminfo,
    parse_proc_mounts,
    parse_proc_net_dev,
    parse_proc_pid_stat,
    parse_proc_stat,
    send_process_signal,
)


SAMPLE_PROC_STAT = """\
cpu  1000 100 500 8000 400 0 0 0 0 0
cpu0 500 50 250 4000 200 0 0 0 0 0
cpu1 500 50 250 4000 200 0 0 0 0 0
intr 12345 0 0
"""

SAMPLE_PROC_MEMINFO = """\
MemTotal:        8000000 kB
MemFree:         1000000 kB
MemAvailable:    3000000 kB
Buffers:          200000 kB
Cached:          2500000 kB
SReclaimable:     300000 kB
Shmem:            100000 kB
SwapTotal:       2000000 kB
SwapFree:        1500000 kB
"""

SAMPLE_PROC_MOUNTS = """\
sysfs /sys sysfs rw,nosuid,nodev,noexec,relatime 0 0
proc /proc proc rw,nosuid,nodev,noexec,relatime 0 0
tmpfs /run tmpfs rw,nosuid,nodev 0 0
/dev/loop0 /snap/core20/1234 squashfs ro,nodev,relatime 0 0
/dev/sda3 / ext4 rw,relatime,errors=remount-ro 0 0
/dev/sda3 /var/lib/docker/overlay2 ext4 rw,relatime 0 0
/dev/sda3 /home/user/.cache ext4 rw,relatime 0 0
/dev/sda1 /boot/efi vfat rw,relatime 0 0
/dev/sdb1 /mnt/My\\040Data ext4 rw,relatime 0 0
"""

SAMPLE_BTRFS_MOUNTS = """\
/dev/nvme0n1p2 / btrfs rw,relatime,subvolid=256,subvol=/@ 0 0
/dev/nvme0n1p2 /home btrfs rw,relatime,subvolid=257,subvol=/@home 0 0
/dev/nvme0n1p2 /mnt/bind-home btrfs rw,relatime,subvolid=257,subvol=/@home 0 0
"""

SAMPLE_PROC_NET_DEV = """\
Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo:  123456    1000    0    0    0     0          0         0   123456    1000    0    0    0     0       0          0
docker0:   9999      10    0    0    0     0          0         0     8888      10    0    0    0     0       0          0
veth12ab:  5555       5    0    0    0     0          0         0     4444       5    0    0    0     0       0          0
wlp3s0: 1048576     900    0    0    0     0          0         0   524288     400    0    0    0     0       0          0
enp0s25:      0       0    0    0    0     0          0         0        0       0    0    0    0     0       0          0
"""

SAMPLE_PID_STAT_PARENS = (
    "4242 (Web Content (1)) S 1000 4242 4242 0 -1 4194304 "
    "100 0 0 0 350 120 0 0 20 0 12 0 9999 104857600 2048 "
    "18446744073709551615 0 0 0 0 0 0 0 0 0 0 0 0 17 0 0 0 0 0 0"
)


class TestMetricsParsing(unittest.TestCase):
    def test_parse_proc_stat(self) -> None:
        total, cores = parse_proc_stat(SAMPLE_PROC_STAT)
        self.assertIsNotNone(total)
        assert total is not None
        self.assertEqual(total.user, 1000)
        self.assertEqual(total.idle_total, 8400)
        self.assertEqual(total.active_total, 1600)
        self.assertEqual(total.total, 10000)
        self.assertEqual(sorted(cores.keys()), ["cpu0", "cpu1"])

    def test_compute_cpu_percent(self) -> None:
        s1 = CpuSample(100, 0, 50, 800, 50, 0, 0, 0)  # total=1000, idle=850
        s2 = CpuSample(150, 0, 100, 900, 50, 0, 0, 0)  # total=1200, idle=950 -> delta_total=200, busy=100 => 50%
        self.assertEqual(compute_cpu_percent(None, s1), 0.0)
        self.assertAlmostEqual(compute_cpu_percent(s1, s2), 50.0, places=3)
        self.assertEqual(compute_cpu_percent(s2, s2), 0.0)

    def test_parse_proc_meminfo(self) -> None:
        mem = parse_proc_meminfo(SAMPLE_PROC_MEMINFO)
        self.assertEqual(mem.total_bytes, 8000000 * 1024)
        self.assertEqual(mem.available_bytes, 3000000 * 1024)
        self.assertEqual(mem.used_bytes, 5000000 * 1024)
        self.assertAlmostEqual(mem.percent, 62.5, places=3)
        self.assertEqual(mem.swap_total_bytes, 2000000 * 1024)
        self.assertEqual(mem.swap_used_bytes, 500000 * 1024)
        self.assertAlmostEqual(mem.swap_percent, 25.0, places=3)

    def test_parse_proc_mounts_filters_and_deduplicates(self) -> None:
        mounts = parse_proc_mounts(SAMPLE_PROC_MOUNTS)
        self.assertEqual(
            mounts,
            [
                ("/dev/sda3", "/", "ext4"),
                ("/dev/sdb1", "/mnt/My Data", "ext4"),
            ],
        )

    def test_parse_proc_mounts_preserves_distinct_btrfs_subvolumes(self) -> None:
        mounts = parse_proc_mounts(SAMPLE_BTRFS_MOUNTS)
        self.assertEqual(
            mounts,
            [
                ("/dev/nvme0n1p2", "/", "btrfs"),
                ("/dev/nvme0n1p2", "/home", "btrfs"),
            ],
        )

    def test_parse_proc_pid_stat_with_spaces_and_parentheses(self) -> None:
        sample = parse_proc_pid_stat(SAMPLE_PID_STAT_PARENS, page_size=4096)
        self.assertIsNotNone(sample)
        assert sample is not None
        self.assertEqual(sample.pid, 4242)
        self.assertEqual(sample.name, "Web Content (1)")
        self.assertEqual(sample.state, "S")
        self.assertEqual(sample.utime, 350)
        self.assertEqual(sample.stime, 120)
        self.assertEqual(sample.total_ticks, 470)
        self.assertEqual(sample.num_threads, 12)
        self.assertEqual(sample.rss_bytes, 2048 * 4096)

    def test_process_summary_top_helpers_and_signal_guard(self) -> None:
        p1 = ProcessInfo(101, "alpha", "alice", "R", 42.0, 100_000, 1.0, 2, "alpha --run")
        p2 = ProcessInfo(102, "beta", "alice", "S", 5.0, 900_000, 9.0, 4, "beta")
        p3 = ProcessInfo(103, "gamma", "root", "S", 12.0, 500_000, 5.0, 1, "gamma")
        summary = ProcessSummary(total_count=3, running_count=1, sleeping_count=2, processes=(p1, p2, p3))

        self.assertEqual([p.pid for p in summary.top_cpu(2)], [101, 103])
        self.assertEqual([p.pid for p in summary.top_memory(2)], [102, 103])

        ok1, _ = send_process_signal(1, signal.SIGTERM)
        self.assertFalse(ok1)
        ok_self, _ = send_process_signal(os.getpid(), signal.SIGTERM)
        self.assertFalse(ok_self)

    def test_format_bytes(self) -> None:
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(1024 * 1024 * 1536), "1.5 GiB")
        self.assertEqual(format_bytes(1024 * 1024 * 1536, short=True), "1.5G")
        self.assertEqual(format_bytes(250 * 1024**3, short=True), "250G")

    def test_format_tray_label_modes(self) -> None:
        snap = ResourceSnapshot(
            timestamp=1.0,
            cpu=CpuMetrics(percent=14.6, per_core=(10.0, 20.0), core_count=2, load_avg=(0.5, 0.4, 0.3), temperature_c=50.0),
            memory=MemoryMetrics(
                total_bytes=8 * 1024**3,
                available_bytes=4 * 1024**3,
                used_bytes=4 * 1024**3,
                free_bytes=1 * 1024**3,
                cached_bytes=2 * 1024**3,
                buffers_bytes=1 * 1024**3,
                percent=50.0,
                swap_total_bytes=0,
                swap_used_bytes=0,
                swap_percent=0.0,
            ),
            disks=(
                DiskMetrics("/dev/sda1", "/", "ext4", 500 * 1024**3, 300 * 1024**3, 200 * 1024**3, 60.0),
            ),
            primary_disk=DiskMetrics("/dev/sda1", "/", "ext4", 500 * 1024**3, 300 * 1024**3, 200 * 1024**3, 60.0),
            network=NetworkMetrics(
                rx_bytes_per_sec=120 * 1024,
                tx_bytes_per_sec=18 * 1024,
                rx_total_bytes=10 * 1024**2,
                tx_total_bytes=2 * 1024**2,
                active_interface="wlp3s0",
            ),
        )
        self.assertEqual(format_tray_label(snap, "compact", show_net=False), "CPU 15%  RAM 50%  DSK 60%")
        self.assertEqual(format_tray_label(snap, "compact", show_net=True), "CPU 15%  RAM 50%  DSK 60%  ↓120K ↑18K")
        self.assertEqual(
            format_tray_label(snap, "detailed", show_net=True),
            "CPU 15% | RAM 4.0G/8.0G | DSK 300G/500G | ↓120K/s ↑18K/s",
        )
        self.assertEqual(format_tray_label(snap, "icon-only"), "")

    def test_parse_proc_net_dev_and_format_rate(self) -> None:
        parsed = parse_proc_net_dev(SAMPLE_PROC_NET_DEV)
        self.assertEqual(sorted(parsed.keys()), ["enp0s25", "wlp3s0"])
        self.assertEqual(parsed["wlp3s0"].rx_bytes, 1048576)
        self.assertEqual(parsed["wlp3s0"].tx_bytes, 524288)

        self.assertEqual(format_rate(0.0), "0 B/s")
        self.assertEqual(format_rate(0.0, short=True, compact_unit=True), "0K")
        self.assertEqual(format_rate(512.0, short=True), "512B/s")
        self.assertEqual(format_rate(42 * 1024.0, short=True), "42K/s")
        self.assertEqual(format_rate(3.2 * 1024**2, short=True), "3.2M/s")
        self.assertEqual(format_rate(3.2 * 1024**2, short=False), "3.2 MiB/s")

    def test_live_collector_and_history(self) -> None:
        collector = SystemMetricsCollector(history_size=3)
        for _ in range(5):
            snap = collector.collect()
            self.assertGreaterEqual(snap.cpu.percent, 0.0)
            self.assertLessEqual(snap.cpu.percent, 100.0)
            self.assertGreater(snap.memory.total_bytes, 0)
            self.assertGreater(len(snap.disks), 0)
            self.assertGreaterEqual(snap.network.rx_bytes_per_sec, 0.0)
            self.assertGreaterEqual(snap.network.tx_bytes_per_sec, 0.0)
            self.assertGreater(snap.processes.total_count, 0)
            self.assertGreater(len(snap.processes.processes), 0)
        self.assertEqual(len(collector.history.cpu), 3)
        self.assertEqual(len(collector.history.ram), 3)
        self.assertEqual(len(collector.history.disk), 3)
        self.assertEqual(len(collector.history.net_rx), 3)
        self.assertEqual(len(collector.history.net_tx), 3)


if __name__ == "__main__":
    unittest.main()
