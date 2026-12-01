from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Deque, Dict, List, Optional, Tuple

from .models import (
    DEFAULT_LOGS_DIR,
    ActiveRunRecord,
    ActiveRunStore,
    RunConfig,
)
from .port_detector import (
    extract_port_from_log,
    get_listening_ports_for_pid,
    get_process_start_time,
    is_pid_alive,
)


@dataclass
class RunState:
    """Runtime state for a configured RunConfig."""

    status: str = "stopped"  # "stopped" | "running" | "error"
    pid: Optional[int] = None
    ports: List[int] = field(default_factory=list)
    log_port: Optional[int] = None
    exit_code: Optional[int] = None
    error_message: Optional[str] = None
    logs: Deque[str] = field(default_factory=lambda: deque(maxlen=2000))


class ProcessManager:
    """Manages starting, stopping, log streaming, port detection, and re-attaching."""

    def __init__(
        self,
        on_output: Optional[Callable[[str, str], None]] = None,
        on_state_change: Optional[Callable[[str], None]] = None,
        active_store: Optional[ActiveRunStore] = None,
        logs_dir: Path = DEFAULT_LOGS_DIR,
    ) -> None:
        self._on_output = on_output
        self._on_state_change = on_state_change
        self._active_store = active_store or ActiveRunStore()
        self._logs_dir = Path(logs_dir)
        self._lock = threading.RLock()
        self._processes: Dict[str, subprocess.Popen] = {}
        self._active_records: Dict[str, ActiveRunRecord] = {}
        self._stopping: Dict[str, bool] = {}
        self._states: Dict[str, RunState] = {}

    def get_state(self, run_id: str) -> RunState:
        with self._lock:
            if run_id not in self._states:
                self._states[run_id] = RunState()
            return self._states[run_id]

    def is_running(self, run_id: str) -> bool:
        with self._lock:
            proc = self._processes.get(run_id)
            if proc is not None and proc.poll() is None:
                return True
            rec = self._active_records.get(run_id)
            if rec is not None and is_pid_alive(rec.pid, rec.start_time):
                return True
            return False

    def clear_logs(self, run_id: str) -> None:
        with self._lock:
            state = self.get_state(run_id)
            state.logs.clear()

    def reattach(self, runs: List[RunConfig]) -> List[str]:
        """Re-attach to processes started in a previous app session that are still alive."""
        saved = self._active_store.load()
        if not saved:
            return []

        valid_ids = {r.id for r in runs}
        reattached_ids: List[str] = []
        cleaned: Dict[str, ActiveRunRecord] = {}

        for run_id, rec in saved.items():
            if run_id not in valid_ids:
                continue
            if not is_pid_alive(rec.pid, rec.start_time):
                continue

            cleaned[run_id] = rec
            reattached_ids.append(run_id)

            with self._lock:
                self._active_records[run_id] = rec
                state = self.get_state(run_id)
                state.status = "running"
                state.pid = rec.pid
                state.ports = []
                state.log_port = None
                state.exit_code = None
                state.error_message = None

                log_path = Path(rec.log_file)
                offset = 0
                if log_path.exists():
                    try:
                        with log_path.open("r", encoding="utf-8", errors="replace") as fp:
                            lines = fp.readlines()
                            offset = fp.tell()
                        for line in lines[-500:]:
                            self._append_log_locked(run_id, line)
                            if state.log_port is None:
                                found = extract_port_from_log(line)
                                if found is not None:
                                    state.log_port = found
                    except OSError:
                        offset = 0
                self._append_log_locked(
                    run_id, f"[reattached] Tracking running process (pid={rec.pid})\n"
                )

            threading.Thread(
                target=self._monitor_reattached,
                args=(run_id, rec, offset),
                daemon=True,
            ).start()

        self._active_store.save(cleaned)
        return reattached_ids

    def start(self, run: RunConfig) -> None:
        with self._lock:
            if self.is_running(run.id):
                return

            state = self.get_state(run.id)
            work_dir = Path(run.directory).expanduser()
            if not work_dir.exists() or not work_dir.is_dir():
                state.status = "error"
                state.error_message = f"Directory does not exist: {work_dir}"
                state.pid = None
                state.ports = []
                state.log_port = None
                self._append_log_locked(
                    run.id, f"[error] Directory does not exist: {work_dir}\n"
                )
                self._notify_state(run.id)
                return

            self._logs_dir.mkdir(parents=True, exist_ok=True)
            log_path = self._logs_dir / f"{run.id}.log"
            try:
                log_fp = log_path.open("w", encoding="utf-8", errors="replace")
            except OSError as exc:
                state.status = "error"
                state.error_message = str(exc)
                self._append_log_locked(run.id, f"[error] Failed to open log: {exc}\n")
                self._notify_state(run.id)
                return

            env = self._build_command_env(run.port)

            bash_exe = shutil.which("bash")
            if bash_exe:
                # Explicitly cd after login-shell init in case profile scripts change cwd.
                wrapped_cmd = f"cd -- {shlex.quote(str(work_dir))} && {run.command}"
                popen_args: object = [bash_exe, "-lc", wrapped_cmd]
                use_shell = False
            else:
                popen_args = run.command
                use_shell = True

            try:
                proc = subprocess.Popen(
                    popen_args,
                    cwd=str(work_dir),
                    shell=use_shell,
                    env=env,
                    stdout=log_fp,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError as exc:
                log_fp.close()
                state.status = "error"
                state.error_message = str(exc)
                state.pid = None
                state.ports = []
                state.log_port = None
                self._append_log_locked(run.id, f"[error] Failed to start: {exc}\n")
                self._notify_state(run.id)
                return
            finally:
                # Child holds its own fd; closing parent's fd prevents SIGPIPE on app exit.
                try:
                    log_fp.close()
                except OSError:
                    pass

            try:
                pgid = os.getpgid(proc.pid)
            except OSError:
                pgid = proc.pid

            rec = ActiveRunRecord(
                run_id=run.id,
                pid=proc.pid,
                pgid=pgid,
                start_time=get_process_start_time(proc.pid),
                log_file=str(log_path),
            )

            self._processes[run.id] = proc
            self._active_records[run.id] = rec
            self._stopping[run.id] = False
            self._save_active_records_locked()

            state.status = "running"
            state.pid = proc.pid
            state.ports = []
            state.log_port = None
            state.exit_code = None
            state.error_message = None
            port_info = f" PORT={run.port}" if run.port is not None else ""
            self._append_log_locked(
                run.id,
                f"[started] cd {work_dir} &&{port_info} {run.command} (pid={proc.pid})\n",
            )

        self._notify_state(run.id)

        threading.Thread(
            target=self._tail_and_wait,
            args=(run.id, proc, log_path),
            daemon=True,
        ).start()

    def stop(self, run_id: str, timeout: float = 3.0, wait: bool = False) -> None:
        with self._lock:
            proc = self._processes.get(run_id)
            rec = self._active_records.get(run_id)
            if proc is None and rec is None:
                return
            if proc is not None and proc.poll() is not None and rec is None:
                return
            self._stopping[run_id] = True
            self._append_log_locked(run_id, "[stopping] Sending SIGTERM...\n")

        def _terminate() -> None:
            pid = proc.pid if proc is not None else rec.pid  # type: ignore[union-attr]
            pgid = rec.pgid if rec is not None else pid
            start_time = rec.start_time if rec is not None else None

            try:
                os.killpg(pgid, signal.SIGTERM)
            except ProcessLookupError:
                return
            except OSError:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass

            if proc is not None:
                try:
                    proc.wait(timeout=timeout)
                    return
                except subprocess.TimeoutExpired:
                    pass
            else:
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    if not is_pid_alive(pid, start_time):
                        return
                    time.sleep(0.1)

            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass

            if proc is not None:
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass

        if wait:
            _terminate()
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                with self._lock:
                    if run_id not in self._active_records:
                        break
                time.sleep(0.02)
        else:
            threading.Thread(target=_terminate, daemon=True).start()

    def stop_all(self, timeout: float = 3.0) -> None:
        with self._lock:
            running_ids = [
                rid for rid in list(self._active_records.keys()) if self.is_running(rid)
            ]
        for rid in running_ids:
            self.stop(rid, timeout=timeout, wait=True)

    def refresh_ports(self) -> List[str]:
        """Poll listening ports for all running processes. Returns changed run IDs."""
        with self._lock:
            running: List[Tuple[str, int]] = []
            for rid, rec in self._active_records.items():
                proc = self._processes.get(rid)
                if proc is not None:
                    if proc.poll() is None:
                        running.append((rid, proc.pid))
                elif is_pid_alive(rec.pid, rec.start_time):
                    running.append((rid, rec.pid))

        changed: List[str] = []
        for rid, pid in running:
            detected = get_listening_ports_for_pid(pid)
            with self._lock:
                state = self.get_state(rid)
                if not detected and state.log_port is not None:
                    new_ports = [state.log_port]
                else:
                    new_ports = detected
                if new_ports != state.ports:
                    state.ports = new_ports
                    changed.append(rid)
        return changed

    def _read_new_lines(self, run_id: str, log_path: Path, offset: int) -> int:
        if not log_path.exists():
            return offset
        try:
            with log_path.open("r", encoding="utf-8", errors="replace") as fp:
                fp.seek(offset)
                new_lines = fp.readlines()
                new_offset = fp.tell()
        except OSError:
            return offset

        for line in new_lines:
            with self._lock:
                state = self.get_state(run_id)
                self._append_log_locked(run_id, line)
                if state.log_port is None:
                    found = extract_port_from_log(line)
                    if found is not None:
                        state.log_port = found
            if self._on_output is not None:
                self._on_output(run_id, line)
        return new_offset

    def _tail_and_wait(
        self, run_id: str, proc: subprocess.Popen, log_path: Path
    ) -> None:
        offset = 0
        while proc.poll() is None:
            offset = self._read_new_lines(run_id, log_path, offset)
            time.sleep(0.15)

        exit_code = proc.wait()
        self._read_new_lines(run_id, log_path, offset)

        with self._lock:
            if self._processes.get(run_id) is proc:
                del self._processes[run_id]
                self._active_records.pop(run_id, None)
                self._save_active_records_locked()
                was_stopping = self._stopping.pop(run_id, False)
                state = self.get_state(run_id)
                state.pid = None
                state.ports = []
                state.log_port = None
                state.exit_code = exit_code
                if was_stopping or exit_code == 0:
                    state.status = "stopped"
                    state.error_message = None
                else:
                    state.status = "error"
                    state.error_message = f"Exited with code {exit_code}"
                self._append_log_locked(
                    run_id, f"[exited] Process exited with code {exit_code}\n"
                )
        self._notify_state(run_id)

    def _monitor_reattached(
        self, run_id: str, rec: ActiveRunRecord, offset: int
    ) -> None:
        log_path = Path(rec.log_file)
        while is_pid_alive(rec.pid, rec.start_time):
            offset = self._read_new_lines(run_id, log_path, offset)
            time.sleep(0.4)

        self._read_new_lines(run_id, log_path, offset)
        with self._lock:
            if self._active_records.get(run_id) is rec:
                del self._active_records[run_id]
                self._save_active_records_locked()
                self._stopping.pop(run_id, None)
                state = self.get_state(run_id)
                state.pid = None
                state.ports = []
                state.log_port = None
                state.status = "stopped"
                state.error_message = None
                self._append_log_locked(run_id, "[exited] Process terminated\n")
        self._notify_state(run_id)

    def _build_command_env(self, port: Optional[int]) -> Dict[str, str]:
        """Build child env with user toolchains (nvm, pyenv, cargo, etc.) on PATH."""
        env = os.environ.copy()
        if port is not None:
            env["PORT"] = str(port)

        home = Path.home()
        extra_paths: List[str] = []
        candidates = [
            home / ".local" / "bin",
            home / ".cargo" / "bin",
            home / ".bun" / "bin",
            home / ".volta" / "bin",
            home / ".pyenv" / "shims",
            home / ".fnm" / "current" / "bin",
        ]

        nvm_versions = home / ".nvm" / "versions" / "node"
        if nvm_versions.is_dir():
            # Pick the highest semver-sorted node version if nvm isn't already on PATH
            node_dirs = sorted(
                (p / "bin" for p in nvm_versions.iterdir() if (p / "bin").is_dir()),
                key=lambda p: p.parent.name,
                reverse=True,
            )
            candidates.extend(node_dirs[:1])

        current_parts = env.get("PATH", "").split(os.pathsep)
        for path in candidates:
            s_path = str(path)
            if path.is_dir() and s_path not in current_parts:
                extra_paths.append(s_path)

        if extra_paths:
            env["PATH"] = os.pathsep.join(extra_paths + current_parts)
        return env

    def _save_active_records_locked(self) -> None:
        self._active_store.save(dict(self._active_records))

    def _append_log_locked(self, run_id: str, line: str) -> None:
        state = self.get_state(run_id)
        state.logs.append(line)

    def _notify_state(self, run_id: str) -> None:
        if self._on_state_change is not None:
            self._on_state_change(run_id)
