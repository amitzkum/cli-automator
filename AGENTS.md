# AGENTS.md

Context and working guide for AI coding agents working on **CLI Automator**.

## Project Overview
CLI Automator is a Linux desktop application (Python + GTK 4 / Libadwaita) for running and managing local web servers and standalone scripts.

- **Current version**: Defined in `src/cli_automator/__init__.py` (`__version__`, `__author__`, `__build_date__`).
- **Two main tabs** in `MainWindow` (`src/cli_automator/app.py`):
  1. **Servers**: Manages `RunConfig` entries (name, working directory, shell command, optional port), live `localhost:<port>` detection, process re-attachment across app restarts, and live log streaming.
  2. **Scripts**: Manages `ScriptConfig` entries supporting both file-based scripts (`source_type="file"`) and pasted inline scripts (`source_type="inline"`), interpreter selection (`auto`, `bash`, `python`, `lua`, `sh`, `executable`), optional `custom_executable` path, CLI arguments, and working directory.

## Repository Structure
- `src/cli_automator/__init__.py` — Package metadata (`__version__`, `__author__`, `__build_date__`).
- `src/cli_automator/__main__.py` — Module entrypoint (`python -m cli_automator`).
- `src/cli_automator/app.py` — GTK 4 / Libadwaita GUI (`RunDialog`, `ScriptDialog`, `RunRow`, `ScriptRow`, `MainWindow`, `CliAutomatorApp`).
- `src/cli_automator/models.py` — Dataclasses & JSON stores (`RunConfig`/`RunStore`, `ScriptConfig`/`ScriptStore`, `ActiveRunRecord`/`ActiveRunStore`), inline script materialization/cleanup (`materialize_inline_script`, `cleanup_inline_script`), executable validation (`check_script_executable`), and command resolution (`resolve_script_execution`).
- `src/cli_automator/runner.py` — `ProcessManager` (launches commands in process groups via `bash -lc`, streams logs, stops process trees, re-attaches active runs).
- `src/cli_automator/port_detector.py` — `/proc` socket & process tree inspection (`is_port_in_use`, `extract_port_from_log`).
- `tests/test_runner_and_store.py` — `unittest` suite for stores, port detection, script resolution/validation, and `ProcessManager`.
- `scripts/build_appimage.sh` — Builds self-contained `x86_64` AppImage into `dist/CLI_Automator-<version>-<arch>.AppImage`.
- `.github/workflows/release.yml` — GitHub Actions workflow triggered on `v*` tags: runs unit tests, builds AppImage, and creates a GitHub Release.
- `run.sh` — Launches the app from source using `.venv`.

## Runtime Data Locations
- `~/.config/cli-automator/runs.json` — Saved server runs.
- `~/.config/cli-automator/scripts.json` — Saved scripts.
- `~/.config/cli-automator/scripts/` — Materialized inline/pasted scripts (`<id>.<ext>`).
- `~/.config/cli-automator/active_runs.json` — Active/backgrounded process metadata for re-attachment.
- `~/.config/cli-automator/logs/` — Per-run log files.

## Development & Testing Conventions
- **Run unit tests** (note: `pytest` is not installed in `.venv`; use `unittest`):
  ```bash
  PYTHONPATH=src python3 -m unittest discover -s tests -v
  ```
- **Run the app from source**:
  ```bash
  ./run.sh
  ```
- **Keep business logic out of GTK widgets**: Place validation, persistence, and execution resolution in `models.py` / `runner.py` / `port_detector.py` so they can be unit-tested headlessly without a display server.
- **Backward compatibility**: New fields on `RunConfig` or `ScriptConfig` must have defaults and safe `from_dict` fallbacks for existing user JSON files.
- **Keep `README.md` in sync**: Update `README.md` when adding user-facing features or bumping the release version.

## Release Workflow
1. Update `__version__` in `src/cli_automator/__init__.py` and update `README.md` if needed.
2. Run the full `unittest` suite and verify `./scripts/build_appimage.sh` succeeds locally.
3. Commit changes, tag with `v<version>`, and push both `main` and the tag (`git push origin main && git push origin v<version>`) to trigger `.github/workflows/release.yml`.
