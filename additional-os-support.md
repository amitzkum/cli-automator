# Additional OS & Packaging Format Support

Currently, CLI Automator ships with an automated **Linux AppImage** export script ([`scripts/build_appimage.sh`](scripts/build_appimage.sh)). This document outlines how to package the application for other Linux formats, macOS, and Windows.

---

## 1. Linux: `.deb` (Debian / Ubuntu)

1. Install packaging tools:
   ```bash
   sudo apt install dpkg-dev debhelper dh-python
   ```
2. Create a `debian/` directory or stage a package tree:
   - Install `src/cli_automator/` into `/usr/lib/cli-automator/`
   - Install a launcher script `/usr/bin/cli-automator`
   - Install `assets/cli-automator.desktop` into `/usr/share/applications/`
   - Install `assets/cli-automator.svg` into `/usr/share/icons/hicolor/scalable/apps/`
3. Declare `Depends: python3, python3-gi, python3-gi-cairo, gir1.2-gtk-4.0, gir1.2-adw-1` in `DEBIAN/control`.
4. Build with:
   ```bash
   dpkg-deb --build staging/ cli-automator_0.1.0_amd64.deb
   ```

## 2. Linux: Flatpak

1. Install `flatpak-builder` and the GNOME Platform/SDK runtime (`org.gnome.Platform//47`, `org.gnome.Sdk//47`).
2. Create a manifest `dev.cli_automator.App.yml` using `runtime: org.gnome.Platform` (which includes Python, PyGObject, GTK 4, and Libadwaita).
3. Note: To allow starting arbitrary host servers (`npm`, `node`, `python3`), grant `--talk-name=org.freedesktop.Flatpak` or `--filesystem=host` in `finish-args`, and spawn host commands via `flatpak-spawn --host`.
4. Build with:
   ```bash
   flatpak-builder --force-clean build-dir dev.cli_automator.App.yml
   flatpak build-bundle repo cli-automator.flatpak dev.cli_automator.App
   ```

---

## 3. macOS (`.app` / `.dmg`)

1. **Dependencies**: GTK 4 and Libadwaita can be installed via Homebrew (`brew install gtk4 libadwaita pygobject3`).
2. **Process & Port Detection Changes**:
   - macOS does not have `/proc`. Update `src/cli_automator/port_detector.py` to use `lsof -nP -iTCP -sTCP:LISTEN -p <pids>` or `psutil.net_connections()` instead of `/proc/net/tcp`.
   - Process alive/start-time checks (`is_pid_alive`) can use `ps -p <pid> -o lstart=` or `psutil.Process(pid).create_time()`.
3. **Bundling**:
   - Use **PyInstaller** or **py2app** (or `gtk-mac-bundler`) to bundle Python, GTK 4 dylibs, typelibs, and `assets/cli-automator.svg` (converted to `.icns` via `iconutil`) into `CLI Automator.app`.
   - Wrap into a `.dmg` with:
     ```bash
     hdiutil create -volname "CLI Automator" -srcfolder "dist/CLI Automator.app" -ov -format UDZO dist/CLI_Automator.dmg
     ```

---

## 4. Windows (`.exe` / `.msi`)

1. **Dependencies**: Install **MSYS2** (`ucrt64` environment) and install:
   ```bash
   pacman -S mingw-w64-ucrt-x86_64-gtk4 mingw-w64-ucrt-x86_64-libadwaita mingw-w64-ucrt-x86_64-python-gobject
   ```
   *(Alternatively, migrate the UI layer to PySide6/PyQt6 if native Windows wheels without MSYS2 are preferred.)*
2. **Process & Port Detection Changes**:
   - Windows does not have `/proc` or `os.killpg`.
   - Update `runner.py` to use `creationflags=subprocess.CREATE_NEW_PROCESS_GROUP` and `taskkill /PID <pid> /T /F` for stopping process trees.
   - Update `port_detector.py` to use `psutil.net_connections(kind="tcp")` or `netstat -ano` to map listening ports to descendant PIDs.
3. **Bundling**:
   - Run **PyInstaller** inside the MSYS2 UCRT64 shell (including GTK4/Adwaita DLLs and `lib/girepository-1.0` typelibs) with `--windowed --icon=assets/cli-automator.ico`.
   - Package the resulting `dist/CLI_Automator/` folder into an installer using **Inno Setup** or **WiX Toolset** (`.msi`).
