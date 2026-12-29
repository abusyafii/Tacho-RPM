"""Native Linux resource metrics collector using /proc, /sys, and os.statvfs.

Zero external dependencies (no psutil required).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from functools import lru_cache
import glob
import os
import pwd
import signal
import time
from typing import Deque, Dict, List, Optional, Tuple

try:
    PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")
except (AttributeError, ValueError, OSError):
    PAGE_SIZE = 4096


# Filesystem types to exclude from real storage listings
IGNORED_FS_TYPES = frozenset({
    "autofs",
    "binfmt_misc",
    "bpf",
    "cgroup",
    "cgroup2",
    "configfs",
    "debugfs",
    "devpts",
    "devtmpfs",
    "efivarfs",
    "fuse.gvfsd-fuse",
    "fuse.portal",
    "fusectl",
    "hugetlbfs",
    "mqueue",
    "nsfs",
    "overlay",
    "proc",
    "pstore",
    "ramfs",
    "rpc_pipefs",
    "securityfs",
    "selinuxfs",
    "squashfs",
    "sysfs",
    "tmpfs",
    "tracefs",
})

# Mount prefixes that represent system/snap pseudo mounts rather than user storage
IGNORED_MOUNT_PREFIXES = (
    "/proc",
    "/sys",
    "/dev",
    "/run",
    "/snap",
    "/var/lib/docker",
    "/var/lib/containerd",
    "/boot/efi",
)

# Loopback and container/bridge interfaces excluded from host network totals
IGNORED_NET_PREFIXES = (
    "lo",
    "docker",
    "br-",
    "veth",
    "virbr",
    "cni",
    "flannel",
    "kube",
    "cali",
    "podman",
    "lxcbr",
    "virnic",
)

# Virtual tunnel/VPN prefixes excluded from aggregate auto-sum when physical NICs exist
VPN_NET_PREFIXES = (
    "tun",
    "tap",
    "wg",
    "tailscale",
    "zt",
    "ppp",
)


@dataclass(frozen=True)
class CpuSample:
    """Raw cumulative CPU jiffies parsed from a single line of /proc/stat."""

    user: int
    nice: int
    system: int
    idle: int
    iowait: int
    irq: int
    softirq: int
    steal: int

    @property
    def idle_total(self) -> int:
        return self.idle + self.iowait

    @property
    def active_total(self) -> int:
        return self.user + self.nice + self.system + self.irq + self.softirq + self.steal

    @property
    def total(self) -> int:
        return self.idle_total + self.active_total


@dataclass(frozen=True)
class CpuMetrics:
    """Calculated CPU utilization metrics."""

    percent: float
    per_core: Tuple[float, ...]
    core_count: int
    load_avg: Tuple[float, float, float]
    temperature_c: Optional[float]


@dataclass(frozen=True)
class MemoryMetrics:
    """RAM and Swap usage metrics in bytes."""

    total_bytes: int
    available_bytes: int
    used_bytes: int
    free_bytes: int
    cached_bytes: int
    buffers_bytes: int
    percent: float
    swap_total_bytes: int
    swap_used_bytes: int
    swap_percent: float


@dataclass(frozen=True)
class DiskMetrics:
    """Single mounted filesystem storage metrics in bytes."""

    device: str
    mountpoint: str
    fstype: str
    total_bytes: int
    used_bytes: int
    free_bytes: int  # Available to non-root users
    percent: float


@dataclass(frozen=True)
class NetSample:
    """Raw cumulative network byte counters parsed from /proc/net/dev."""

    rx_bytes: int
    tx_bytes: int


@dataclass(frozen=True)
class NetInterfaceMetrics:
    """Per-interface live throughput and cumulative byte counters."""

    name: str
    rx_bytes_per_sec: float
    tx_bytes_per_sec: float
    rx_total_bytes: int
    tx_total_bytes: int
    is_up: bool


@dataclass(frozen=True)
class NetworkMetrics:
    """Aggregated (or selected interface) live network metrics."""

    rx_bytes_per_sec: float = 0.0
    tx_bytes_per_sec: float = 0.0
    rx_total_bytes: int = 0
    tx_total_bytes: int = 0
    active_interface: Optional[str] = None
    interfaces: Tuple[NetInterfaceMetrics, ...] = ()


@dataclass(frozen=True)
class ProcessSample:
    """Raw process counters parsed from /proc/<pid>/stat."""

    pid: int
    name: str
    state: str
    utime: int
    stime: int
    rss_bytes: int
    num_threads: int

    @property
    def total_ticks(self) -> int:
        return self.utime + self.stime


@dataclass(frozen=True)
class ProcessInfo:
    """Point-in-time resource usage of a single Linux process."""

    pid: int
    name: str
    user: str
    state: str
    cpu_percent: float
    memory_bytes: int
    memory_percent: float
    num_threads: int
    cmdline: str


@dataclass(frozen=True)
class ProcessSummary:
    """Summary and list of active system processes."""

    total_count: int = 0
    running_count: int = 0
    sleeping_count: int = 0
    zombie_count: int = 0
    processes: Tuple[ProcessInfo, ...] = ()

    def top_cpu(self, limit: int = 5) -> Tuple[ProcessInfo, ...]:
        ordered = sorted(self.processes, key=lambda p: (p.cpu_percent, p.memory_bytes), reverse=True)
        return tuple(ordered[: max(0, limit)])

    def top_memory(self, limit: int = 5) -> Tuple[ProcessInfo, ...]:
        ordered = sorted(self.processes, key=lambda p: (p.memory_bytes, p.cpu_percent), reverse=True)
        return tuple(ordered[: max(0, limit)])


@dataclass(frozen=True)
class ResourceSnapshot:
    """Complete point-in-time snapshot of CPU, RAM, Storage, Network, and Processes."""

    timestamp: float
    cpu: CpuMetrics
    memory: MemoryMetrics
    disks: Tuple[DiskMetrics, ...]
    primary_disk: Optional[DiskMetrics]
    network: NetworkMetrics = field(default_factory=NetworkMetrics)
    processes: ProcessSummary = field(default_factory=ProcessSummary)


def format_bytes(num_bytes: int, short: bool = False) -> str:
    """Format byte counts into human-readable binary units (GiB/MiB or G/M)."""
    value = float(max(0, num_bytes))
    units = ("B", "K", "M", "G", "T", "P") if short else ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    idx = 0
    while value >= 1024.0 and idx < len(units) - 1:
        value /= 1024.0
        idx += 1

    if idx == 0:
        return f"{int(value)}{units[idx]}" if short else f"{int(value)} {units[idx]}"
    decimals = 1 if value < 100.0 else 0
    if short:
        return f"{value:.{decimals}f}{units[idx]}"
    return f"{value:.{decimals}f} {units[idx]}"


def format_rate(bytes_per_sec: float, short: bool = False, compact_unit: bool = False) -> str:
    """Format network throughput (bytes/sec) into readable speed units.

    - full (`short=False`): '0 B/s', '42.5 KiB/s', '3.2 MiB/s'
    - short (`short=True`): '0B/s', '42K/s', '3.2M/s'
    - compact (`short=True, compact_unit=True`): '0K', '42K', '3.2M' (ultra-short for top bar)
    """
    value = max(0.0, float(bytes_per_sec))
    if short and compact_unit:
        if value < 1024.0:
            return f"{int(round(value))}B" if value > 0 else "0K"
        units = ("B", "K", "M", "G", "T")
        idx = 0
        while value >= 1024.0 and idx < len(units) - 1:
            value /= 1024.0
            idx += 1
        decimals = 1 if (idx >= 2 and value < 10.0) else 0
        return f"{value:.{decimals}f}{units[idx]}"

    units = ("B/s", "K/s", "M/s", "G/s", "T/s") if short else ("B/s", "KiB/s", "MiB/s", "GiB/s", "TiB/s")
    idx = 0
    while value >= 1024.0 and idx < len(units) - 1:
        value /= 1024.0
        idx += 1

    if idx == 0:
        return f"{int(round(value))}{units[idx]}" if short else f"{int(round(value))} {units[idx]}"
    decimals = 1 if value < 10.0 else 0 if short else (1 if value < 100.0 else 0)
    if short:
        return f"{value:.{decimals}f}{units[idx]}"
    return f"{value:.{decimals}f} {units[idx]}"


def _is_ignored_net_interface(name: str) -> bool:
    if name == "lo":
        return True
    return any(name.startswith(prefix) for prefix in IGNORED_NET_PREFIXES if prefix != "lo")


def _is_vpn_or_tunnel(name: str) -> bool:
    return any(name.startswith(prefix) for prefix in VPN_NET_PREFIXES)


def _read_interface_is_up(name: str) -> bool:
    try:
        with open(f"/sys/class/net/{name}/operstate", "r", encoding="utf-8") as f:
            state = f.read().strip().lower()
        return state == "up"
    except OSError:
        return False


def _is_physical_interface(name: str) -> bool:
    if _is_vpn_or_tunnel(name):
        return False
    sys_path = f"/sys/class/net/{name}"
    if os.path.exists(sys_path):
        try:
            real = os.path.realpath(sys_path)
            if real.startswith("/sys/devices/virtual/"):
                return False
        except OSError:
            pass
    return True


def parse_proc_net_dev(content: str) -> Dict[str, NetSample]:
    """Parse /proc/net/dev into a dict of {interface_name: NetSample} excluding loopback/bridge noise."""
    samples: Dict[str, NetSample] = {}
    for line in content.splitlines()[2:]:
        if ":" not in line:
            continue
        raw_name, rest = line.split(":", 1)
        name = raw_name.strip()
        if not name or _is_ignored_net_interface(name):
            continue
        fields = rest.split()
        if len(fields) < 9:
            continue
        try:
            rx_bytes = int(fields[0])
            tx_bytes = int(fields[8])
        except ValueError:
            continue
        samples[name] = NetSample(rx_bytes=rx_bytes, tx_bytes=tx_bytes)
    return samples


def parse_proc_stat(content: str) -> Tuple[Optional[CpuSample], Dict[str, CpuSample]]:
    """Parse /proc/stat into total CPU sample and per-core samples."""
    total_sample: Optional[CpuSample] = None
    cores: Dict[str, CpuSample] = {}

    for line in content.splitlines():
        if not line.startswith("cpu"):
            if total_sample is not None:
                break
            continue
        parts = line.split()
        if len(parts) < 5:
            continue
        label = parts[0]
        nums = [int(x) for x in parts[1:9]]
        while len(nums) < 8:
            nums.append(0)
        sample = CpuSample(*nums)
        if label == "cpu":
            total_sample = sample
        elif label[3:].isdigit():
            cores[label] = sample

    return total_sample, cores


def compute_cpu_percent(prev: Optional[CpuSample], curr: CpuSample) -> float:
    """Compute CPU utilization percentage between two cumulative /proc/stat samples."""
    if prev is None:
        return 0.0
    delta_total = curr.total - prev.total
    delta_idle = curr.idle_total - prev.idle_total
    if delta_total <= 0:
        return 0.0
    busy = max(0, delta_total - delta_idle)
    pct = (busy / delta_total) * 100.0
    return max(0.0, min(100.0, pct))


def parse_proc_meminfo(content: str) -> MemoryMetrics:
    """Parse /proc/meminfo into MemoryMetrics (all values converted from KiB to bytes)."""
    fields: Dict[str, int] = {}
    for line in content.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        tokens = rest.strip().split()
        if not tokens:
            continue
        try:
            fields[key.strip()] = int(tokens[0]) * 1024
        except ValueError:
            continue

    total = fields.get("MemTotal", 0)
    free = fields.get("MemFree", 0)
    buffers = fields.get("Buffers", 0)
    cached = fields.get("Cached", 0) + fields.get("SReclaimable", 0) - fields.get("Shmem", 0)
    cached = max(0, cached)

    if "MemAvailable" in fields:
        available = min(total, max(0, fields["MemAvailable"]))
    else:
        available = min(total, free + buffers + cached)

    used = max(0, total - available)
    percent = (used / total * 100.0) if total > 0 else 0.0

    swap_total = fields.get("SwapTotal", 0)
    swap_free = fields.get("SwapFree", 0)
    swap_used = max(0, swap_total - swap_free)
    swap_percent = (swap_used / swap_total * 100.0) if swap_total > 0 else 0.0

    return MemoryMetrics(
        total_bytes=total,
        available_bytes=available,
        used_bytes=used,
        free_bytes=free,
        cached_bytes=cached,
        buffers_bytes=buffers,
        percent=max(0.0, min(100.0, percent)),
        swap_total_bytes=swap_total,
        swap_used_bytes=swap_used,
        swap_percent=max(0.0, min(100.0, swap_percent)),
    )


def _unescape_mount_path(path: str) -> str:
    """Decode octal escape sequences used in /proc/mounts (e.g. \\040 -> space)."""
    return (
        path.replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\012", "\n")
        .replace("\\134", "\\")
    )


def _extract_subvol_key(fstype: str, options: str) -> str:
    """Return a subvolume identifier for Btrfs/ZFS mounts so distinct subvolumes aren't collapsed."""
    if fstype not in ("btrfs", "zfs") or not options:
        return ""
    for opt in options.split(","):
        if opt.startswith("subvol=") or opt.startswith("subvolid="):
            return opt
    return ""


