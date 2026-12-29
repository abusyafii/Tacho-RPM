"""Unit tests for the GTK3/Cairo detail window rendering logic."""

from types import SimpleNamespace
import unittest

import cairo

from tray_monitor.detail_window import CSS_STYLE, DualSparklineChart, SparklineChart


class TestDetailWindowCairo(unittest.TestCase):
    def test_css_is_non_empty_utf8(self) -> None:
        text = CSS_STYLE.decode("utf-8")
        self.assertIn(".rm-card", text)
        self.assertIn("level-crit", text)

    def test_sparkline_cairo_rendering(self) -> None:
        """Verify SparklineChart._on_draw renders cleanly onto a Cairo ImageSurface."""
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 320, 72)
        cr = cairo.Context(surface)

        # Create a lightweight harness invoking SparklineChart._on_draw without needing X11/Wayland
        chart = SparklineChart.__new__(SparklineChart)
        chart._line_rgb = (0.22, 0.74, 0.97)
        chart._maxlen = 60
        chart.get_allocation = lambda: SimpleNamespace(width=320, height=72)

        # 0 samples (should draw background & grid cleanly without raising)
        chart._samples = []
        self.assertFalse(SparklineChart._on_draw(chart, None, cr))

        # 1 sample
        chart._samples = [42.0]
        self.assertFalse(SparklineChart._on_draw(chart, None, cr))

        # Full rolling history with out-of-range clamping check
        chart._samples = [-5.0, 0.0, 25.0, 50.0, 75.0, 100.0, 115.0] * 5
        self.assertFalse(SparklineChart._on_draw(chart, None, cr))

        # Verify actual non-zero pixels were drawn onto the Cairo surface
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


if __name__ == "__main__":
    unittest.main()
