from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple


DEFAULT_CONFIG_DIR = Path.home() / ".config" / "cli-automator"
DEFAULT_RUNS_FILE = DEFAULT_CONFIG_DIR / "runs.json"
DEFAULT_SCRIPTS_FILE = DEFAULT_CONFIG_DIR / "scripts.json"
DEFAULT_INLINE_SCRIPTS_DIR = DEFAULT_CONFIG_DIR / "scripts"
DEFAULT_ACTIVE_FILE = DEFAULT_CONFIG_DIR / "active_runs.json"
DEFAULT_LOGS_DIR = DEFAULT_CONFIG_DIR / "logs"


@dataclass
class RunConfig:
    """Configuration for a single runnable server or script."""

    name: str
    directory: str
    command: str
    port: Optional[int] = None
    id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "RunConfig":
        raw_port = data.get("port")
        port: Optional[int] = None
        if raw_port is not None and str(raw_port).strip() != "":
            try:
                parsed = int(raw_port)
                if 1 <= parsed <= 65535:
                    port = parsed
            except (TypeError, ValueError):
                port = None
        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            name=str(data.get("name", "")).strip(),
            directory=str(data.get("directory", "")).strip(),
            command=str(data.get("command", "")).strip(),
            port=port,
        )


class RunStore:
    """JSON-backed persistence for RunConfig entries."""

    def __init__(self, path: Path = DEFAULT_RUNS_FILE) -> None:
        self.path = Path(path)

    def load(self) -> List[RunConfig]:
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []
        if not isinstance(raw, list):
            return []
        runs: List[RunConfig] = []
        for item in raw:
            if isinstance(item, dict):
                cfg = RunConfig.from_dict(item)
                if cfg.name and cfg.command:
                    runs.append(cfg)
        return runs

    def save(self, runs: List[RunConfig]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [run.to_dict() for run in runs]
        tmp_path = self.path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_path.replace(self.path)


SCRIPT_TYPES = ("auto", "bash", "python", "lua", "sh", "executable")
SCRIPT_SOURCE_TYPES = ("file", "inline")


@dataclass
class ScriptConfig:
    """Configuration for an independently registered script (file or pasted inline)."""

    name: str
    script_path: str = ""
    script_type: str = "auto"  # auto | bash | python | lua | sh | executable
    directory: str = ""
    args: str = ""
    source_type: str = "file"  # file | inline
    script_content: str = ""
    custom_executable: str = ""
    id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ScriptConfig":
        stype = str(data.get("script_type", "auto")).strip().lower()
        if stype not in SCRIPT_TYPES:
            stype = "auto"
        script_path = str(data.get("script_path", "")).strip()
        script_content = str(data.get("script_content", ""))
        raw_source = str(data.get("source_type", "")).strip().lower()
        if raw_source in SCRIPT_SOURCE_TYPES:
            source_type = raw_source
        elif not script_path and script_content.strip():
            source_type = "inline"
        else:
            source_type = "file"
        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            name=str(data.get("name", "")).strip(),
            script_path=script_path,
            script_type=stype,
            directory=str(data.get("directory", "")).strip(),
            args=str(data.get("args", "")).strip(),
            source_type=source_type,
            script_content=script_content,
            custom_executable=str(data.get("custom_executable", "")).strip(),
        )

    def to_run_config(
        self,
        inline_scripts_dir: Path = DEFAULT_INLINE_SCRIPTS_DIR,
    ) -> RunConfig:
        """Resolve script into a RunConfig executable by ProcessManager."""
        work_dir, command = resolve_script_execution(
            self, inline_scripts_dir=inline_scripts_dir
        )
        return RunConfig(
            id=self.id,
            name=self.name,
            directory=work_dir,
            command=command,
            port=None,
        )


def _has_shebang(path: Path) -> bool:
    try:
        with path.open("rb") as fp:
            return fp.read(2) == b"#!"
    except OSError:
        return False


def _read_first_line(script: ScriptConfig) -> str:
    if script.source_type == "inline":
        lines = script.script_content.lstrip().splitlines()
        return lines[0].strip() if lines else ""
    try:
        with Path(script.script_path).expanduser().open("r", encoding="utf-8", errors="replace") as fp:
            return fp.readline().strip()
    except OSError:
        return ""


def _check_shebang_executable(first_line: str) -> Optional[str]:
    """Verify the interpreter referenced by a #! shebang exists, if any."""
    if not first_line.startswith("#!"):
        return None
    parts = first_line[2:].strip().split()
    if not parts:
        return None
    interp = parts[0]
    if interp == "/usr/bin/env" or Path(interp).name == "env":
        # Handle optional -S flag in #!/usr/bin/env -S ...
        idx = 1
        while idx < len(parts) and parts[idx].startswith("-"):
            idx += 1
        if idx >= len(parts):
            return None
        cmd = parts[idx]
        if shutil.which(cmd) is None:
            return (
                f"Shebang interpreter '{cmd}' was not found in PATH. "
                "Install it or specify a custom executable path."
            )
        return None
    interp_path = Path(interp)
    if not interp_path.is_file() or not os.access(interp_path, os.X_OK):
        return (
            f"Shebang interpreter not found or not executable: {interp}. "
            "Specify a custom executable path or select a different interpreter."
        )
    return None