def parse_proc_mounts(content: str) -> List[Tuple[str, str, str]]:
    """Return deduplicated list of (device, mountpoint, fstype) for real storage filesystems."""
    candidates: List[Tuple[str, str, str, str]] = []

    for line in content.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        device, raw_mount, fstype = parts[0], parts[1], parts[2]
        options = parts[3] if len(parts) >= 4 else ""
        mountpoint = _unescape_mount_path(raw_mount)

        if fstype in IGNORED_FS_TYPES:
            continue
        if not device.startswith("/dev/") and fstype not in ("zfs", "btrfs", "nfs", "nfs4", "cifs", "smb3"):
            continue
        if any(
            mountpoint == prefix or mountpoint.startswith(prefix + "/")
            for prefix in IGNORED_MOUNT_PREFIXES
        ):
            continue
        if device.startswith("/dev/loop"):
            continue
        subvol_key = _extract_subvol_key(fstype, options)
        candidates.append((device, mountpoint, fstype, subvol_key))

    # Deduplicate by (device, subvol_key): keeps distinct Btrfs/ZFS subvolumes while collapsing bind mounts
    by_key: Dict[Tuple[str, str], Tuple[str, str, str]] = {}
    for device, mountpoint, fstype, subvol_key in candidates:
        dedup_key = (device, subvol_key)
        existing = by_key.get(dedup_key)
        if existing is None:
            by_key[dedup_key] = (device, mountpoint, fstype)
        else:
            # Prefer "/" explicitly, otherwise shortest path depth then shortest string
            old_mount = existing[1]
            if mountpoint == "/":
                by_key[dedup_key] = (device, mountpoint, fstype)
            elif old_mount != "/" and (
                mountpoint.count("/") < old_mount.count("/")
                or (mountpoint.count("/") == old_mount.count("/") and len(mountpoint) < len(old_mount))
            ):
                by_key[dedup_key] = (device, mountpoint, fstype)

    result = list(by_key.values())
    # Sort so "/" comes first, then "/home", then alphabetical
    result.sort(key=lambda item: (0 if item[1] == "/" else 1 if item[1] == "/home" else 2, item[1]))
    return result


