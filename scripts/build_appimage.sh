#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_NAME="CLI_Automator"
VERSION="$(python3 -c "import sys; sys.path.insert(0, '${ROOT_DIR}/src'); import cli_automator; print(cli_automator.__version__)")"
BUILD_DATE="$(date +%Y-%m-%d)"
ARCH="$(uname -m)"

BUILD_DIR="${ROOT_DIR}/build"
APPDIR="${BUILD_DIR}/AppDir"
DIST_DIR="${ROOT_DIR}/dist"
CACHE_DIR="${ROOT_DIR}/.cache"
OUT_APPIMAGE="${DIST_DIR}/${APP_NAME}-${VERSION}-${ARCH}.AppImage"

echo "==> Building ${APP_NAME} v${VERSION} (${BUILD_DATE}) for ${ARCH}"

rm -rf "${APPDIR}"
mkdir -p "${APPDIR}/usr/bin" \
         "${APPDIR}/usr/lib" \
         "${APPDIR}/usr/lib/girepository-1.0" \
         "${APPDIR}/usr/share/glib-2.0/schemas" \
         "${APPDIR}/usr/share/icons/hicolor/256x256/apps" \
         "${APPDIR}/usr/share/icons/hicolor/scalable/apps" \
         "${APPDIR}/usr/app/src" \
         "${DIST_DIR}" \
         "${CACHE_DIR}"

# 1. Copy application source & stamp build date
cp -r "${ROOT_DIR}/src/cli_automator" "${APPDIR}/usr/app/src/"
sed -i "s/__build_date__ = \".*\"/__build_date__ = \"${BUILD_DATE}\"/" \
    "${APPDIR}/usr/app/src/cli_automator/__init__.py"

# 2. Copy icons and .desktop entry
cp "${ROOT_DIR}/assets/cli-automator.png" "${APPDIR}/cli-automator.png"
cp "${ROOT_DIR}/assets/cli-automator.png" "${APPDIR}/usr/share/icons/hicolor/256x256/apps/cli-automator.png"
cp "${ROOT_DIR}/assets/cli-automator.svg" "${APPDIR}/usr/share/icons/hicolor/scalable/apps/cli-automator.svg"

cat > "${APPDIR}/cli-automator.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=CLI Automator
Comment=Run and manage local web servers and scripts
Exec=cli-automator
Icon=cli-automator
Categories=Development;Utility;
Terminal=false
EOF

# 3. Bundle Python runtime, stdlib, and PyGObject/Cairo bindings
PY_REAL="$(readlink -f "$(command -v python3)")"
PY_VER="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
cp -L "${PY_REAL}" "${APPDIR}/usr/bin/python3"
chmod +x "${APPDIR}/usr/bin/python3"

if [ -d "/usr/lib/python${PY_VER}" ]; then
    cp -r "/usr/lib/python${PY_VER}" "${APPDIR}/usr/lib/"
fi
mkdir -p "${APPDIR}/usr/lib/python${PY_VER}/site-packages"
for pkg in gi cairo; do
    PKG_PATH="$(python3 -c "import ${pkg}, pathlib; print(pathlib.Path(${pkg}.__file__).parent)")"
    cp -r "${PKG_PATH}" "${APPDIR}/usr/lib/python${PY_VER}/site-packages/"
done
# Also copy _gi* / _cairo* compiled extensions if placed alongside dist-packages
for ext in /usr/lib/python3/dist-packages/_gi*.so /usr/lib/python3/dist-packages/_cairo*.so; do
    [ -e "${ext}" ] && cp -L "${ext}" "${APPDIR}/usr/lib/python${PY_VER}/site-packages/" || true
done

