#!/usr/bin/env bash
set -euo pipefail
umask 022

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
OUT_DIR="${1:-${PROJECT_DIR}/dist}"

VERSION="$(python3 - "${PROJECT_DIR}" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from tray_monitor import __version__
print(__version__)
PY
)"

APP_ID="tacho-rpm"
PKG_NAME="${APP_ID}"
ARCH="all"
DEB_PATH="${OUT_DIR}/${PKG_NAME}_${VERSION}_${ARCH}.deb"

STAGE_DIR="$(mktemp -d)"
trap 'rm -rf "${STAGE_DIR}"' EXIT

mkdir -p \
    "${STAGE_DIR}/DEBIAN" \
    "${STAGE_DIR}/usr/bin" \
    "${STAGE_DIR}/usr/lib/${APP_ID}/tray_monitor" \
    "${STAGE_DIR}/usr/lib/${APP_ID}/assets" \
    "${STAGE_DIR}/usr/share/applications" \
    "${STAGE_DIR}/usr/share/icons/hicolor/256x256/apps" \
    "${STAGE_DIR}/usr/share/icons/hicolor/scalable/apps"

# Copy application source (excluding __pycache__ / *.pyc)
install -m 0755 "${PROJECT_DIR}/${APP_ID}" "${STAGE_DIR}/usr/lib/${APP_ID}/${APP_ID}"
for pyfile in "${PROJECT_DIR}/tray_monitor/"*.py; do
    install -m 0644 "${pyfile}" "${STAGE_DIR}/usr/lib/${APP_ID}/tray_monitor/"
done

# Ensure fresh icons exist
python3 - "${PROJECT_DIR}" "${STAGE_DIR}/usr/lib/${APP_ID}/assets/${APP_ID}.png" "${STAGE_DIR}/usr/lib/${APP_ID}/assets/${APP_ID}.svg" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from tray_monitor.icon_renderer import save_static_app_icon, save_static_app_svg
save_static_app_icon(sys.argv[2], size=256)
save_static_app_svg(sys.argv[3], size=256)
PY

install -m 0644 "${STAGE_DIR}/usr/lib/${APP_ID}/assets/${APP_ID}.png" \
    "${STAGE_DIR}/usr/share/icons/hicolor/256x256/apps/${APP_ID}.png"
install -m 0644 "${STAGE_DIR}/usr/lib/${APP_ID}/assets/${APP_ID}.svg" \
    "${STAGE_DIR}/usr/share/icons/hicolor/scalable/apps/${APP_ID}.svg"

ln -sf "/usr/lib/${APP_ID}/${APP_ID}" "${STAGE_DIR}/usr/bin/${APP_ID}"

cat > "${STAGE_DIR}/usr/share/applications/${APP_ID}.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Tacho-RPM
GenericName=Resources & Processes Monitor
Comment=Real-time CPU, RAM, Storage, Network, and Process monitor in the system tray
Exec=/usr/bin/${APP_ID}
Icon=${APP_ID}
Terminal=false
Categories=System;Monitor;
StartupNotify=false
EOF

INSTALLED_SIZE="$(du -sk "${STAGE_DIR}/usr" | awk '{print $1}')"

cat > "${STAGE_DIR}/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: ${ARCH}
Installed-Size: ${INSTALLED_SIZE}
Depends: python3 (>= 3.8), python3-gi, gir1.2-gtk-3.0, python3-cairo, python3-pil
Maintainer: Abu Syafii <119866608+abusyafii@users.noreply.github.com>
Description: Tacho-RPM — Linux Resources & Processes Monitor
 Lightweight real-time CPU, RAM, Storage, Network, and Process monitor
 built natively for Wayland and X11 system trays using StatusNotifierItem,
 DBusMenu, and GTK3 + Cairo with zero pip dependencies.
EOF

mkdir -p "${OUT_DIR}"
chmod 0755 "${STAGE_DIR}" "${STAGE_DIR}/DEBIAN"
chmod 0644 "${STAGE_DIR}/DEBIAN/control"
dpkg-deb --build --root-owner-group "${STAGE_DIR}" "${DEB_PATH}"
echo "Built package: ${DEB_PATH}"