@lru_cache(maxsize=256)
def _uid_to_username(uid: int) -> str:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def parse_proc_pid_stat(content: str, page_size: int = PAGE_SIZE) -> Optional[ProcessSample]:
    """Parse a single /proc/<pid>/stat line safely even if comm contains spaces or parentheses."""
    first_paren = content.find("(")
    last_paren = content.rfind(")")
    if first_paren <= 0 or last_paren <= first_paren:
        return None
    try:
        pid = int(content[:first_paren].strip())
    except ValueError:
        return None
    name = content[first_paren + 1 : last_paren]
    rest = content[last_paren + 2 :].split()
    if len(rest) < 22:
        return None
    try:
        state = rest[0]
        utime = int(rest[11])
        stime = int(rest[12])
        num_threads = max(1, int(rest[17]))
        rss_pages = max(0, int(rest[21]))
    except ValueError:
        return None
    return ProcessSample(
        pid=pid,
        name=name,
        state=state,
        utime=utime,
        stime=stime,
        rss_bytes=rss_pages * page_size,
        num_threads=num_threads,
    )


def send_process_signal(pid: int, sig: int = signal.SIGTERM) -> Tuple[bool, str]:
    """Safely send a POSIX signal (SIGTERM/SIGKILL) to a process, protecting PID <= 1 and self."""
    if pid <= 1:
        return False, f"Refusing to signal protected system PID {pid}."
    if pid == os.getpid():
        return False, "Refusing to signal Tacho-RPM itself."
    try:
        os.kill(pid, sig)
        return True, f"Sent signal {sig} to PID {pid}."
    except ProcessLookupError:
        return False, f"Process {pid} no longer exists."
    except PermissionError:
        return False, f"Permission denied signaling PID {pid} (owned by another user)."
    except OSError as exc:
        return False, f"Failed to signal PID {pid}: {exc}"


