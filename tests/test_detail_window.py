"""Unit tests for the GTK3/Cairo detail window rendering & process table helpers."""

from types import SimpleNamespace
import unittest

import cairo

from tray_monitor.detail_window import (
    CSS_STYLE,
    DualSparklineChart,
    SparklineChart,
    filter_and_sort_processes,
)
from tray_monitor.metrics import ProcessInfo


class TestDetailWindowCairo(unittest.TestCase):
    def test_css_is_non_empty_utf8(self) -> None:
        text = CSS_STYLE.decode("utf-8")
        self.assertIn(".rm-card", text)
        self.assertIn("level-crit", text)
        self.assertIn(".rm-proc-tree", text)
        self.assertIn("#111214", text)
        self.assertIn("#ff5c1f", text)

    def test_sparkline_cairo_rendering(self) -> None:
        """Verify SparklineChart._on_draw renders cleanly onto a Cairo ImageSurface."""
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 320, 72)
        cr = cairo.Context(surface)

        chart = SparklineChart.__new__(SparklineChart)
        chart._line_rgb = (0.22, 0.74, 0.97)
        chart._maxlen = 60
        chart.get_allocation = lambda: SimpleNamespace(width=320, height=72)

        chart._samples = []
        self.assertFalse(SparklineChart._on_draw(chart, None, cr))

        chart._samples = [42.0]
        self.assertFalse(SparklineChart._on_draw(chart, None, cr))

        chart._samples = [-5.0, 0.0, 25.0, 50.0, 75.0, 100.0, 115.0] * 5
        self.assertFalse(SparklineChart._on_draw(chart, None, cr))

        buf = bytes(surface.get_data())
        self.assertGreater(sum(1 for b in buf if b != 0), 1000)

    def test_dual_sparkline_cairo_rendering(self) -> None:
        """Verify DualSparklineChart renders RX/TX curves onto a Cairo ImageSurface."""
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 320, 72)
        cr = cairo.Context(surface)

        chart = DualSparklineChart.__new__(DualSparklineChart)
        chart._rx_rgb = (0.22, 0.74, 0.97)
        chart._tx_rgb = (0.96, 0.62, 0.04)
        chart._maxlen = 60
        chart.get_allocation = lambda: SimpleNamespace(width=320, height=72)

        chart._rx_samples = [0.0, 12_000.0, 150_000.0, 2_400_000.0, 900_000.0]
        chart._tx_samples = [0.0, 4_000.0, 60_000.0, 320_000.0, 180_000.0]
        self.assertFalse(DualSparklineChart._on_draw(chart, None, cr))

        buf = bytes(surface.get_data())
        self.assertGreater(sum(1 for b in buf if b != 0), 1000)

    def test_filter_and_sort_processes(self) -> None:
        procs = [
            ProcessInfo(300, "firefox", "alice", "R", 25.0, 800_000_000, 10.0, 40, "/usr/bin/firefox"),
            ProcessInfo(100, "python3", "bob", "S", 5.0, 200_000_000, 2.5, 2, "python3 server.py"),
            ProcessInfo(200, "code", "alice", "S", 12.0, 1_500_000_000, 18.0, 20, "/usr/bin/code --gpu"),
        ]
        self.assertEqual([p.pid for p in filter_and_sort_processes(procs, sort_by="cpu")], [300, 200, 100])
        self.assertEqual([p.pid for p in filter_and_sort_processes(procs, sort_by="memory")], [200, 300, 100])
        self.assertEqual([p.pid for p in filter_and_sort_processes(procs, sort_by="pid")], [100, 200, 300])
        self.assertEqual([p.pid for p in filter_and_sort_processes(procs, sort_by="name")], [200, 300, 100])

        # Filter by cmdline, user, PID
        self.assertEqual([p.pid for p in filter_and_sort_processes(procs, query="server.py")], [100])
        self.assertEqual([p.pid for p in filter_and_sort_processes(procs, query="alice", sort_by="memory")], [200, 300])
        self.assertEqual([p.pid for p in filter_and_sort_processes(procs, query="300")], [300])
        self.assertEqual(len(filter_and_sort_processes(procs, limit=2)), 2)


if __name__ == "__main__":
    unittest.main()