# 4. Bundle GObject Introspection typelibs & GSettings schemas
TYPELIB_SRC="/usr/lib/${ARCH}-linux-gnu/girepository-1.0"
if [ -d "${TYPELIB_SRC}" ]; then
    cp -L "${TYPELIB_SRC}"/*.typelib "${APPDIR}/usr/lib/girepository-1.0/" 2>/dev/null || true
fi
if [ -d "/usr/share/glib-2.0/schemas" ]; then
    cp -r /usr/share/glib-2.0/schemas/* "${APPDIR}/usr/share/glib-2.0/schemas/" 2>/dev/null || true
    if command -v glib-compile-schemas >/dev/null 2>&1; then
        glib-compile-schemas "${APPDIR}/usr/share/glib-2.0/schemas" || true
    fi
fi

# 5. Bundle shared libraries (GTK4, Libadwaita, Python, GObject, Cairo, etc.)
# Exclude core glibc / graphics driver libraries that must come from the host.
EXCLUDE_REGEX='^(libc\.so|libm\.so|libdl\.so|libpthread\.so|librt\.so|libresolv\.so|libnss_|ld-linux|libstdc\+\+|libgcc_s|libGL|libEGL|libGLES|libdrm|libwayland|libX11|libxcb|libxkbcommon)'

collect_deps() {
    local target="$1"
    { ldd "${target}" 2>/dev/null || true; } | awk '/=> \// {print $3}' | while read -r lib; do
        local base
        base="$(basename "${lib}")"
        if [[ "${base}" =~ ${EXCLUDE_REGEX} ]]; then
            continue
        fi
        if [ ! -e "${APPDIR}/usr/lib/${base}" ]; then
            cp -L "${lib}" "${APPDIR}/usr/lib/${base}" 2>/dev/null || true
        fi
    done || true
}

collect_deps "${APPDIR}/usr/bin/python3"
while IFS= read -r so_file; do
    collect_deps "${so_file}"
done < <(find "${APPDIR}/usr/lib/python${PY_VER}" -name '*.so')
for core_lib in libgtk-4.so.1 libadwaita-1.so.0 libgirepository-1.0.so.1 libgirepository-2.0.so.0; do
    FOUND="$(ldconfig -p | awk -v name="${core_lib}" '$1 == name {print $NF; exit}' || true)"
    if [ -n "${FOUND}" ] && [ -e "${FOUND}" ]; then
        cp -L "${FOUND}" "${APPDIR}/usr/lib/" || true
        collect_deps "${FOUND}"
    fi
done

# 6. Create AppRun entrypoint
cat > "${APPDIR}/AppRun" <<EOF
#!/usr/bin/env bash
set -euo pipefail
HERE="\$(cd "\$(dirname "\${BASH_SOURCE[0]}")" && pwd)"

export PYTHONHOME="\${HERE}/usr"
export PYTHONPATH="\${HERE}/usr/app/src:\${HERE}/usr/lib/python${PY_VER}:\${HERE}/usr/lib/python${PY_VER}/lib-dynload:\${HERE}/usr/lib/python${PY_VER}/site-packages"
export LD_LIBRARY_PATH="\${HERE}/usr/lib\${LD_LIBRARY_PATH:+:\${LD_LIBRARY_PATH}}"
export GI_TYPELIB_PATH="\${HERE}/usr/lib/girepository-1.0"
export GSETTINGS_SCHEMA_DIR="\${HERE}/usr/share/glib-2.0/schemas"
export XDG_DATA_DIRS="\${HERE}/usr/share:\${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"

exec "\${HERE}/usr/bin/python3" -m cli_automator "\$@"
EOF
chmod +x "${APPDIR}/AppRun"

# 7. Obtain appimagetool and package the AppImage
APPIMAGETOOL_BIN="$(command -v appimagetool || true)"
if [ -z "${APPIMAGETOOL_BIN}" ]; then
    APPIMAGETOOL_BIN="${CACHE_DIR}/appimagetool-${ARCH}.AppImage"
    if [ ! -x "${APPIMAGETOOL_BIN}" ]; then
        echo "==> Downloading appimagetool for ${ARCH}..."
        curl -fsSL -o "${APPIMAGETOOL_BIN}" \
            "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-${ARCH}.AppImage"
        chmod +x "${APPIMAGETOOL_BIN}"
    fi
fi

echo "==> Packaging ${OUT_APPIMAGE}..."
ARCH="${ARCH}" "${APPIMAGETOOL_BIN}" --appimage-extract-and-run "${APPDIR}" "${OUT_APPIMAGE}"
chmod +x "${OUT_APPIMAGE}"
echo "==> Done! AppImage created at: ${OUT_APPIMAGE}"