def _detect_auto_type(script: ScriptConfig, script_file: Optional[Path] = None) -> str:
    """Resolve 'auto' script_type to a concrete interpreter key."""
    if script.source_type == "inline":
        first_line = _read_first_line(script)
        if first_line.startswith("#!"):
            return "executable"
        ext = _inline_extension(script)
    else:
        sf = script_file or Path(script.script_path).expanduser()
        if sf.exists() and os.access(sf, os.X_OK) and _has_shebang(sf):
            return "executable"
        ext = sf.suffix.lower()

    ext_map = {
        ".sh": "bash",
        ".py": "python",
        ".lua": "lua",
        ".js": "node",
        ".rb": "ruby",
        ".pl": "perl",
    }
    if ext in ext_map:
        return ext_map[ext]
    if script.source_type == "file":
        sf = script_file or Path(script.script_path).expanduser()
        if sf.exists() and os.access(sf, os.X_OK):
            return "executable"
    return "bash"


def check_script_executable(script: ScriptConfig) -> Optional[str]:
    """Return an error message if the script's interpreter/executable is unavailable, else None."""
    custom = script.custom_executable.strip()
    if custom:
        if "/" in custom or custom.startswith("~"):
            exe = Path(custom).expanduser()
            if not exe.exists() or not exe.is_file():
                return f"Custom executable not found: {exe}"
            if not os.access(exe, os.X_OK):
                return f"Custom executable is not executable: {exe}"
            return None
        if shutil.which(custom) is None:
            return f"Custom executable '{custom}' was not found in PATH."
        return None

    stype = script.script_type.lower()
    if stype == "auto":
        stype = _detect_auto_type(script)

    if stype == "python":
        if not (shutil.which("python3") or (sys.executable and Path(sys.executable).exists())):
            return (
                "Python interpreter ('python3') was not found. "
                "Install Python 3 or specify a custom executable path."
            )
        return None
    if stype == "lua":
        if not (shutil.which("lua") or shutil.which("luajit")):
            return (
                "Lua interpreter ('lua' or 'luajit') was not found in PATH. "
                "Install Lua or specify a custom executable path."
            )
        return None
    if stype in ("bash", "sh", "node", "ruby", "perl"):
        if shutil.which(stype) is None:
            return (
                f"Interpreter '{stype}' was not found in PATH. "
                "Install it or specify a custom executable path."
            )
        return None
    if stype == "executable":
        first_line = _read_first_line(script)
        if script.source_type == "file":
            sf = Path(script.script_path).expanduser()
            if not os.access(sf, os.X_OK):
                return (
                    f"Script file is not executable: {sf}. "
                    "Mark it executable (chmod +x) or choose an interpreter / custom executable."
                )
        elif not first_line.startswith("#!"):
            return (
                "Executable mode for pasted scripts requires a #! shebang "
                "or a custom executable path."
            )
        return _check_shebang_executable(first_line)

    return None


def _inline_extension(script: ScriptConfig) -> str:
    """Choose a file extension for a materialized inline script."""
    stype = script.script_type.lower()
    if stype == "python":
        return ".py"
    if stype == "lua":
        return ".lua"
    if stype in ("bash", "sh"):
        return ".sh"
    first_line = script.script_content.lstrip().splitlines()[0] if script.script_content.strip() else ""
    if first_line.startswith("#!"):
        lowered = first_line.lower()
        if "python" in lowered:
            return ".py"
        if "lua" in lowered:
            return ".lua"
        if "node" in lowered:
            return ".js"
        if "ruby" in lowered:
            return ".rb"
        if "perl" in lowered:
            return ".pl"
    return ".sh"


def materialize_inline_script(
    script: ScriptConfig,
    inline_scripts_dir: Path = DEFAULT_INLINE_SCRIPTS_DIR,
) -> Path:
    """Write an inline script's content to a managed executable file and return its path."""
    inline_scripts_dir = Path(inline_scripts_dir)
    inline_scripts_dir.mkdir(parents=True, exist_ok=True)
    ext = _inline_extension(script)
    target = inline_scripts_dir / f"{script.id}{ext}"
    # Remove stale files for this script id with a different extension
    for old in inline_scripts_dir.glob(f"{script.id}.*"):
        if old != target:
            try:
                old.unlink()
            except OSError:
                pass
    content = script.script_content
    if content and not content.endswith("\n"):
        content += "\n"
    target.write_text(content, encoding="utf-8")
    try:
        target.chmod(0o755)
    except OSError:
        pass
    return target


