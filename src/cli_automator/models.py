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


@dataclass
class ScriptConfig:
    """Configuration for an independently registered script (bash, python, lua, etc.)."""

    name: str
    script_path: str
    script_type: str = "auto"  # auto | bash | python | lua | sh | executable
    directory: str = ""
    args: str = ""
    id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ScriptConfig":
        stype = str(data.get("script_type", "auto")).strip().lower()
        if stype not in SCRIPT_TYPES:
            stype = "auto"
        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            name=str(data.get("name", "")).strip(),
            script_path=str(data.get("script_path", "")).strip(),
            script_type=stype,
            directory=str(data.get("directory", "")).strip(),
            args=str(data.get("args", "")).strip(),
        )

    def to_run_config(self) -> RunConfig:
        """Resolve script into a RunConfig executable by ProcessManager."""
        work_dir, command = resolve_script_execution(self)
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


def resolve_script_execution(script: ScriptConfig) -> Tuple[str, str]:
    """Return (working_directory, shell_command) for a ScriptConfig."""
    script_file = Path(script.script_path).expanduser()
    work_dir = (
        str(Path(script.directory).expanduser())
        if script.directory.strip()
        else str(script_file.parent)
    )

    quoted_script = shlex.quote(str(script_file))
    stype = script.script_type.lower()

    if stype == "auto":
        ext = script_file.suffix.lower()
        if script_file.exists() and os.access(script_file, os.X_OK) and _has_shebang(script_file):
            stype = "executable"
        elif ext == ".sh":
            stype = "bash"
        elif ext == ".py":
            stype = "python"
        elif ext == ".lua":
            stype = "lua"
        elif ext == ".js":
            stype = "node"
        elif ext == ".rb":
            stype = "ruby"
        elif ext == ".pl":
            stype = "perl"
        elif script_file.exists() and os.access(script_file, os.X_OK):
            stype = "executable"
        else:
            stype = "bash"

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
                if cfg.name and cfg.script_path:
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


SCRIPT_TYPES = ("auto", "bash", "python", "lua", "sh", "executable")


@dataclass
class ScriptConfig:
    """Configuration for an independently registered script (bash, python, lua, etc.)."""

    name: str
    script_path: str
    script_type: str = "auto"  # auto | bash | python | lua | sh | executable
    directory: str = ""
    args: str = ""
    id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ScriptConfig":
        stype = str(data.get("script_type", "auto")).strip().lower()
        if stype not in SCRIPT_TYPES:
            stype = "auto"
        return cls(
            id=str(data.get("id") or uuid.uuid4()),
            name=str(data.get("name", "")).strip(),
            script_path=str(data.get("script_path", "")).strip(),
            script_type=stype,
            directory=str(data.get("directory", "")).strip(),
            args=str(data.get("args", "")).strip(),
        )

    def to_run_config(self) -> RunConfig:
        """Resolve script into a RunConfig executable by ProcessManager."""
        work_dir, command = resolve_script_execution(self)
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


def resolve_script_execution(script: ScriptConfig) -> Tuple[str, str]:
    """Return (working_directory, shell_command) for a ScriptConfig."""
    script_file = Path(script.script_path).expanduser()
    work_dir = (
        str(Path(script.directory).expanduser())
        if script.directory.strip()
        else str(script_file.parent)
    )

    quoted_script = shlex.quote(str(script_file))
    stype = script.script_type.lower()

    if stype == "auto":
        ext = script_file.suffix.lower()
        if script_file.exists() and os.access(script_file, os.X_OK) and _has_shebang(script_file):
            stype = "executable"
        elif ext == ".sh":
            stype = "bash"
        elif ext == ".py":
            stype = "python"
        elif ext == ".lua":
            stype = "lua"
        elif ext == ".js":
            stype = "node"
        elif ext == ".rb":
            stype = "ruby"
        elif ext == ".pl":
            stype = "perl"
        elif script_file.exists() and os.access(script_file, os.X_OK):
            stype = "executable"
        else:
            stype = "bash"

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
                if cfg.name and cfg.script_path:
                    scripts.append(cfg)
        return scripts

    def save(self, scripts: List[ScriptConfig]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [s.to_dict() for s in scripts]
        tmp_path = self.path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_path.replace(self.path)
