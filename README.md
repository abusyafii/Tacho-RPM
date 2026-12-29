<div align="center">

<img src="assets/tacho-rpm.svg" alt="Tacho-RPM Logo" width="112" height="112" />

# Tacho-RPM

**Resources & Processes Monitor for your Linux system tray.**  
Real-time CPU, RAM, Storage, Network, and Process monitoring — zero `pip` dependencies, Wayland & X11 ready.

[![Version](https://img.shields.io/badge/Version-2.0.0-ff5c1f?style=flat-square)](#overview)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.8%2B-3776ab?style=flat-square&logo=python&logoColor=white)](#requirements)
[![Platform](https://img.shields.io/badge/Linux-Wayland%20%7C%20X11-111827?style=flat-square&logo=linux&logoColor=white)](#desktop-compatibility)
[![Zero Deps](https://img.shields.io/badge/Dependencies-Zero%20pip%20packages-10b981?style=flat-square)](#requirements)
[![UI](https://img.shields.io/badge/UI-SNI%20%2B%20DBusMenu%20%2B%20GTK3-6366f1?style=flat-square)](#features)

</div>

---

## Overview

**Tacho-RPM** (*Resources & Processes Monitor*, CLI: `tacho-rpm`) is a fast, minimal system resource and process monitor built natively for modern Linux desktops. Instead of relying on `psutil`, `pystray`, or legacy X11 tray hacks, it reads kernel metrics directly from `/proc` and `/sys` and speaks native **StatusNotifierItem (`org.kde.StatusNotifierItem`)** + **DBusMenu (`com.canonical.dbusmenu`)** + **Desktop Notifications (`org.freedesktop.Notifications`)** over `Gio.DBus`.

The result is a crisp, responsive tray indicator that works out of the box on **Ubuntu GNOME (AppIndicator)**, **KDE Plasma**, **XFCE**, **Cinnamon**, and **Waybar** with near-zero CPU and memory overhead.

---

## Features

- **Live Tacho V2 Tray Icon (Cached)** — Minimalist dual-tone white & signal-orange tachometer icon whose needle moves dynamically with system load, switching to alert red when any resource hits its configured alert threshold. Bucketed LRU caching and change-aware D-Bus signaling avoid unnecessary icon redraws and panel IPC churn.
- **Live Top-Bar Readout (`XAyatanaLabel`)** — Switch display modes on the fly from the tray menu:
  - **Compact Percent**: `CPU 14%  RAM 52%  DSK 68%  ↓120K ↑18K`
  - **Detailed Capacity**: `CPU 14% | RAM 4.0G/7.6G | DSK 299G/457G | ↓120K/s ↑18K/s`
  - **Icon Only**: Keeps your top panel ultra-clean
  - **Toggle Network in Tray**: Show or hide live `↓ / ↑` speeds in the top bar directly from `Label ▸ Show Network` (width guide adjusts dynamically)
- **Compact, Scannable Dropdown Menu** — Tightly spaced live rows for CPU, RAM, Swap, mounted Storage partitions (including Btrfs/ZFS subvolumes), Network throughput (`↓ / ↑`), and live Process summary (`PRC`) with 6-block progress bars (`████░░`), color-coded radial ring indicators, top-5 `Processes ▸` live submenu, and quick controls.
- **GTK3 + Cairo Resources & Processes Dashboard** — Two-tab live monitor window:
  - **Resources Tab**: 60-sample rolling sparkline charts (CPU, RAM, auto-scaling dual-series Download/Upload Network), per-core CPU bars, memory/cache/swap breakdown, partition list, and per-interface network stats.
  - **Processes Tab**: Real-time process table (PID, Name, User, State, CPU %, Memory, RAM %, Threads, Command) with live search/filter, clickable column sorting (CPU, Memory, PID, Name), selection preservation across refreshes, and safe **Terminate (`SIGTERM`)** / **Force Kill (`SIGKILL`)** actions with confirmation dialogs.
- **Desktop Threshold Alerts** — Native D-Bus desktop notifications (`org.freedesktop.Notifications`) when CPU, RAM, or primary Disk exceeds configurable thresholds, with per-resource cooldown and hysteresis to prevent notification spam. Toggleable directly from the tray menu (`Alerts`).
- **Built for Daily Use** — Single-instance D-Bus guard prevents duplicate tray icons, automatic re-registration survives GNOME Shell / panel restarts, and preferences persist atomically in `~/.config/tacho-rpm/config.json` (with automatic migration from legacy `tacho-rm` configs).

### Dropdown Preview

```text
CPU 24% ██░░░░ 52°C       [Ring]
RAM 58% ████░░ 4.4G/7.6G  [Ring]
Swp 68% ████░░ 1.4G/2.0G  [Ring]
DSK 69% ████░░ 299G/457G  [Ring]
NET ↓1.2M/s ↑240K/s       [↓ ↑ ]
PRC 214  firefox 18%      [≡   ]
────────────────────────────────
Detail Monitor
Processes ▸
Label     ▸
Interval  ▸
Alerts
Autostart
────────────────────────────────
Refresh
Quit
```

---

## Desktop Compatibility

| Desktop / Bar | Wayland | X11 | Live Tray Text (`XAyatanaLabel`) | Dynamic Icon & Menu |
| :--- | :---: | :---: | :---: | :---: |
| **Ubuntu GNOME** (`ubuntu-appindicators`) | Yes | Yes | Yes | Yes |
| **KDE Plasma** | Yes | Yes | Tooltip + Menu | Yes |
| **XFCE / Cinnamon / MATE** | — | Yes | Panel-dependent | Yes |
| **Waybar / Swaybar** (`tray` module) | Yes | — | Tooltip + Menu | Yes |

---

## Requirements

Uses standard system packages pre-installed on most Ubuntu/Debian desktops (no `pip install` needed):

- **Python 3.8+**
- **PyGObject** (`python3-gi`, `gir1.2-gtk-3.0`)
- **PyCairo** (`python3-cairo`)
- **Pillow** (`python3-pil`)

On a minimal Debian/Ubuntu install, ensure they are present with:

```bash
sudo apt install python3-gi gir1.2-gtk-3.0 python3-cairo python3-pil
```

---

## Quick Start & Installation

```bash
# Clone the repository
git clone git@github.com:abusyafii/Tacho-RPM.git
cd Tacho-RPM

# Install CLI symlink (~/.local/bin/tacho-rpm) and desktop app launcher
./install.sh install

# Run in the background
~/.local/bin/tacho-rpm &
```

You can also launch **Tacho-RPM** directly from your desktop application menu, or run it straight from the repository without installing:

```bash
./tacho-rpm &
```

### Build & Install Debian Package (`.deb`)

```bash
./packaging/build-deb.sh
sudo apt install ./dist/tacho-rpm_*_all.deb
```

### Autostart & Uninstall

```bash
# Enable autostart on login (also toggleable directly inside the tray menu)
./install.sh autostart

# Disable autostart
./install.sh no-autostart

# Remove symlink, desktop launcher, and autostart entry
./install.sh uninstall
```

---

## CLI Reference

| Flag | Description |
| :--- | :--- |
| `--interval SECONDS` | Override polling interval in seconds (default: `2`, menu presets: `1, 2, 5, 10`). |
| `--format MODE` | Override tray label format: `compact`, `detailed`, or `icon-only`. |
| `--mount PATH` | Primary storage mountpoint shown in the tray bar (default: `/`). |
| `--net-iface IFACE` | Network interface to monitor, or `auto` for all physical NICs (default: `auto`). |
| `--no-net` | Hide live network speed from the top tray bar label. |
| `--no-alerts` | Disable desktop threshold alerts for this session. |
| `--window` | Open the GTK3 Resources & Processes dashboard immediately on startup. |
| `--processes` | Open the GTK3 dashboard directly on the **Processes** tab on startup. |
| `--once` | Print a one-shot CPU, RAM, Storage, Network, and Process snapshot to stdout and exit. |
| `--top N` | Number of top CPU & RAM processes shown in `--once` output (default: `5`). |
| `--install-autostart` | Create `~/.config/autostart/tacho-rpm.desktop`. |
| `--remove-autostart` | Remove `~/.config/autostart/tacho-rpm.desktop`. |
| `--debug` | Enable verbose debug logging to `stderr`. |
| `--version` | Print application version and exit. |

### Terminal Snapshot Example (`tacho-rpm --once`)

```text
=== Tacho-RPM v2.0.0 (Resources & Processes Monitor) ===
Tray Label : CPU 21%  RAM 65%  DSK 69%  ↓120K ↑18K
CPU        :  20.7% (4 cores) | Load: 2.78, 3.12, 2.12 | Temp: 59°C
Per-Core   : C0:14.3%  C1:25.0%  C2:37.5%  C3:25.0%
RAM        : 5.0 GiB / 7.6 GiB (65.1%) | Available: 2.7 GiB | Cache: 2.5 GiB
Swap       : 1.3 GiB / 2.0 GiB (67.5%)
Storage    :
  * /                (/dev/sda3, ext4): 299 GiB / 457 GiB (69.0%) | Free: 134 GiB
Network    : ↓120.4 KiB/s  ↑18.2 KiB/s (wlp3s0) | Total: ↓1.4 GiB ↑320 MiB
    wlp3s0           [UP  ] ↓120.4 KiB/s ↑18.2 KiB/s  (Total ↓1.4 GiB ↑320 MiB)
Processes  : 214 total | 2 running | 212 sleeping | 0 zombie
  Top 5 CPU:
    PID 4821    firefox            user       CPU  14.2%  RAM   1.1G (14.5%)
    PID 1920    code               user       CPU   5.4%  RAM   820M (10.8%)
  Top 5 RAM:
    PID 4821    firefox            user       RAM   1.1G (14.5%)  CPU  14.2%
    PID 1920    code               user       RAM   820M (10.8%)  CPU   5.4%
```

---

## Configuration

User preferences are saved automatically whenever you change settings in the tray menu:

**Path:** `~/.config/tacho-rpm/config.json`

```json
{
  "interval_seconds": 2,
  "label_format": "compact",
  "primary_mount": "/",
  "show_net_in_tray": true,
  "primary_net_interface": "auto",
  "alerts_enabled": true,
  "cpu_alert_threshold": 85,
  "ram_alert_threshold": 85,
  "disk_alert_threshold": 90,
  "alert_cooldown_seconds": 300
}
```

| Key | Default | Description |
| :--- | :---: | :--- |
| `interval_seconds` | `2` | Polling interval in seconds (`1–60`). |
| `label_format` | `"compact"` | Top-bar format: `"compact"`, `"detailed"`, or `"icon-only"`. |
| `primary_mount` | `"/"` | Primary disk mountpoint shown in the tray bar and alert checks. |
| `show_net_in_tray` | `true` | Show or hide live `↓ / ↑` network throughput in the top bar. |
| `primary_net_interface` | `"auto"` | Specific NIC name (e.g. `"wlp3s0"`) or `"auto"` to aggregate physical NICs. |
| `alerts_enabled` | `true` | Enable native desktop notifications (`org.freedesktop.Notifications`). |
| `cpu_alert_threshold` | `85` | CPU % alert & redline threshold (`50–100`). |
| `ram_alert_threshold` | `85` | RAM % alert & redline threshold (`50–100`). |
| `disk_alert_threshold` | `90` | Primary disk % alert & redline threshold (`50–100`). |
| `alert_cooldown_seconds` | `300` | Minimum seconds between repeat alerts per resource (`10–86400`). |

---

## Project Structure

```text
Tacho-RPM/
├── tacho-rpm                      # Executable entrypoint
├── install.sh                     # CLI, desktop launcher & autostart installer
├── pyproject.toml                 # Project metadata & console script definition
├── packaging/
│   └── build-deb.sh               # Self-contained Debian (.deb) package builder
├── .github/workflows/
│   └── ci.yml                     # GitHub Actions CI: tests + .deb verification
├── assets/
│   ├── tacho-rpm.png              # 256×256 transparent Tacho V2 app icon
│   └── tacho-rpm.svg              # Scalable vector Tacho V2 icon
├── tray_monitor/
│   ├── __init__.py                # App metadata & D-Bus identity
│   ├── alerts.py                  # Threshold alert engine & freedesktop D-Bus notifier
│   ├── app.py                     # Main controller, DBusMenu layout & CLI
│   ├── config.py                  # JSON config persistence & XDG autostart
│   ├── dbus_sni.py                # Pure Gio.DBus StatusNotifierItem & DBusMenu server
│   ├── detail_window.py           # GTK3 + Cairo Resources & Processes dashboard
│   ├── icon_renderer.py           # Cached dynamic Tacho V2 icon & menu glyph renderer
│   └── metrics.py                 # Native /proc, /sys, and os.statvfs collector
└── tests/                         # Unit tests & end-to-end dbus-run-session tests
```

---

## Running Tests

The test suite covers `/proc` resource & process parsing, Btrfs subvolumes, ARGB32 icon rendering & caching, Cairo sparkline drawing, process filtering/sorting, alert thresholds/cooldowns, config/autostart helpers, and a real end-to-end D-Bus IPC test using `dbus-run-session`:

```bash
python3 -m unittest discover -s tests -v
```

---

## Author & License

Created and maintained by **[Abu Syafii (@abusyafii)](https://github.com/abusyafii)**.  
Released under the [MIT License](LICENSE).
