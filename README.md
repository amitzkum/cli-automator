<p align="center">
  <img src="assets/cli-automator.svg" width="96" height="96" alt="CLI Automator Icon" />
</p>

<h1 align="center">CLI Automator</h1>

<p align="center">
  A lightweight Linux desktop app (Python + GTK 4 / Libadwaita) for running and managing local web servers and scripts.
</p>

---

## Features

- **Manage Multiple Runs**: Add, edit, and delete server/script configurations with a display name, working directory (`cd` target), shell command (e.g., `npm start`, `python3 -m http.server`), and an optional port.
- **Port Conflict Protection**: Validates that an assigned port (`1–65535`) is not already assigned to another run and is not currently in use on the system before saving. Automatically exports `PORT=<port>` to the child process.
- **Start & Stop Process Trees**: Launches commands in their own process group via `bash -lc` (resolving user toolchains like `nvm`, `pyenv`, `cargo`, `bun`, `volta`, and `~/.local/bin`) and cleanly terminates the entire process tree (`SIGTERM` → `SIGKILL` fallback) when stopped.
- **Automatic `localhost:<port>` Detection**: Inspects `/proc` process trees and `/proc/net/tcp{,6}` listening sockets (with log-line fallback) and displays clickable `localhost:<port>` links that open in your browser.
- **Persistent Process Tracking**: Servers started by CLI Automator stay running if you close the app window. Reopening the app automatically re-attaches to still-running processes, restores recent logs, detects active ports, and lets you stop them.
- **Live Output Logs**: Streams per-run stdout/stderr logs in real time with auto-scroll and a **Clear Logs** button.
- **Built-in About Dialog**: Header menu → **About CLI Automator** shows the creator (**Amit Kumar**), version, and build release date.

---

## Quick Start

### Option 1: Run the AppImage (Recommended)

Download `CLI_Automator-0.1.0-x86_64.AppImage` from the [Releases](../../releases) page, then:

```bash
chmod +x CLI_Automator-0.1.0-x86_64.AppImage
./CLI_Automator-0.1.0-x86_64.AppImage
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

1. Click **Add Run** in the top-right header bar.
2. Enter a **Name** (e.g., `Frontend`), choose the **Directory** containing your project, enter the **Command** (e.g., `npm start`), and optionally specify a **Port** (e.g., `3000`).
3. Click **Save**, then click **Start**.
4. Once the server binds to a port, a clickable **`localhost:<port>`** badge appears on the row.
5. Click **Stop** to terminate the server and all its child processes.

> **Config & Logs Location**: Saved runs are stored in `~/.config/cli-automator/runs.json`, active process tracking in `~/.config/cli-automator/active_runs.json`, and per-run logs in `~/.config/cli-automator/logs/`.

---

## Building the AppImage Locally

Generate a self-contained `x86_64` AppImage (bundling Python, PyGObject/Cairo, GTK 4, Libadwaita, typelibs, GSettings schemas, and icons) into `dist/`:

```bash
./scripts/build_appimage.sh
```

For packaging instructions for other formats and operating systems (`.deb`, Flatpak, macOS, Windows), see [additional-os-support.md](additional-os-support.md).

---

## Running Tests

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

---

## Project Structure

```text
cli-automator/
├── assets/                   # App icon (SVG & PNG)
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