def read_cpu_temperature() -> Optional[float]:
    """Read CPU package temperature in Celsius from /sys/class/thermal or hwmon if available."""
    preferred_types = ("x86_pkg_temp", "coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz")
    found: Dict[str, float] = {}

    for zone in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
        type_path = os.path.join(zone, "type")
        temp_path = os.path.join(zone, "temp")
        try:
            with open(type_path, "r", encoding="utf-8") as tf:
                ztype = tf.read().strip().lower()
            with open(temp_path, "r", encoding="utf-8") as vf:
                raw = int(vf.read().strip())
            temp_c = raw / 1000.0 if raw > 200 else float(raw)
            if 0.0 < temp_c < 130.0:
                found.setdefault(ztype, temp_c)
        except OSError:
            continue
        except ValueError:
            continue

    for ptype in preferred_types:
        if ptype in found:
            return found[ptype]

    # Check hwmon for coretemp / k10temp if thermal_zone didn't have preferred sensor
    for hwmon in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        try:
            with open(os.path.join(hwmon, "name"), "r", encoding="utf-8") as nf:
                name = nf.read().strip().lower()
            if name in ("coretemp", "k10temp", "zenpower", "thinkpad"):
                temp_file = os.path.join(hwmon, "temp1_input")
                if os.path.exists(temp_file):
                    with open(temp_file, "r", encoding="utf-8") as vf:
                        temp_c = int(vf.read().strip()) / 1000.0
                    if 0.0 < temp_c < 130.0:
                        return temp_c
        except (OSError, ValueError):
            continue

    if found:
        return next(iter(found.values()))
    return None