def cleanup_inline_script(
    script_id: str,
    inline_scripts_dir: Path = DEFAULT_INLINE_SCRIPTS_DIR,
) -> None:
    """Remove any materialized files for a deleted inline script."""
    inline_scripts_dir = Path(inline_scripts_dir)
    if not inline_scripts_dir.exists():
        return
    for path in inline_scripts_dir.glob(f"{script_id}.*"):
        try:
            path.unlink()
        except OSError:
            pass


def resolve_script_execution(
    script: ScriptConfig,
    inline_scripts_dir: Path = DEFAULT_INLINE_SCRIPTS_DIR,
) -> Tuple[str, str]:
    """Return (working_directory, shell_command) for a ScriptConfig."""
    if script.source_type == "inline":
        script_file = materialize_inline_script(
            script, inline_scripts_dir=inline_scripts_dir
        )
        default_dir = str(Path.home())
    else:
        script_file = Path(script.script_path).expanduser()
        default_dir = str(script_file.parent)

    work_dir = (
        str(Path(script.directory).expanduser())
        if script.directory.strip()
        else default_dir
    )

    quoted_script = shlex.quote(str(script_file))
    custom = script.custom_executable.strip()
    if custom:
        if "/" in custom or custom.startswith("~"):
            exe_bin = str(Path(custom).expanduser())
        else:
            exe_bin = shutil.which(custom) or custom
        base_cmd = f"{shlex.quote(exe_bin)} {quoted_script}"
    else:
        stype = script.script_type.lower()
        if stype == "auto":
            stype = _detect_auto_type(script, script_file=script_file)

        if stype == "executable":
            base_cmd = quoted_script
        elif stype == "python":
            py_bin = shutil.which("python3") or sys.executable
            base_cmd = f"{shlex.quote(py_bin)} {quoted_script}"
        elif stype == "lua":
            lua_bin = shutil.which("lua") or shutil.which("luajit") or "lua"
            base_cmd = f"{shlex.quote(lua_bin)} {quoted_script}"
        elif stype in ("bash", "sh", "node", "ruby", "perl"):
            base_cmd = f"{stype} {quoted_script}"
        else:
            base_cmd = f"bash {quoted_script}"

    if script.args.strip():
        base_cmd = f"{base_cmd} {script.args.strip()}"

    return work_dir, base_cmd


class ScriptStore:
    """JSON-backed persistence for ScriptConfig entries."""

    def __init__(self, path: Path = DEFAULT_SCRIPTS_FILE) -> None:
        self.path = Path(path)

    def load(self) -> List[ScriptConfig]:
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []
        if not isinstance(raw, list):
            return []
        scripts: List[ScriptConfig] = []
        for item in raw:
            if isinstance(item, dict):
                cfg = ScriptConfig.from_dict(item)
                has_source = (
                    (cfg.source_type == "inline" and bool(cfg.script_content.strip()))
                    or (cfg.source_type == "file" and bool(cfg.script_path))
                )
                if cfg.name and has_source:
                    scripts.append(cfg)
        return scripts

    def save(self, scripts: List[ScriptConfig]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [s.to_dict() for s in scripts]
        tmp_path = self.path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_path.replace(self.path)


@dataclass
class ActiveRunRecord:
    """Persisted metadata for a running process so it can be re-attached on restart."""

    run_id: str
    pid: int
    pgid: int
    start_time: Optional[int]
    log_file: str

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Optional["ActiveRunRecord"]:
        try:
            return cls(
                run_id=str(data["run_id"]),
                pid=int(data["pid"]),
                pgid=int(data["pgid"]),
                start_time=(
                    int(data["start_time"])
                    if data.get("start_time") is not None
                    else None
                ),
                log_file=str(data.get("log_file", "")),
            )
        except (KeyError, TypeError, ValueError):
            return None


class ActiveRunStore:
    """JSON-backed persistence for currently active/backgrounded processes."""

    def __init__(self, path: Path = DEFAULT_ACTIVE_FILE) -> None:
        self.path = Path(path)

    def load(self) -> Dict[str, ActiveRunRecord]:
        if not self.path.exists():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
        if not isinstance(raw, dict):
            return {}
        records: Dict[str, ActiveRunRecord] = {}
        for run_id, item in raw.items():
            if isinstance(item, dict):
                rec = ActiveRunRecord.from_dict(item)
                if rec is not None:
                    records[str(run_id)] = rec
        return records

    def save(self, records: Dict[str, ActiveRunRecord]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {rid: rec.to_dict() for rid, rec in records.items()}
        tmp_path = self.path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_path.replace(self.path)
