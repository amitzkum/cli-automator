# CLI Automator

A lightweight Linux desktop app (Python + GTK 4 / Libadwaita) for running and managing local web servers and scripts.

Created by **Amit Kumar**.

## Features

- **Add / Edit / Delete Runs**: Configure a display name, working directory (`cd` target), shell command (e.g., `npm start`, `python3 -m http.server`), and an optional port.
- **Port Conflict Check**: Validates that an assigned port is valid (`1–65535`), not assigned to another run, and not already in use on the machine before saving. Exports `PORT=<port>` to the child process.
- **Start / Stop Controls**: Launches commands in their own process group via `bash -lc` (automatically resolving user toolchains such as `nvm`, `pyenv`, `cargo`, `bun`, `volta`, and `~/.local/bin`) and cleanly stops the entire process tree (`SIGTERM` → `SIGKILL` fallback).
- **Automatic `localhost:<port>` Detection**: Inspects `/proc` process trees and `/proc/net/tcp{,6}` listening sockets (with log-line fallback) and displays clickable `localhost:<port>` links.
- **Persistent Process Tracking**: Processes started by the app keep running if the app window is closed; when the app is reopened, it automatically re-attaches to still-running processes, restores their logs, detects their ports, and lets you stop them.
- **Live Output Logs**: Streams per-run stdout/stderr logs with auto-scroll and a **Clear Logs** button.
- **About Menu**: Header menu → **About CLI Automator** displays the creator, version, and build release date.

## Running from Source

Uses Ubuntu's pre-installed `python3-gi` (GTK 4 / Libadwaita) inside `.venv`:

```bash
./run.sh
```

Or directly via the virtual environment:

```bash
PYTHONPATH=src .venv/bin/python -m cli_automator
```

## Building the Self-Contained AppImage

Generate a standalone `x86_64` AppImage (bundling Python, PyGObject/Cairo, GTK 4, Libadwaita, typelibs, GSettings schemas, and icons) in `dist/`:

```bash
./scripts/build_appimage.sh
```

Run the generated AppImage:

```bash
./dist/CLI_Automator-0.1.0-x86_64.AppImage
```

For instructions on packaging for other formats and operating systems (`.deb`, Flatpak, macOS, Windows), see [additional-os-support.md](additional-os-support.md).

## Running Tests

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```
