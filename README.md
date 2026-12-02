<p align="center">
  <img src="assets/cli-automator.svg" width="96" height="96" alt="CLI Automator Icon" />
</p>

<h1 align="center">CLI Automator</h1>

<p align="center">
  A lightweight Linux desktop app (Python + GTK 4 / Libadwaita) for running and managing local web servers and scripts.
</p>

---

## Screenshots

| Servers Tab | Add New Run Dialog |
| :---: | :---: |
| <img src="assets/Screenshot%20From%202026-12-02%2010-36-50.png" alt="Servers Tab" width="420" /> | <img src="assets/Screenshot%20From%202026-12-02%2010-37-48.png" alt="Add New Run Dialog" width="420" /> |

| Scripts Tab | Add New Script Dialog |
| :---: | :---: |
| <img src="assets/Screenshot%20From%202026-12-02%2010-38-02.png" alt="Scripts Tab" width="420" /> | <img src="assets/Screenshot%20From%202026-12-02%2010-38-13.png" alt="Add New Script Dialog" width="420" /> |

---

## Features

- **Servers Tab (Local Web Servers)**: Add, edit, and delete server configurations with a display name, working directory (`cd` target), shell command (e.g., `npm start`, `python3 -m http.server`), and an optional port.
- **Scripts Tab (Standalone Scripts)**: Register and run independent **Bash**, **Python**, **Lua**, **Shell**, or **Executable** scripts from a file or by **pasting script code directly** into the app. Validates interpreter/executable availability when saving, supports an optional **Custom Executable Path** (e.g., `/usr/bin/lua5.4` or a virtualenv interpreter), and accepts optional CLI arguments and working directory.
- **Port Conflict Protection**: Validates that an assigned port (`1–65535`) is not already assigned to another run and is not currently in use on the system before saving. Automatically exports `PORT=<port>` to the child process.
- **Start & Stop Process Trees**: Launches commands in their own process group via `bash -lc` (resolving user toolchains like `nvm`, `pyenv`, `cargo`, `bun`, `volta`, and `~/.local/bin`) and cleanly terminates the entire process tree (`SIGTERM` → `SIGKILL` fallback) when stopped.
- **Automatic `localhost:<port>` Detection**: Inspects `/proc` process trees and `/proc/net/tcp{,6}` listening sockets (with log-line fallback) and displays clickable `localhost:<port>` links that open in your browser.
- **Persistent Process Tracking**: Servers started by CLI Automator stay running if you close the app window. Reopening the app automatically re-attaches to still-running processes, restores recent logs, detects active ports, and lets you stop them.
- **Live Output Logs**: Streams per-run stdout/stderr logs in real time with auto-scroll and a **Clear Logs** button.

---

## Quick Start

### Option 1: Run the AppImage (Recommended)

Download `CLI_Automator-0.4.0-x86_64.AppImage` from the [Releases](../../releases) page, then:

```bash
chmod +x CLI_Automator-0.4.0-x86_64.AppImage
./CLI_Automator-0.4.0-x86_64.AppImage
```

### Option 2: Run from Source

Requires Python 3 and Ubuntu's pre-installed `python3-gi` (GTK 4 + Libadwaita) inside `.venv`:

```bash
./run.sh
```

Or directly via the virtual environment:

```bash
PYTHONPATH=src .venv/bin/python -m cli_automator
```

---

## Usage

### Servers Tab
1. Click **Add Run** in the top-right header bar.
2. Enter a **Name** (e.g., `Frontend`), choose the **Directory** containing your project, enter the **Command** (e.g., `npm start`), and optionally specify a **Port** (e.g., `3000`).
3. Click **Save**, then click **Start**.
4. Once the server binds to a port, a clickable **`localhost:<port>`** badge appears on the row.
5. Click **Stop** to terminate the server and all its child processes.

### Scripts Tab
1. Switch to the **Scripts** tab and click **Add Script**.
2. Choose **Source**: **Script File** (pick a `.sh`, `.py`, `.lua`, etc. file) or **Paste Script** (paste or type script content directly).
3. Select an **Interpreter** (`Auto`, `Bash`, `Python`, `Lua`, `Shell`, or `Executable`), or provide an optional **Custom Executable Path** (e.g., `/usr/bin/lua5.4`).
4. Click **Save** (CLI Automator checks that the resolved interpreter or custom executable is available and executable), then click **Run**.

> **Config & Logs Location**: Server runs are stored in `~/.config/cli-automator/runs.json`, registered scripts in `~/.config/cli-automator/scripts.json`, pasted inline scripts in `~/.config/cli-automator/scripts/`, active process tracking in `~/.config/cli-automator/active_runs.json`, and per-run logs in `~/.config/cli-automator/logs/`.

---

## Building the AppImage Locally

Generate a self-contained `x86_64` AppImage (bundling Python, PyGObject/Cairo, GTK 4, Libadwaita, typelibs, GSettings schemas, and icons) into `dist/`:

```bash
./scripts/build_appimage.sh
```

For packaging instructions for other formats and operating systems (`.deb`, Flatpak, macOS, Windows), see [additional-os-support.md](additional-os-support.md).

---

## Publishing a New Release (GitHub Releases)

### Option A: Automatic Release via GitHub Actions (Recommended)

1. Update `__version__` in [src/cli_automator/__init__.py](src/cli_automator/__init__.py) and commit your changes:
   ```bash
   git add -A
   git commit -m "Release v0.1.0"
   git push origin main
   ```
2. Create and push a version tag starting with `v`:
   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```
3. The [Release AppImage workflow](.github/workflows/release.yml) automatically runs the unit tests, builds the AppImage, and publishes `CLI_Automator-<version>-x86_64.AppImage` to the repository's **Releases** page.

### Option B: Manual Upload via GitHub Web UI

1. Build the AppImage locally:
   ```bash
   ./scripts/build_appimage.sh
   ```
2. On GitHub, go to **Releases** → **Draft a new release**.
3. Create/select a tag (e.g., `v0.1.0`), fill in the release title and notes, and attach `dist/CLI_Automator-0.1.0-x86_64.AppImage`.
4. Click **Publish release**.

---

## Running Tests

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

---

## Project Structure

```text
cli-automator/
├── assets/                   # App icon (SVG & PNG) and screenshots
├── scripts/
│   └── build_appimage.sh     # Self-contained AppImage builder
├── src/cli_automator/
│   ├── __init__.py           # Version, author, and build date metadata
│   ├── __main__.py           # Module entry point
│   ├── app.py                # GTK 4 / Libadwaita GUI
│   ├── models.py             # RunConfig & JSON persistence
│   ├── port_detector.py      # /proc socket & process tree inspection
│   └── runner.py             # ProcessManager (start, stop, reattach, logs)
├── tests/
│   └── test_runner_and_store.py
├── additional-os-support.md  # Packaging notes for .deb, Flatpak, macOS, Windows
└── run.sh                    # Source launcher using .venv
```

---

## Author

Created by **Amit Kumar**.