@dataclass
class MetricsHistory:
    """Rolling ring-buffer of recent CPU, RAM, Storage, and Network metrics."""

    maxlen: int = 60
    cpu: Deque[float] = field(init=False)
    ram: Deque[float] = field(init=False)
    disk: Deque[float] = field(init=False)
    net_rx: Deque[float] = field(init=False)
    net_tx: Deque[float] = field(init=False)

    def __post_init__(self) -> None:
        self.cpu = deque(maxlen=self.maxlen)
        self.ram = deque(maxlen=self.maxlen)
        self.disk = deque(maxlen=self.maxlen)
        self.net_rx = deque(maxlen=self.maxlen)
        self.net_tx = deque(maxlen=self.maxlen)

    def append(self, snapshot: ResourceSnapshot) -> None:
        self.cpu.append(snapshot.cpu.percent)
        self.ram.append(snapshot.memory.percent)
        disk_pct = snapshot.primary_disk.percent if snapshot.primary_disk else 0.0
        self.disk.append(disk_pct)
        self.net_rx.append(snapshot.network.rx_bytes_per_sec)
        self.net_tx.append(snapshot.network.tx_bytes_per_sec)


class SystemMetricsCollector:
    """Stateful collector for CPU, RAM, Storage, Network, and Processes with rolling history."""

    def __init__(
        self,
        primary_mount: str = "/",
        primary_net_interface: str = "auto",
        history_size: int = 60,
    ) -> None:
        self.primary_mount = primary_mount
        self.primary_net_interface = primary_net_interface
        self.history = MetricsHistory(maxlen=history_size)
        self._prev_cpu_total: Optional[CpuSample] = None
        self._prev_cpu_cores: Dict[str, CpuSample] = {}
        self._last_cpu_delta_total: int = 0
        self._prev_net: Dict[str, NetSample] = {}
        self._prev_net_time: Optional[float] = None
        self._prev_proc_ticks: Dict[int, int] = {}
        self._prime_cpu()
        self._prime_network()
        self._prime_processes()

    def _prime_cpu(self) -> None:
        """Read initial /proc/stat sample so the first delta measurement is accurate."""
        try:
            with open("/proc/stat", "r", encoding="utf-8") as f:
                total, cores = parse_proc_stat(f.read())
            self._prev_cpu_total = total
            self._prev_cpu_cores = cores
        except OSError:
            pass

    def _prime_network(self) -> None:
        """Read initial /proc/net/dev sample so the first rate delta is accurate."""
        try:
            with open("/proc/net/dev", "r", encoding="utf-8") as f:
                self._prev_net = parse_proc_net_dev(f.read())
            self._prev_net_time = time.monotonic()
        except OSError:
            pass

    def _prime_processes(self) -> None:
        """Read initial /proc/<pid>/stat ticks so the first per-process CPU% delta is accurate."""
        ticks: Dict[int, int] = {}
        try:
            with os.scandir("/proc") as entries:
                for entry in entries:
                    if not entry.name.isdigit():
                        continue
                    try:
                        with open(os.path.join(entry.path, "stat"), "r", encoding="utf-8", errors="replace") as f:
                            sample = parse_proc_pid_stat(f.read())
                        if sample is not None:
                            ticks[sample.pid] = sample.total_ticks
                    except OSError:
                        continue
        except OSError:
            pass
        self._prev_proc_ticks = ticks

    def _collect_cpu(self) -> CpuMetrics:
        total_pct = 0.0
        per_core_list: List[float] = []
        self._last_cpu_delta_total = 0

        try:
            with open("/proc/stat", "r", encoding="utf-8") as f:
                total, cores = parse_proc_stat(f.read())
            if total is not None:
                if self._prev_cpu_total is not None:
                    self._last_cpu_delta_total = max(0, total.total - self._prev_cpu_total.total)
                total_pct = compute_cpu_percent(self._prev_cpu_total, total)
                self._prev_cpu_total = total
            sorted_core_names = sorted(cores.keys(), key=lambda name: int(name[3:]))
            for cname in sorted_core_names:
                curr = cores[cname]
                prev = self._prev_cpu_cores.get(cname)
                per_core_list.append(compute_cpu_percent(prev, curr))
            self._prev_cpu_cores = cores
        except OSError:
            pass

        try:
            load_avg = os.getloadavg()
        except OSError:
            load_avg = (0.0, 0.0, 0.0)

        core_count = len(per_core_list) or (os.cpu_count() or 1)
        temp_c = read_cpu_temperature()

        return CpuMetrics(
            percent=total_pct,
            per_core=tuple(per_core_list),
            core_count=core_count,
            load_avg=(load_avg[0], load_avg[1], load_avg[2]),
            temperature_c=temp_c,
        )

    def _collect_memory(self) -> MemoryMetrics:
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                return parse_proc_meminfo(f.read())
        except OSError:
            return MemoryMetrics(0, 0, 0, 0, 0, 0, 0.0, 0, 0, 0.0)

    def _stat_mount(self, device: str, mountpoint: str, fstype: str) -> Optional[DiskMetrics]:
        try:
            st = os.statvfs(mountpoint)
        except OSError:
            return None

        total = st.f_blocks * st.f_frsize
        if total <= 0:
            return None

        free_root = st.f_bfree * st.f_frsize
        avail_user = st.f_bavail * st.f_frsize
        used = max(0, total - free_root)
        # Match `df` percentage convention: used / (used + available_to_user)
        usable_total = used + avail_user
        percent = (used / usable_total * 100.0) if usable_total > 0 else (used / total * 100.0)

        return DiskMetrics(
            device=device,
            mountpoint=mountpoint,
            fstype=fstype,
            total_bytes=total,
            used_bytes=used,
            free_bytes=avail_user,
            percent=max(0.0, min(100.0, percent)),
        )

    def _collect_disks(self) -> Tuple[Tuple[DiskMetrics, ...], Optional[DiskMetrics]]:
        disks: List[DiskMetrics] = []
        seen_mounts = set()

        try:
            with open("/proc/mounts", "r", encoding="utf-8") as f:
                entries = parse_proc_mounts(f.read())
        except OSError:
            entries = []

        for device, mountpoint, fstype in entries:
            if mountpoint in seen_mounts:
                continue
            metric = self._stat_mount(device, mountpoint, fstype)
            if metric is not None:
                disks.append(metric)
                seen_mounts.add(mountpoint)

        # Fallback if no real block mount found (e.g. containerized environment)
        if not disks:
            for fallback_path in (self.primary_mount, "/", os.path.expanduser("~")):
                if fallback_path and fallback_path not in seen_mounts:
                    metric = self._stat_mount("fs", fallback_path, "fs")
                    if metric is not None:
                        disks.append(metric)
                        seen_mounts.add(fallback_path)
                        break

        primary: Optional[DiskMetrics] = None
        for d in disks:
            if d.mountpoint == self.primary_mount:
                primary = d
                break
        if primary is None and disks:
            # Prefer "/" or home partition if configured primary_mount is not mounted
            home_dir = os.path.expanduser("~")
            for d in disks:
                if d.mountpoint == "/" or (home_dir.startswith(d.mountpoint) and d.mountpoint != "/"):
                    primary = d
                    break
            if primary is None:
                primary = disks[0]

        return tuple(disks), primary

    def _collect_network(self) -> NetworkMetrics:
        now = time.monotonic()
        try:
            with open("/proc/net/dev", "r", encoding="utf-8") as f:
                curr_samples = parse_proc_net_dev(f.read())
        except OSError:
            return NetworkMetrics()

        dt = (now - self._prev_net_time) if self._prev_net_time is not None else 0.0
        interfaces: List[NetInterfaceMetrics] = []

        for name in sorted(curr_samples.keys()):
            curr = curr_samples[name]
            prev = self._prev_net.get(name)
            if prev is not None and dt > 0.01:
                rx_rate = max(0, curr.rx_bytes - prev.rx_bytes) / dt
                tx_rate = max(0, curr.tx_bytes - prev.tx_bytes) / dt
            else:
                rx_rate = 0.0
                tx_rate = 0.0
            interfaces.append(
                NetInterfaceMetrics(
                    name=name,
                    rx_bytes_per_sec=rx_rate,
                    tx_bytes_per_sec=tx_rate,
                    rx_total_bytes=curr.rx_bytes,
                    tx_total_bytes=curr.tx_bytes,
                    is_up=_read_interface_is_up(name),
                )
            )

        self._prev_net = curr_samples
        self._prev_net_time = now

        # Compute physical-ness once per interface per tick
        physical_map = {iface.name: _is_physical_interface(iface.name) for iface in interfaces}

        # Sort active UP interfaces first, then physical before virtual, then by name
        interfaces.sort(
            key=lambda iface: (
                0 if iface.is_up else 1,
                0 if physical_map.get(iface.name, False) else 1,
                iface.name,
            )
        )

        # Select specific interface if configured, otherwise aggregate physical NICs
        selected: Optional[NetInterfaceMetrics] = None
        if self.primary_net_interface and self.primary_net_interface != "auto":
            for iface in interfaces:
                if iface.name == self.primary_net_interface:
                    selected = iface
                    break

        if selected is not None:
            return NetworkMetrics(
                rx_bytes_per_sec=selected.rx_bytes_per_sec,
                tx_bytes_per_sec=selected.tx_bytes_per_sec,
                rx_total_bytes=selected.rx_total_bytes,
                tx_total_bytes=selected.tx_total_bytes,
                active_interface=selected.name,
                interfaces=tuple(interfaces),
            )

        # Auto mode: sum physical interfaces (or all non-loopback if no physical NIC exists)
        physical = [i for i in interfaces if physical_map.get(i.name, False)]
        pool = physical if physical else interfaces

        rx_sum = sum(i.rx_bytes_per_sec for i in pool)
        tx_sum = sum(i.tx_bytes_per_sec for i in pool)
        rx_tot = sum(i.rx_total_bytes for i in pool)
        tx_tot = sum(i.tx_total_bytes for i in pool)

        active_name: Optional[str] = None
        up_pool = [i for i in pool if i.is_up]
        if up_pool:
            # Prefer interface with highest current throughput, else first UP interface
            active_name = max(up_pool, key=lambda i: i.rx_bytes_per_sec + i.tx_bytes_per_sec).name
        elif pool:
            active_name = pool[0].name

        return NetworkMetrics(
            rx_bytes_per_sec=rx_sum,
            tx_bytes_per_sec=tx_sum,
            rx_total_bytes=rx_tot,
            tx_total_bytes=tx_tot,
            active_interface=active_name,
            interfaces=tuple(interfaces),
        )

    def _collect_processes(self, mem_total_bytes: int) -> ProcessSummary:
        """Scan /proc/<pid> to compute per-process CPU% (0..100% total system) and RSS RAM."""
        new_ticks: Dict[int, int] = {}
        proc_list: List[ProcessInfo] = []
        running = 0
        sleeping = 0
        zombie = 0
        delta_cpu = self._last_cpu_delta_total

        try:
            with os.scandir("/proc") as entries:
                for entry in entries:
                    if not entry.name.isdigit():
                        continue
                    proc_dir = entry.path
                    try:
                        st = entry.stat()
                        with open(os.path.join(proc_dir, "stat"), "r", encoding="utf-8", errors="replace") as f:
                            sample = parse_proc_pid_stat(f.read())
                    except OSError:
                        continue
                    if sample is None:
                        continue

                    new_ticks[sample.pid] = sample.total_ticks
                    prev_ticks = self._prev_proc_ticks.get(sample.pid)
                    if prev_ticks is not None and delta_cpu > 0:
                        delta_proc = max(0, sample.total_ticks - prev_ticks)
                        cpu_pct = max(0.0, min(100.0, (delta_proc / delta_cpu) * 100.0))
                    else:
                        cpu_pct = 0.0

                    mem_pct = (
                        max(0.0, min(100.0, (sample.rss_bytes / mem_total_bytes) * 100.0))
                        if mem_total_bytes > 0
                        else 0.0
                    )

                    if sample.state == "R":
                        running += 1
                    elif sample.state == "Z":
                        zombie += 1
                    elif sample.state in ("S", "D", "I"):
                        sleeping += 1

                    cmdline = ""
                    try:
                        with open(os.path.join(proc_dir, "cmdline"), "rb") as cf:
                            raw_cmd = cf.read(2048)
                        if raw_cmd:
                            cmdline = raw_cmd.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
                    except OSError:
                        pass
                    if not cmdline:
                        cmdline = f"[{sample.name}]"

                    proc_list.append(
                        ProcessInfo(
                            pid=sample.pid,
                            name=sample.name,
                            user=_uid_to_username(st.st_uid),
                            state=sample.state,
                            cpu_percent=cpu_pct,
                            memory_bytes=sample.rss_bytes,
                            memory_percent=mem_pct,
                            num_threads=sample.num_threads,
                            cmdline=cmdline,
                        )
                    )
        except OSError:
            pass

        self._prev_proc_ticks = new_ticks
        proc_list.sort(key=lambda p: (p.cpu_percent, p.memory_bytes), reverse=True)
        return ProcessSummary(
            total_count=len(proc_list),
            running_count=running,
            sleeping_count=sleeping,
            zombie_count=zombie,
            processes=tuple(proc_list),
        )

    def collect(self, record_history: bool = True, include_processes: bool = True) -> ResourceSnapshot:
        """Collect a fresh snapshot of CPU, RAM, Storage, Network, and Processes."""
        cpu = self._collect_cpu()
        memory = self._collect_memory()
        disks, primary_disk = self._collect_disks()
        network = self._collect_network()
        processes = self._collect_processes(memory.total_bytes) if include_processes else ProcessSummary()
        snapshot = ResourceSnapshot(
            timestamp=time.time(),
            cpu=cpu,
            memory=memory,
            disks=disks,
            primary_disk=primary_disk,
            network=network,
            processes=processes,
        )
        if record_history:
            self.history.append(snapshot)
        return snapshot


