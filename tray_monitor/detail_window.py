"""GTK 3 + Cairo live resource & process monitor detail window.

Opened on demand from the tray dropdown menu ("Dashboard" / live metric rows)
or via the `--window` / `--processes` CLI flags. Closing the window hides it
without exiting the tray monitor.
"""

from __future__ import annotations

import os
import signal
from typing import Callable, List, Optional, Sequence, Tuple

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk, Pango  # noqa: E402

from . import __app_name__, __app_subtitle__, __version__
from .metrics import (
    MetricsHistory,
    ProcessInfo,
    ResourceSnapshot,
    format_bytes,
    format_rate,
    send_process_signal,
)


CSS_STYLE = b"""
/* Tacho Carbon theme - aligned with the Matte Obsidian + Signal Orange logo */
window.rm-window {
    background-color: #111214;
    color: #f2f5f7;
}
headerbar.rm-header {
    background-color: #16181c;
    background-image: none;
    border-bottom: 1px solid #2a2d34;
    color: #f2f5f7;
    box-shadow: none;
}
headerbar.rm-header stackswitcher button {
    background-color: #111214;
    background-image: none;
    border: 1px solid #2a2d34;
    color: #9ca3af;
    box-shadow: none;
}
headerbar.rm-header stackswitcher button:checked {
    background-color: #ff5c1f;
    border-color: #ff5c1f;
    color: #ffffff;
}
.rm-card {
    background-color: #1a1c20;
    border: 1px solid #2a2d34;
    border-radius: 10px;
    padding: 12px 14px;
}
.rm-section-title {
    font-weight: 700;
    font-size: 13px;
    color: #9ca3af;
}
.rm-big-value {
    font-weight: 800;
    font-size: 20px;
    color: #f2f5f7;
}
.rm-meta {
    font-size: 12px;
    color: #9ca3af;
}
.rm-disk-title {
    font-weight: 600;
    font-size: 12px;
    color: #f2f5f7;
}
.rm-core-label {
    font-size: 11px;
    color: #d1d5db;
}
.rm-proc-tree {
    background-color: #131518;
    color: #f2f5f7;
    font-size: 12px;
}
.rm-proc-tree:selected {
    background-color: #ff5c1f;
    color: #ffffff;
}
button.rm-btn-warn {
    background-color: #d97706;
    background-image: none;
    border: 1px solid #b45309;
    color: #ffffff;
    border-radius: 6px;
}
button.rm-btn-warn:hover {
    background-color: #b45309;
}
button.rm-btn-danger {
    background-color: #dc2626;
    background-image: none;
    border: 1px solid #b91c1c;
    color: #ffffff;
    border-radius: 6px;
}
button.rm-btn-danger:hover {
    background-color: #b91c1c;
}
progressbar trough {
    min-height: 7px;
    border-radius: 4px;
    background-color: #111214;
    border: 1px solid #2a2d34;
    box-shadow: none;
}
progressbar progress {
    min-height: 7px;
    border-radius: 4px;
    border: none;
    background-image: none;
    box-shadow: none;
}
progressbar.level-ok progress {
    background-color: #22c55e;
}
progressbar.level-warn progress {
    background-color: #f59e0b;
}
progressbar.level-crit progress {
    background-color: #ef4444;
}
progressbar.level-swap progress {
    background-color: #a855f7;
}
"""

PROCESS_SORT_MODES = ("cpu", "memory", "pid", "name")


def filter_and_sort_processes(
    processes: Sequence[ProcessInfo],
    query: str = "",
    sort_by: str = "cpu",
    limit: int = 200,
) -> List[ProcessInfo]:
    """Filter processes by case-insensitive substring match and sort by the chosen metric."""
    needle = query.strip().lower()
    if needle:
        filtered = [
            p
            for p in processes
            if needle in p.name.lower()
            or needle in p.cmdline.lower()
            or needle in p.user.lower()
            or needle in str(p.pid)
        ]
    else:
        filtered = list(processes)

    if sort_by == "memory":
        filtered.sort(key=lambda p: (p.memory_bytes, p.cpu_percent, -p.pid), reverse=True)
    elif sort_by == "pid":
        filtered.sort(key=lambda p: p.pid)
    elif sort_by == "name":
        filtered.sort(key=lambda p: (p.name.lower(), p.pid))
    else:
        filtered.sort(key=lambda p: (p.cpu_percent, p.memory_bytes, -p.pid), reverse=True)

    if limit > 0:
        return filtered[:limit]
    return filtered


