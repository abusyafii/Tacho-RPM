"""Unit tests for dynamic tray icon renderer, caching, and ARGB32 serialization."""

import os
import tempfile
import unittest
from PIL import Image

from tray_monitor.icon_renderer import (
    COLOR_CRIT,
    COLOR_OK,
    COLOR_WARN,
    format_progress_bar,
    render_icon_pixmaps,
    render_menu_gauge_png,
    render_menu_logo_png,
    render_menu_net_png,
    render_menu_proc_png,
    render_tray_image,
    rgba_image_to_argb32_bytes,
    save_static_app_icon,
    usage_color_hex,
    usage_color_rgba,
)


class TestIconRenderer(unittest.TestCase):
    def test_usage_color_thresholds(self) -> None:
        self.assertEqual(usage_color_rgba(0.0), COLOR_OK)
        self.assertEqual(usage_color_rgba(59.9), COLOR_OK)
        self.assertEqual(usage_color_rgba(60.0), COLOR_WARN)
        self.assertEqual(usage_color_rgba(84.9), COLOR_WARN)
        self.assertEqual(usage_color_rgba(85.0), COLOR_CRIT)
        self.assertEqual(usage_color_rgba(100.0), COLOR_CRIT)
        self.assertEqual(usage_color_hex(90.0), "#ef4444")

    def test_rgba_to_argb32_byte_order(self) -> None:
        img = Image.new("RGBA", (2, 1), (0, 0, 0, 0))
        img.putpixel((0, 0), (10, 20, 30, 40))   # R=10, G=20, B=30, A=40
        img.putpixel((1, 0), (255, 128, 64, 200))
        raw = rgba_image_to_argb32_bytes(img)
        self.assertEqual(raw, bytes([40, 10, 20, 30, 200, 255, 128, 64]))

    def test_render_tray_image_and_pixmaps_cached(self) -> None:
        for vals in [(0.0, 0.0, 0.0), (25.0, 65.0, 92.0), (100.0, 100.0, 100.0)]:
            img = render_tray_image(*vals, size=24)
            self.assertEqual(img.size, (24, 24))
            self.assertEqual(img.mode, "RGBA")

        p_a = render_icon_pixmaps(30.1, 20.0, 50.0, sizes=(24, 48))
        p_b = render_icon_pixmaps(30.4, 20.0, 50.0, sizes=(24, 48))
        self.assertEqual(p_a, p_b)
        self.assertEqual(len(p_a), 2)
        self.assertEqual(p_a[0][0], 24)
        self.assertEqual(len(p_a[0][2]), 24 * 24 * 4)
        self.assertEqual(p_a[1][0], 48)
        self.assertEqual(len(p_a[1][2]), 48 * 48 * 4)

        # Custom critical threshold triggers distinct red accent pixmaps
        p_norm = render_icon_pixmaps(75.0, 20.0, 20.0, sizes=(24,), cpu_crit=85.0)
        p_crit = render_icon_pixmaps(75.0, 20.0, 20.0, sizes=(24,), cpu_crit=70.0)
        self.assertNotEqual(p_norm, p_crit)

    def test_save_static_app_icon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "icon.png")
            save_static_app_icon(out, size=64)
            self.assertTrue(os.path.isfile(out))
            with Image.open(out) as loaded:
                self.assertEqual(loaded.size, (64, 64))
                self.assertEqual(loaded.format, "PNG")

    def test_menu_icons_and_progress_bar(self) -> None:
        for pct in (0.0, 24.0, 68.0, 92.0, 100.0):
            data = render_menu_gauge_png(pct)
            self.assertTrue(data.startswith(b"\x89PNG"))
        self.assertTrue(render_menu_logo_png().startswith(b"\x89PNG"))
        idle_net = render_menu_net_png(0.0, 0.0)
        active_net = render_menu_net_png(50_000.0, 20_000.0)
        self.assertTrue(idle_net.startswith(b"\x89PNG"))
        self.assertTrue(active_net.startswith(b"\x89PNG"))
        self.assertNotEqual(idle_net, active_net)

        proc_ok = render_menu_proc_png(5.0)
        proc_crit = render_menu_proc_png(80.0)
        self.assertTrue(proc_ok.startswith(b"\x89PNG"))
        self.assertTrue(proc_crit.startswith(b"\x89PNG"))
        self.assertNotEqual(proc_ok, proc_crit)

        self.assertEqual(format_progress_bar(0.0, width=10), "░░░░░░░░░░")
        self.assertEqual(format_progress_bar(50.0, width=10), "█████░░░░░")
        self.assertEqual(format_progress_bar(100.0, width=10), "██████████")


if __name__ == "__main__":
    unittest.main()
