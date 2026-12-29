#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
APP_ID="tacho-rpm"
LEGACY_APP_IDS=("tacho-rm" "tray-resource-monitor")
APP_NAME="Tacho-RPM"
APP_SUBTITLE="Resources & Processes Monitor"
BIN_DIR="${HOME}/.local/bin"
XDG_DATA_HOME="${XDG_DATA_HOME:-${HOME}/.local/share}"
XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-${HOME}/.config}"
APPS_DIR="${XDG_DATA_HOME}/applications"
AUTOSTART_DIR="${XDG_CONFIG_HOME}/autostart"
ICON_PATH="${SCRIPT_DIR}/assets/${APP_ID}.png"
EXEC_SRC="${SCRIPT_DIR}/${APP_ID}"
EXEC_LINK="${BIN_DIR}/${APP_ID}"

usage() {
    cat <<EOF
Usage: $0 [install|uninstall|autostart|no-autostart]

  install       Install CLI symlink in ~/.local/bin and desktop launcher (default)
  uninstall     Remove CLI symlink, desktop launcher, and autostart entry
  autostart     Enable autostart on login (~/.config/autostart)
  no-autostart  Disable autostart on login
EOF
}

ensure_icon() {
    mkdir -p "${SCRIPT_DIR}/assets"
    python3 - "${SCRIPT_DIR}" "${ICON_PATH}" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from tray_monitor.icon_renderer import save_static_app_icon
save_static_app_icon(sys.argv[2], size=256)
PY
}

cleanup_legacy() {
    local mode="$1"
    for legacy in "${LEGACY_APP_IDS[@]}"; do
        if [[ "${mode}" == "install" || "${mode}" == "uninstall" ]]; then
            rm -f "${BIN_DIR}/${legacy}" "${APPS_DIR}/${legacy}.desktop"
        fi
        if [[ "${mode}" == "autostart" || "${mode}" == "no-autostart" || "${mode}" == "uninstall" ]]; then
            rm -f "${AUTOSTART_DIR}/${legacy}.desktop"
        fi
    done
}

write_desktop_file() {
    local target="$1"
    local is_autostart="$2"
    mkdir -p "$(dirname "${target}")"
    cat > "${target}" <<EOF
[Desktop Entry]
Type=Application
Name=${APP_NAME}
GenericName=${APP_SUBTITLE}
Comment=Real-time CPU, RAM, Storage, Network, and Process monitor in the system tray
Exec=${EXEC_LINK}
Icon=${ICON_PATH}
Terminal=false
Categories=System;Monitor;
StartupNotify=false
EOF
    if [[ "${is_autostart}" == "1" ]]; then
        cat >> "${target}" <<EOF
X-GNOME-Autostart-enabled=true
X-GNOME-Autostart-Delay=3
EOF
    fi
}

cmd="${1:-install}"
case "${cmd}" in
    install)
        chmod +x "${EXEC_SRC}"
        ensure_icon
        mkdir -p "${BIN_DIR}" "${APPS_DIR}"
        cleanup_legacy install
        ln -sf "${EXEC_SRC}" "${EXEC_LINK}"
        write_desktop_file "${APPS_DIR}/${APP_ID}.desktop" 0
        echo "Installed:"
        echo "  CLI      : ${EXEC_LINK}"
        echo "  Launcher : ${APPS_DIR}/${APP_ID}.desktop"
        echo "  Icon     : ${ICON_PATH}"
        echo ""
        echo "Run with: ${EXEC_LINK} &"
        echo "Or search for '${APP_NAME}' in your application launcher."
        ;;
    autostart)
        chmod +x "${EXEC_SRC}"
        ensure_icon
        mkdir -p "${BIN_DIR}"
        cleanup_legacy autostart
        ln -sf "${EXEC_SRC}" "${EXEC_LINK}"
        write_desktop_file "${AUTOSTART_DIR}/${APP_ID}.desktop" 1
        echo "Autostart enabled: ${AUTOSTART_DIR}/${APP_ID}.desktop"
        ;;
    no-autostart)
        rm -f "${AUTOSTART_DIR}/${APP_ID}.desktop"
        cleanup_legacy no-autostart
        echo "Autostart disabled."
        ;;
    uninstall)
        rm -f "${EXEC_LINK}" "${APPS_DIR}/${APP_ID}.desktop" "${AUTOSTART_DIR}/${APP_ID}.desktop"
        cleanup_legacy uninstall
        echo "Launcher, symlink, and autostart entry removed."
        ;;
    -h|--help)
        usage
        ;;
    *)
        usage
        exit 1
        ;;
esac