def _apply_level_class(bar: Gtk.ProgressBar, percent: float, override: Optional[str] = None) -> None:
    ctx = bar.get_style_context()
    for cls in ("level-ok", "level-warn", "level-crit", "level-swap"):
        ctx.remove_class(cls)
    if override:
        ctx.add_class(override)
    elif percent >= 85.0:
        ctx.add_class("level-crit")
    elif percent >= 60.0:
        ctx.add_class("level-warn")
    else:
        ctx.add_class("level-ok")


class SparklineChart(Gtk.DrawingArea):
    """Smooth Cairo rolling area/line graph for 0..100% resource history."""

    def __init__(self, line_rgb: Tuple[float, float, float], maxlen: int = 60) -> None:
        super().__init__()
        self._line_rgb = line_rgb
        self._maxlen = maxlen
        self._samples: List[float] = []
        self.set_size_request(-1, 68)
        self.connect("draw", self._on_draw)

    def set_samples(self, samples: Sequence[float]) -> None:
        self._samples = list(samples)
        self.queue_draw()

    def _on_draw(self, _widget: Gtk.Widget, cr: cairo.Context) -> bool:
        alloc = self.get_allocation()
        w = max(1, alloc.width)
        h = max(1, alloc.height)
        pad_x = 4.0
        pad_y = 6.0
        plot_w = max(1.0, w - 2 * pad_x)
        plot_h = max(1.0, h - 2 * pad_y)

        # Rounded dark chart background (Tacho Carbon #131518 / border #2a2d34)
        r = 6.0
        cr.new_sub_path()
        cr.arc(w - r, r, r, -1.5708, 0)
        cr.arc(w - r, h - r, r, 0, 1.5708)
        cr.arc(r, h - r, r, 1.5708, 3.1416)
        cr.arc(r, r, r, 3.1416, 4.7124)
        cr.close_path()
        cr.set_source_rgba(0.075, 0.082, 0.094, 1.0)
        cr.fill_preserve()
        cr.set_source_rgba(0.165, 0.176, 0.204, 0.9)
        cr.set_line_width(1.0)
        cr.stroke()

        # Subtle horizontal grid lines (25%, 50%, 75%)
        cr.set_source_rgba(0.612, 0.639, 0.686, 0.16)
        cr.set_line_width(1.0)
        for frac in (0.25, 0.5, 0.75):
            gy = pad_y + plot_h * (1.0 - frac)
            cr.move_to(pad_x, gy)
            cr.line_to(w - pad_x, gy)
            cr.stroke()

        if len(self._samples) < 2:
            return False

        count = len(self._samples)
        step = plot_w / max(1, self._maxlen - 1)
        start_x = pad_x + plot_w - (count - 1) * step

        points = []
        for idx, val in enumerate(self._samples):
            clamped = max(0.0, min(100.0, val))
            px = start_x + idx * step
            py = pad_y + plot_h * (1.0 - clamped / 100.0)
            points.append((px, py))

        red, green, blue = self._line_rgb

        # Gradient fill under curve
        grad = cairo.LinearGradient(0, pad_y, 0, pad_y + plot_h)
        grad.add_color_stop_rgba(0.0, red, green, blue, 0.35)
        grad.add_color_stop_rgba(1.0, red, green, blue, 0.03)

        cr.move_to(points[0][0], pad_y + plot_h)
        for px, py in points:
            cr.line_to(px, py)
        cr.line_to(points[-1][0], pad_y + plot_h)
        cr.close_path()
        cr.set_source(grad)
        cr.fill()

        # Crisp line stroke
        cr.move_to(points[0][0], points[0][1])
        for px, py in points[1:]:
            cr.line_to(px, py)
        cr.set_source_rgba(red, green, blue, 0.95)
        cr.set_line_width(2.0)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.stroke()

        # Latest point dot
        lx, ly = points[-1]
        cr.arc(lx, ly, 3.0, 0, 6.2832)
        cr.set_source_rgba(red, green, blue, 1.0)
        cr.fill()
        return False