def format_tray_label(
    snapshot: ResourceSnapshot,
    mode: str = "compact",
    show_net: bool = True,
) -> str:
    """Format the live text label shown in the top tray bar (XAyatanaLabel)."""
    if mode == "icon-only":
        return ""

    cpu_pct = round(snapshot.cpu.percent)
    ram_pct = round(snapshot.memory.percent)
    disk = snapshot.primary_disk
    disk_pct = round(disk.percent) if disk else 0
    net = snapshot.network

    if mode == "detailed":
        ram_used = format_bytes(snapshot.memory.used_bytes, short=True)
        ram_total = format_bytes(snapshot.memory.total_bytes, short=True)
        if disk:
            dsk_used = format_bytes(disk.used_bytes, short=True)
            dsk_total = format_bytes(disk.total_bytes, short=True)
            dsk_part = f"DSK {dsk_used}/{dsk_total}"
        else:
            dsk_part = "DSK N/A"
        base = f"CPU {cpu_pct:2d}% | RAM {ram_used}/{ram_total} | {dsk_part}"
        if show_net:
            rx = format_rate(net.rx_bytes_per_sec, short=True)
            tx = format_rate(net.tx_bytes_per_sec, short=True)
            return f"{base} | ↓{rx} ↑{tx}"
        return base

    # Default: "compact"
    base = f"CPU {cpu_pct:2d}%  RAM {ram_pct:2d}%  DSK {disk_pct:2d}%"
    if show_net:
        rx = format_rate(net.rx_bytes_per_sec, short=True, compact_unit=True)
        tx = format_rate(net.tx_bytes_per_sec, short=True, compact_unit=True)
        return f"{base}  ↓{rx} ↑{tx}"
    return base