class DualSparklineChart(Gtk.DrawingArea):
    """Auto-scaling Cairo dual-series chart for live Download (RX) & Upload (TX) rates."""

    def __init__(
        self,
        rx_rgb: Tuple[float, float, float] = (0.220, 0.741, 0.973),
        tx_rgb: Tuple[float, float, float] = (1.0, 0.361, 0.122),
        maxlen: int = 60,
    ) -> None:
        super().__init__()
        self._rx_rgb = rx_rgb
        self._tx_rgb = tx_rgb
        self._maxlen = maxlen
        self._rx_samples: List[float] = []
        self._tx_samples: List[float] = []
        self.set_size_request(-1, 68)
        self.connect("draw", self._on_draw)

    def set_samples(self, rx_samples: Sequence[float], tx_samples: Sequence[float]) -> None:
        self._rx_samples = list(rx_samples)
        self._tx_samples = list(tx_samples)
        self.queue_draw()

    def _draw_series(
        self,
        cr: cairo.Context,
        samples: Sequence[float],
        rgb: Tuple[float, float, float],
        max_val: float,
        pad_x: float,
        pad_y: float,
        plot_w: float,
        plot_h: float,
    ) -> None:
        if len(samples) < 2:
            return
        count = len(samples)
        step = plot_w / max(1, self._maxlen - 1)
        start_x = pad_x + plot_w - (count - 1) * step

        points = []
        for idx, val in enumerate(samples):
            frac = max(0.0, min(1.0, val / max_val))
            px = start_x + idx * step
            py = pad_y + plot_h * (1.0 - frac)
            points.append((px, py))

        red, green, blue = rgb
        grad = cairo.LinearGradient(0, pad_y, 0, pad_y + plot_h)
        grad.add_color_stop_rgba(0.0, red, green, blue, 0.28)
        grad.add_color_stop_rgba(1.0, red, green, blue, 0.02)

        cr.move_to(points[0][0], pad_y + plot_h)
        for px, py in points:
            cr.line_to(px, py)
        cr.line_to(points[-1][0], pad_y + plot_h)
        cr.close_path()
        cr.set_source(grad)
        cr.fill()

        cr.move_to(points[0][0], points[0][1])
        for px, py in points[1:]:
            cr.line_to(px, py)
        cr.set_source_rgba(red, green, blue, 0.95)
        cr.set_line_width(1.9)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.stroke()

        lx, ly = points[-1]
        cr.arc(lx, ly, 2.8, 0, 6.2832)
        cr.set_source_rgba(red, green, blue, 1.0)
        cr.fill()

    def _on_draw(self, _widget: Gtk.Widget, cr: cairo.Context) -> bool:
        alloc = self.get_allocation()
        w = max(1, alloc.width)
        h = max(1, alloc.height)
        pad_x = 4.0
        pad_y = 6.0
        plot_w = max(1.0, w - 2 * pad_x)
        plot_h = max(1.0, h - 2 * pad_y)

        # Rounded dark chart background (Tacho Carbon #131518 / border #2a2d34)
        r = 6.0
        cr.new_sub_path()
        cr.arc(w - r, r, r, -1.5708, 0)
        cr.arc(w - r, h - r, r, 0, 1.5708)
        cr.arc(r, h - r, r, 1.5708, 3.1416)
        cr.arc(r, r, r, 3.1416, 4.7124)
        cr.close_path()
        cr.set_source_rgba(0.075, 0.082, 0.094, 1.0)
        cr.fill_preserve()
        cr.set_source_rgba(0.165, 0.176, 0.204, 0.9)
        cr.set_line_width(1.0)
        cr.stroke()

        # Subtle horizontal grid lines
        cr.set_source_rgba(0.612, 0.639, 0.686, 0.16)
        cr.set_line_width(1.0)
        for frac in (0.25, 0.5, 0.75):
            gy = pad_y + plot_h * (1.0 - frac)
            cr.move_to(pad_x, gy)
            cr.line_to(w - pad_x, gy)
            cr.stroke()

        # Auto-scale ceiling (minimum 16 KiB/s so idle noise doesn't look maxed out)
        peak = max(
            max(self._rx_samples, default=0.0),
            max(self._tx_samples, default=0.0),
            16.0 * 1024.0,
        )
        max_val = peak * 1.15

        self._draw_series(cr, self._rx_samples, self._rx_rgb, max_val, pad_x, pad_y, plot_w, plot_h)
        self._draw_series(cr, self._tx_samples, self._tx_rgb, max_val, pad_x, pad_y, plot_w, plot_h)
        return False


class DetailMonitorWindow(Gtk.Window):
    """Live GTK3 window with Resources & Processes Monitor tabs."""

    def __init__(
        self,
        icon_path: Optional[str] = None,
        on_refresh_request: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(title=f"{__app_name__} — {__app_subtitle__}")
        self._on_refresh_request = on_refresh_request
        self._core_bars: List[Tuple[Gtk.Label, Gtk.ProgressBar]] = []
        self._disk_signature: Tuple[str, ...] = ()
        self._disk_rows: List[Tuple[Gtk.Label, Gtk.ProgressBar, Gtk.Label]] = []
        self._net_signature: Tuple[str, ...] = ()
        self._net_rows: List[Tuple[Gtk.Label, Gtk.Label]] = []
        self._last_snapshot: Optional[ResourceSnapshot] = None
        self._proc_query: str = ""
        self._proc_sort_by: str = "cpu"
        self._selected_pid: Optional[int] = None
        self._selected_proc_name: str = ""

        self._install_css()
        self.get_style_context().add_class("rm-window")
        self.set_default_size(680, 680)
        self.set_border_width(10)
        self.set_position(Gtk.WindowPosition.CENTER)

        if icon_path and os.path.exists(icon_path):
            try:
                self.set_icon_from_file(icon_path)
            except Exception:
                pass

        # Stack for Resources / Processes tabs
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_transition_duration(150)

        # HeaderBar with StackSwitcher
        header = Gtk.HeaderBar()
        header.get_style_context().add_class("rm-header")
        header.set_show_close_button(True)
        header.props.title = __app_name__
        header.props.subtitle = f"{__app_subtitle__} (v{__version__})"

        switcher = Gtk.StackSwitcher()
        switcher.set_stack(self._stack)
        header.set_custom_title(switcher)

        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        refresh_btn.set_tooltip_text("Refresh now")
        refresh_btn.connect("clicked", self._on_refresh_clicked)
        header.pack_end(refresh_btn)
        self.set_titlebar(header)

        # Hide on close instead of terminating the tray daemon
        self.connect("delete-event", self._on_delete_event)

        # Build Tabs
        resources_page = self._build_resources_page()
        processes_page = self._build_processes_page()

        self._stack.add_titled(resources_page, "resources", "Resources")
        self._stack.add_titled(processes_page, "processes", "Processes")
        self.add(self._stack)

        self.show_all()
        self.hide()

    def _build_resources_page(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        scroll.add(main_box)

        # --- CPU Card ---
        cpu_card = self._make_card()
        cpu_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cpu_title = Gtk.Label(label="CPU")
        cpu_title.set_xalign(0.0)
        cpu_title.get_style_context().add_class("rm-section-title")
        self._cpu_value = Gtk.Label(label="0.0%")
        self._cpu_value.get_style_context().add_class("rm-big-value")
        cpu_head.pack_start(cpu_title, True, True, 0)
        cpu_head.pack_end(self._cpu_value, False, False, 0)
        cpu_card.pack_start(cpu_head, False, False, 0)

        self._cpu_meta = Gtk.Label(label="Load avg: —")
        self._cpu_meta.set_xalign(0.0)
        self._cpu_meta.get_style_context().add_class("rm-meta")
        cpu_card.pack_start(self._cpu_meta, False, False, 0)

        self._cpu_chart = SparklineChart(line_rgb=(1.0, 0.361, 0.122))
        cpu_card.pack_start(self._cpu_chart, False, False, 4)

        self._cores_grid = Gtk.Grid()
        self._cores_grid.set_column_spacing(12)
        self._cores_grid.set_row_spacing(6)
        self._cores_grid.set_column_homogeneous(True)
        cpu_card.pack_start(self._cores_grid, False, False, 2)
        main_box.pack_start(cpu_card, False, False, 0)

        # --- RAM & Swap Card ---
        ram_card = self._make_card()
        ram_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ram_title = Gtk.Label(label="RAM & SWAP")
        ram_title.set_xalign(0.0)
        ram_title.get_style_context().add_class("rm-section-title")
        self._ram_value = Gtk.Label(label="0.0%")
        self._ram_value.get_style_context().add_class("rm-big-value")
        ram_head.pack_start(ram_title, True, True, 0)
        ram_head.pack_end(self._ram_value, False, False, 0)
        ram_card.pack_start(ram_head, False, False, 0)

        self._ram_meta = Gtk.Label(label="Used: —")
        self._ram_meta.set_xalign(0.0)
        self._ram_meta.get_style_context().add_class("rm-meta")
        ram_card.pack_start(self._ram_meta, False, False, 0)

        self._ram_chart = SparklineChart(line_rgb=(0.220, 0.741, 0.973))
        ram_card.pack_start(self._ram_chart, False, False, 4)

        self._ram_bar = Gtk.ProgressBar()
        ram_card.pack_start(self._ram_bar, False, False, 2)

        self._swap_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._swap_label = Gtk.Label(label="Swap: —")
        self._swap_label.set_xalign(0.0)
        self._swap_label.get_style_context().add_class("rm-meta")
        self._swap_bar = Gtk.ProgressBar()
        self._swap_box.pack_start(self._swap_label, False, False, 0)
        self._swap_box.pack_start(self._swap_bar, False, False, 0)
        ram_card.pack_start(self._swap_box, False, False, 4)
        main_box.pack_start(ram_card, False, False, 0)

        # --- Storage Card ---
        disk_card = self._make_card()
        disk_title = Gtk.Label(label="STORAGE")
        disk_title.set_xalign(0.0)
        disk_title.get_style_context().add_class("rm-section-title")
        disk_card.pack_start(disk_title, False, False, 0)

        self._disk_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        disk_card.pack_start(self._disk_list_box, False, False, 4)
        main_box.pack_start(disk_card, False, False, 0)

        # --- Network Card ---
        net_card = self._make_card()
        net_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        net_title = Gtk.Label(label="NETWORK")
        net_title.set_xalign(0.0)
        net_title.get_style_context().add_class("rm-section-title")
        self._net_value = Gtk.Label(label="↓0 B/s  ↑0 B/s")
        self._net_value.get_style_context().add_class("rm-big-value")
        net_head.pack_start(net_title, True, True, 0)
        net_head.pack_end(self._net_value, False, False, 0)
        net_card.pack_start(net_head, False, False, 0)

        self._net_meta = Gtk.Label(label="Total: —")
        self._net_meta.set_xalign(0.0)
        self._net_meta.get_style_context().add_class("rm-meta")
        net_card.pack_start(self._net_meta, False, False, 0)

        self._net_chart = DualSparklineChart()
        net_card.pack_start(self._net_chart, False, False, 4)

        self._net_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        net_card.pack_start(self._net_list_box, False, False, 2)
        main_box.pack_start(net_card, False, False, 0)

        return scroll

    def _build_processes_page(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)

        # Summary + filter card
        top_card = self._make_card()
        self._proc_summary_lbl = Gtk.Label(label="Processes: —")
        self._proc_summary_lbl.set_xalign(0.0)
        self._proc_summary_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._proc_summary_lbl.get_style_context().add_class("rm-meta")
        top_card.pack_start(self._proc_summary_lbl, False, False, 0)

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._proc_search = Gtk.SearchEntry()
        self._proc_search.set_placeholder_text("Filter by name, command, user, or PID...")
        self._proc_search.connect("search-changed", self._on_proc_search_changed)
        controls.pack_start(self._proc_search, True, True, 0)

        self._proc_sort_combo = Gtk.ComboBoxText()
        self._proc_sort_combo.append("cpu", "Sort: CPU %")
        self._proc_sort_combo.append("memory", "Sort: Memory")
        self._proc_sort_combo.append("pid", "Sort: PID")
        self._proc_sort_combo.append("name", "Sort: Name")
        self._proc_sort_combo.set_active_id("cpu")
        self._proc_sort_combo.connect("changed", self._on_proc_sort_changed)
        controls.pack_end(self._proc_sort_combo, False, False, 0)

        top_card.pack_start(controls, False, False, 2)
        page.pack_start(top_card, False, False, 0)

        # Process TreeView inside ScrolledWindow
        # Columns: pid, name, user, state, cpu_str, mem_str, mem_pct_str, threads, cmdline
        self._proc_store = Gtk.ListStore(int, str, str, str, str, str, str, int, str)
        self._proc_tree = Gtk.TreeView(model=self._proc_store)
        self._proc_tree.set_headers_visible(True)
        self._proc_tree.set_enable_search(False)
        self._proc_tree.get_style_context().add_class("rm-proc-tree")

        col_specs = [
            ("PID", 0, 62, 1.0, False, "pid"),
            ("Process", 1, 130, 0.0, False, "name"),
            ("User", 2, 82, 0.0, False, None),
            ("St", 3, 34, 0.5, False, None),
            ("CPU %", 4, 68, 1.0, False, "cpu"),
            ("Memory", 5, 82, 1.0, False, "memory"),
            ("RAM %", 6, 62, 1.0, False, "memory"),
            ("Thr", 7, 42, 1.0, False, None),
            ("Command", 8, 180, 0.0, True, None),
        ]
        for title, col_idx, width, xalign, expand, sort_key in col_specs:
            renderer = Gtk.CellRendererText()
            renderer.set_property("xalign", xalign)
            if col_idx in (1, 8):
                renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            column = Gtk.TreeViewColumn(title, renderer, text=col_idx)
            column.set_resizable(True)
            column.set_min_width(width)
            column.set_expand(expand)
            if sort_key is not None:
                column.set_clickable(True)
                column.connect("clicked", self._on_proc_column_clicked, sort_key)
            self._proc_tree.append_column(column)

        selection = self._proc_tree.get_selection()
        selection.set_mode(Gtk.SelectionMode.SINGLE)
        selection.connect("changed", self._on_proc_selection_changed)

        tree_scroll = Gtk.ScrolledWindow()
        tree_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        tree_scroll.set_vexpand(True)
        tree_scroll.add(self._proc_tree)

        table_card = self._make_card()
        table_card.pack_start(tree_scroll, True, True, 0)
        page.pack_start(table_card, True, True, 0)

        # Action footer
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._proc_status_lbl = Gtk.Label(label="Select a process to inspect or manage.")
        self._proc_status_lbl.set_xalign(0.0)
        self._proc_status_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._proc_status_lbl.get_style_context().add_class("rm-meta")
        footer.pack_start(self._proc_status_lbl, True, True, 0)

        self._term_btn = Gtk.Button(label="Terminate")
        self._term_btn.set_tooltip_text("Send SIGTERM to selected process")
        self._term_btn.get_style_context().add_class("rm-btn-warn")
        self._term_btn.set_sensitive(False)
        self._term_btn.connect("clicked", self._on_signal_clicked, signal.SIGTERM, "Terminate (SIGTERM)")
        footer.pack_end(self._term_btn, False, False, 0)

        self._kill_btn = Gtk.Button(label="Force Kill")
        self._kill_btn.set_tooltip_text("Send SIGKILL to selected process")
        self._kill_btn.get_style_context().add_class("rm-btn-danger")
        self._kill_btn.set_sensitive(False)
        self._kill_btn.connect("clicked", self._on_signal_clicked, signal.SIGKILL, "Force Kill (SIGKILL)")
        footer.pack_end(self._kill_btn, False, False, 0)

        page.pack_start(footer, False, False, 0)
        return page

    @staticmethod
    def _install_css() -> None:
        screen = Gdk.Screen.get_default()
        if screen is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS_STYLE)
        Gtk.StyleContext.add_provider_for_screen(
            screen,
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    @staticmethod
    def _make_card() -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.get_style_context().add_class("rm-card")
        return box

    def _on_delete_event(self, _widget: Gtk.Widget, _event: Gdk.Event) -> bool:
        self.hide()
        return True

    def _on_refresh_clicked(self, _btn: Gtk.Button) -> None:
        if self._on_refresh_request is not None:
            self._on_refresh_request()

    def _on_proc_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._proc_query = entry.get_text() or ""
        if self._last_snapshot is not None:
            self._update_processes_view(self._last_snapshot)

    def _on_proc_sort_changed(self, combo: Gtk.ComboBoxText) -> None:
        active = combo.get_active_id()
        if active in PROCESS_SORT_MODES:
            self._proc_sort_by = active
            if self._last_snapshot is not None:
                self._update_processes_view(self._last_snapshot)

    def _on_proc_column_clicked(self, _col: Gtk.TreeViewColumn, sort_key: str) -> None:
        if sort_key in PROCESS_SORT_MODES:
            self._proc_sort_by = sort_key
            self._proc_sort_combo.set_active_id(sort_key)

    def _on_proc_selection_changed(self, selection: Gtk.TreeSelection) -> None:
        model, tree_iter = selection.get_selected()
        if tree_iter is not None:
            pid = int(model.get_value(tree_iter, 0))
            name = str(model.get_value(tree_iter, 1))
            self._selected_pid = pid
            self._selected_proc_name = name
            can_signal = pid > 1 and pid != os.getpid()
            self._term_btn.set_sensitive(can_signal)
            self._kill_btn.set_sensitive(can_signal)
            self._proc_status_lbl.set_text(f"Selected: PID {pid} ({name})")
        else:
            self._selected_pid = None
            self._selected_proc_name = ""
            self._term_btn.set_sensitive(False)
            self._kill_btn.set_sensitive(False)

    def _on_signal_clicked(self, _btn: Gtk.Button, sig: int, action_label: str) -> None:
        if self._selected_pid is None:
            return
        pid = self._selected_pid
        name = self._selected_proc_name

        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=Gtk.DialogFlags.MODAL,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.OK_CANCEL,
            text=f"{action_label} process '{name}' (PID {pid})?",
        )
        dialog.format_secondary_text(
            "Unsaved work in this process may be lost."
            if sig == signal.SIGKILL
            else "The process will be asked to exit gracefully."
        )
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return

        ok, msg = send_process_signal(pid, sig)
        self._proc_status_lbl.set_text(msg)
        if ok and self._on_refresh_request is not None:
            self._on_refresh_request()

    def present_window(self, tab: Optional[str] = None) -> None:
        if tab in ("resources", "processes"):
            self._stack.set_visible_child_name(tab)
        self.show_all()
        self.present()

    def _ensure_core_bars(self, count: int) -> None:
        if len(self._core_bars) == count:
            return
        for child in self._cores_grid.get_children():
            self._cores_grid.remove(child)
        self._core_bars.clear()

        cols = 2 if count <= 8 else 4
        for idx in range(count):
            cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            lbl = Gtk.Label(label=f"Core {idx}: 0%")
            lbl.set_xalign(0.0)
            lbl.get_style_context().add_class("rm-core-label")
            bar = Gtk.ProgressBar()
            cell.pack_start(lbl, False, False, 0)
            cell.pack_start(bar, False, False, 0)
            self._cores_grid.attach(cell, idx % cols, idx // cols, 1, 1)
            self._core_bars.append((lbl, bar))
        self._cores_grid.show_all()

    def _ensure_disk_rows(self, snapshot: ResourceSnapshot) -> None:
        sig = tuple(d.mountpoint for d in snapshot.disks)
        if sig == self._disk_signature:
            return
        self._disk_signature = sig
        for child in self._disk_list_box.get_children():
            self._disk_list_box.remove(child)
        self._disk_rows.clear()

        for disk in snapshot.disks:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            top = Gtk.Label(label=f"{disk.mountpoint}  ({disk.device} • {disk.fstype})")
            top.set_xalign(0.0)
            top.get_style_context().add_class("rm-disk-title")
            bar = Gtk.ProgressBar()
            meta = Gtk.Label(label="")
            meta.set_xalign(0.0)
            meta.get_style_context().add_class("rm-meta")
            row.pack_start(top, False, False, 0)
            row.pack_start(bar, False, False, 0)
            row.pack_start(meta, False, False, 0)
            self._disk_list_box.pack_start(row, False, False, 0)
            self._disk_rows.append((top, bar, meta))
        self._disk_list_box.show_all()

    def _ensure_net_rows(self, snapshot: ResourceSnapshot) -> None:
        sig = tuple(i.name for i in snapshot.network.interfaces)
        if sig == self._net_signature:
            return
        self._net_signature = sig
        for child in self._net_list_box.get_children():
            self._net_list_box.remove(child)
        self._net_rows.clear()

        for iface in snapshot.network.interfaces:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            name_lbl = Gtk.Label(label=iface.name)
            name_lbl.set_xalign(0.0)
            name_lbl.get_style_context().add_class("rm-disk-title")
            rate_lbl = Gtk.Label(label="")
            rate_lbl.set_xalign(1.0)
            rate_lbl.get_style_context().add_class("rm-meta")
            row.pack_start(name_lbl, True, True, 0)
            row.pack_end(rate_lbl, False, False, 0)
            self._net_list_box.pack_start(row, False, False, 0)
            self._net_rows.append((name_lbl, rate_lbl))
        self._net_list_box.show_all()

    def _update_processes_view(self, snapshot: ResourceSnapshot) -> None:
        ps = snapshot.processes
        top_cpu = ps.top_cpu(1)
        top_mem = ps.top_memory(1)
        top_cpu_str = f"  •  Top CPU: {top_cpu[0].name} ({top_cpu[0].cpu_percent:.1f}%)" if top_cpu else ""
        top_mem_str = (
            f"  •  Top RAM: {top_mem[0].name} ({format_bytes(top_mem[0].memory_bytes, short=True)})"
            if top_mem
            else ""
        )
        self._proc_summary_lbl.set_text(
            f"Total: {ps.total_count}  •  Running: {ps.running_count}  •  "
            f"Sleeping: {ps.sleeping_count}{top_cpu_str}{top_mem_str}"
        )

        visible_procs = filter_and_sort_processes(
            ps.processes,
            query=self._proc_query,
            sort_by=self._proc_sort_by,
            limit=200,
        )

        keep_pid = self._selected_pid
        self._proc_store.clear()
        restore_iter = None
        for proc in visible_procs:
            it = self._proc_store.append([
                proc.pid,
                proc.name,
                proc.user,
                proc.state,
                f"{proc.cpu_percent:.1f}%",
                format_bytes(proc.memory_bytes, short=True),
                f"{proc.memory_percent:.1f}%",
                proc.num_threads,
                proc.cmdline[:160],
            ])
            if keep_pid is not None and proc.pid == keep_pid:
                restore_iter = it

        if restore_iter is not None:
            self._proc_tree.get_selection().select_iter(restore_iter)

    def update(self, snapshot: ResourceSnapshot, history: MetricsHistory) -> None:
        """Update all widgets from the latest ResourceSnapshot."""
        self._last_snapshot = snapshot

        # CPU
        cpu = snapshot.cpu
        self._cpu_value.set_text(f"{cpu.percent:.1f}%")
        l1, l5, l15 = cpu.load_avg
        temp_str = f"  •  Temp: {cpu.temperature_c:.0f}°C" if cpu.temperature_c is not None else ""
        cores_word = "Core" if cpu.core_count == 1 else "Cores"
        self._cpu_meta.set_text(
            f"{cpu.core_count} {cores_word}  •  Load: {l1:.2f}, {l5:.2f}, {l15:.2f}{temp_str}"
        )
        self._cpu_chart.set_samples(history.cpu)

        if cpu.per_core:
            self._ensure_core_bars(len(cpu.per_core))
            for idx, pct in enumerate(cpu.per_core):
                lbl, bar = self._core_bars[idx]
                lbl.set_text(f"Core {idx}: {pct:4.1f}%")
                bar.set_fraction(max(0.0, min(1.0, pct / 100.0)))
                _apply_level_class(bar, pct)

        # RAM & Swap
        mem = snapshot.memory
        self._ram_value.set_text(f"{mem.percent:.1f}%")
        self._ram_meta.set_text(
            f"Used: {format_bytes(mem.used_bytes)} / {format_bytes(mem.total_bytes)}  •  "
            f"Available: {format_bytes(mem.available_bytes)}  •  "
            f"Cache: {format_bytes(mem.cached_bytes)}"
        )
        self._ram_chart.set_samples(history.ram)
        self._ram_bar.set_fraction(max(0.0, min(1.0, mem.percent / 100.0)))
        _apply_level_class(self._ram_bar, mem.percent)

        if mem.swap_total_bytes > 0:
            self._swap_box.set_visible(True)
            self._swap_label.set_text(
                f"Swap: {format_bytes(mem.swap_used_bytes)} / {format_bytes(mem.swap_total_bytes)} "
                f"({mem.swap_percent:.1f}%)"
            )
            self._swap_bar.set_fraction(max(0.0, min(1.0, mem.swap_percent / 100.0)))
            _apply_level_class(self._swap_bar, mem.swap_percent, override="level-swap")
        else:
            self._swap_box.set_visible(False)

        # Storage
        self._ensure_disk_rows(snapshot)
        for idx, disk in enumerate(snapshot.disks):
            top, bar, meta = self._disk_rows[idx]
            primary_tag = (
                " [Primary]"
                if snapshot.primary_disk and disk.mountpoint == snapshot.primary_disk.mountpoint
                else ""
            )
            top.set_text(f"{disk.mountpoint}{primary_tag}  ({disk.device} • {disk.fstype})")
            bar.set_fraction(max(0.0, min(1.0, disk.percent / 100.0)))
            _apply_level_class(bar, disk.percent)
            meta.set_text(
                f"Used: {format_bytes(disk.used_bytes)} / {format_bytes(disk.total_bytes)} "
                f"({disk.percent:.1f}%)  •  Free: {format_bytes(disk.free_bytes)}"
            )

        # Network
        net = snapshot.network
        self._net_value.set_text(
            f"↓{format_rate(net.rx_bytes_per_sec, short=True)}  ↑{format_rate(net.tx_bytes_per_sec, short=True)}"
        )
        iface_label = net.active_interface or "All"
        peak_bps = max(
            max(history.net_rx, default=0.0),
            max(history.net_tx, default=0.0),
        )
        self._net_meta.set_text(
            f"Interface: {iface_label}  •  "
            f"Total: ↓{format_bytes(net.rx_total_bytes)}  ↑{format_bytes(net.tx_total_bytes)}  •  "
            f"Peak: {format_rate(peak_bps, short=True)}"
        )
        self._net_chart.set_samples(history.net_rx, history.net_tx)

        self._ensure_net_rows(snapshot)
        for idx, iface in enumerate(net.interfaces):
            name_lbl, rate_lbl = self._net_rows[idx]
            state = "UP" if iface.is_up else "DOWN"
            name_lbl.set_text(f"{iface.name}  [{state}]")
            rate_lbl.set_text(
                f"↓{format_rate(iface.rx_bytes_per_sec, short=True)}  "
                f"↑{format_rate(iface.tx_bytes_per_sec, short=True)}   "
                f"(Total ↓{format_bytes(iface.rx_total_bytes, short=True)} ↑{format_bytes(iface.tx_total_bytes, short=True)})"
            )

        # Processes tab
        self._update_processes_view(snapshot)
