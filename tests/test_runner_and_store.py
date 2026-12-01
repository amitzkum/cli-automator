from __future__ import annotations

import os
import socket
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from cli_automator.models import (
    ActiveRunStore,
    RunConfig,
    RunStore,
    ScriptConfig,
    ScriptStore,
    check_script_executable,
    cleanup_inline_script,
    resolve_script_execution,
)
from cli_automator.port_detector import extract_port_from_log, is_port_in_use
from cli_automator.runner import ProcessManager


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_until_stopped(mgr: ProcessManager, run_id: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = mgr.get_state(run_id)
        if not mgr.is_running(run_id) and st.status in ("stopped", "error"):
            return
        time.sleep(0.05)


class TestRunStore(unittest.TestCase):
    def test_save_and_load_roundtrip_with_port(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "runs.json"
            store = RunStore(store_path)
            self.assertEqual(store.load(), [])

            runs = [
                RunConfig(name="Web", directory=tmp, command="npm start", port=3000),
                RunConfig(name="API", directory=tmp, command="python3 app.py"),
            ]
            store.save(runs)
            loaded = store.load()
            self.assertEqual(len(loaded), 2)
            self.assertEqual(loaded[0].name, "Web")
            self.assertEqual(loaded[0].port, 3000)
            self.assertIsNone(loaded[1].port)

    def test_corrupt_json_returns_empty_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "runs.json"
            store_path.write_text("{not valid json", encoding="utf-8")
            self.assertEqual(RunStore(store_path).load(), [])


class TestScriptStoreAndResolver(unittest.TestCase):
    def test_script_store_roundtrip_and_invalid_type_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ScriptStore(Path(tmp) / "scripts.json")
            self.assertEqual(store.load(), [])

            scripts = [
                ScriptConfig(
                    name="Backup",
                    script_path="/tmp/backup.sh",
                    script_type="bash",
                    directory=tmp,
                    args="--dry-run",
                ),
                ScriptConfig(
                    name="Analyze",
                    script_path="/tmp/analyze.py",
                    script_type="python",
                ),
                ScriptConfig(
                    name="Lua Task",
                    script_path="/tmp/task.lua",
                    script_type="lua",
                ),
            ]
            store.save(scripts)
            loaded = store.load()
            self.assertEqual(len(loaded), 3)
            self.assertEqual(loaded[0].script_type, "bash")
            self.assertEqual(loaded[0].args, "--dry-run")
            self.assertEqual(loaded[1].script_type, "python")
            self.assertEqual(loaded[2].script_type, "lua")

            bad = ScriptConfig.from_dict(
                {"name": "X", "script_path": "/tmp/x.sh", "script_type": "unknown"}
            )
            self.assertEqual(bad.script_type, "auto")

    def test_resolve_script_execution_by_extension_and_shebang(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            sh_file = base / "my script.sh"
            py_file = base / "worker.py"
            lua_file = base / "job.lua"
            exe_file = base / "custom_tool"
            for f in (sh_file, py_file, lua_file):
                f.write_text("echo ok\n", encoding="utf-8")
            exe_file.write_text("#!/usr/bin/env bash\necho hi\n", encoding="utf-8")
            exe_file.chmod(exe_file.stat().st_mode | stat.S_IXUSR)

            cwd, cmd = resolve_script_execution(
                ScriptConfig(name="SH", script_path=str(sh_file), args="--flag 1")
            )
            self.assertEqual(cwd, str(base))
            self.assertTrue(cmd.startswith("bash "))
            self.assertIn(f"'{sh_file}'", cmd)
            self.assertTrue(cmd.endswith("--flag 1"))

            _, py_cmd = resolve_script_execution(
                ScriptConfig(name="PY", script_path=str(py_file))
            )
            self.assertIn("python", py_cmd)
            self.assertIn("worker.py", py_cmd)

            _, lua_cmd = resolve_script_execution(
                ScriptConfig(name="LUA", script_path=str(lua_file))
            )
            self.assertIn("lua", lua_cmd)
            self.assertIn("job.lua", lua_cmd)

            _, exe_cmd = resolve_script_execution(
                ScriptConfig(name="EXE", script_path=str(exe_file))
            )
            self.assertNotIn("bash ", exe_cmd)
            self.assertIn("custom_tool", exe_cmd)


class TestPortDetector(unittest.TestCase):
    def test_extract_port_from_log(self) -> None:
        self.assertEqual(
            extract_port_from_log("Local:   http://localhost:5173/"), 5173
        )
        self.assertEqual(
            extract_port_from_log("Listening on 127.0.0.1:8080"), 8080
        )
        self.assertEqual(
            extract_port_from_log("Server ready at http://[::]:3000"), 3000
        )
        self.assertIsNone(extract_port_from_log("Starting build..."))

    def test_is_port_in_use(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            port = int(s.getsockname()[1])
            self.assertTrue(is_port_in_use(port))
        self.assertFalse(is_port_in_use(port))


class TestProcessManager(unittest.TestCase):
    def test_invalid_directory_sets_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = ProcessManager(
                active_store=ActiveRunStore(Path(tmp) / "active.json"),
                logs_dir=Path(tmp) / "logs",
            )
            run = RunConfig(
                name="Bad Dir",
                directory="/nonexistent/path/for/cli_automator_test",
                command="echo hello",
            )
            mgr.start(run)
            state = mgr.get_state(run.id)
            self.assertEqual(state.status, "error")
            self.assertIsNotNone(state.error_message)

    def test_start_detect_port_and_stop_http_server(self) -> None:
        port = _get_free_port()
        with tempfile.TemporaryDirectory() as tmp:
            mgr = ProcessManager(
                active_store=ActiveRunStore(Path(tmp) / "active.json"),
                logs_dir=Path(tmp) / "logs",
            )
            run = RunConfig(
                name="Test HTTP",
                directory=tmp,
                command="python3 -m http.server $PORT --bind 127.0.0.1",
                port=port,
            )
            mgr.start(run)
            try:
                self.assertTrue(mgr.is_running(run.id))
                detected = []
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    mgr.refresh_ports()
                    detected = mgr.get_state(run.id).ports
                    if port in detected:
                        break
                    time.sleep(0.1)
                self.assertIn(port, detected)
            finally:
                mgr.stop(run.id, wait=True)

            state = mgr.get_state(run.id)
            self.assertFalse(mgr.is_running(run.id))
            self.assertEqual(state.status, "stopped")
            self.assertEqual(state.ports, [])

    def test_reattach_across_manager_restart(self) -> None:
        port = _get_free_port()
        with tempfile.TemporaryDirectory() as tmp:
            active_path = Path(tmp) / "active.json"
            logs_dir = Path(tmp) / "logs"
            run = RunConfig(
                name="Persistent HTTP",
                directory=tmp,
                command=f"python3 -m http.server {port} --bind 127.0.0.1",
                port=port,
            )

            mgr1 = ProcessManager(
                active_store=ActiveRunStore(active_path),
                logs_dir=logs_dir,
            )
            mgr1.start(run)

            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if is_port_in_use(port):
                    break
                time.sleep(0.1)
            self.assertTrue(is_port_in_use(port))

            mgr2 = ProcessManager(
                active_store=ActiveRunStore(active_path),
                logs_dir=logs_dir,
            )
            try:
                reattached = mgr2.reattach([run])
                self.assertEqual(reattached, [run.id])
                self.assertTrue(mgr2.is_running(run.id))
                mgr2.refresh_ports()
                self.assertIn(port, mgr2.get_state(run.id).ports)
            finally:
                mgr2.stop(run.id, wait=True)

            self.assertFalse(mgr2.is_running(run.id))

    def test_run_bash_and_python_scripts_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            workdir = base / "work"
            workdir.mkdir()

            bash_script = base / "hello.sh"
            bash_script.write_text(
                "#!/usr/bin/env bash\necho \"bash_arg=$1\"\necho \"cwd=$(pwd)\"\n",
                encoding="utf-8",
            )

            py_script = base / "calc.py"
            py_script.write_text(
                "import os, sys\nprint(f'py_args={sys.argv[1:]}')\nprint(f'cwd={os.getcwd()}')\n",
                encoding="utf-8",
            )

            fail_script = base / "fail.sh"
            fail_script.write_text("echo failing >&2\nexit 7\n", encoding="utf-8")

            mgr = ProcessManager(
                active_store=ActiveRunStore(base / "active.json"),
                logs_dir=base / "logs",
            )

            s_bash = ScriptConfig(
                name="Bash Test",
                script_path=str(bash_script),
                script_type="bash",
                directory=str(workdir),
                args="alpha",
            )
            mgr.start(s_bash.to_run_config())
            _wait_until_stopped(mgr, s_bash.id)
            st_bash = mgr.get_state(s_bash.id)
            self.assertEqual(st_bash.status, "stopped")
            self.assertEqual(st_bash.exit_code, 0)
            bash_logs = "".join(st_bash.logs)
            self.assertIn("bash_arg=alpha", bash_logs)
            self.assertIn(f"cwd={workdir}", bash_logs)

            s_py = ScriptConfig(
                name="Python Test",
                script_path=str(py_script),
                script_type="python",
                directory=str(workdir),
                args="one two",
            )
            mgr.start(s_py.to_run_config())
            _wait_until_stopped(mgr, s_py.id)
            st_py = mgr.get_state(s_py.id)
            self.assertEqual(st_py.status, "stopped")
            self.assertEqual(st_py.exit_code, 0)
            py_logs = "".join(st_py.logs)
            self.assertIn("py_args=['one', 'two']", py_logs)
            self.assertIn(f"cwd={workdir}", py_logs)

            s_fail = ScriptConfig(
                name="Fail Test",
                script_path=str(fail_script),
                script_type="bash",
            )
            mgr.start(s_fail.to_run_config())
            _wait_until_stopped(mgr, s_fail.id)
            st_fail = mgr.get_state(s_fail.id)
            self.assertEqual(st_fail.status, "error")
            self.assertEqual(st_fail.exit_code, 7)
            self.assertIn("failing", "".join(st_fail.logs))

    def test_stop_long_running_script(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            sleep_script = base / "sleeper.sh"
            sleep_script.write_text("echo started\nsleep 30\n", encoding="utf-8")

            mgr = ProcessManager(
                active_store=ActiveRunStore(base / "active.json"),
                logs_dir=base / "logs",
            )
            s_sleep = ScriptConfig(
                name="Sleeper",
                script_path=str(sleep_script),
                script_type="bash",
            )
            mgr.start(s_sleep.to_run_config())
            time.sleep(0.3)
            self.assertTrue(mgr.is_running(s_sleep.id))
            mgr.stop(s_sleep.id, wait=True)
            self.assertFalse(mgr.is_running(s_sleep.id))
            self.assertEqual(mgr.get_state(s_sleep.id).status, "stopped")

    def test_inline_script_store_roundtrip_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            store = ScriptStore(base / "scripts.json")
            inline_dir = base / "inline"

            inline_py = ScriptConfig(
                name="Inline Py",
                source_type="inline",
                script_type="python",
                script_content="print('hello from inline')\n",
                args="--flag",
            )
            empty_inline = ScriptConfig(
                name="Empty Inline",
                source_type="inline",
                script_type="bash",
                script_content="   \n",
            )
            store.save([inline_py, empty_inline])
            loaded = store.load()
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].name, "Inline Py")
            self.assertEqual(loaded[0].source_type, "inline")
            self.assertEqual(loaded[0].script_content, "print('hello from inline')\n")

            work_dir, cmd = resolve_script_execution(
                loaded[0], inline_scripts_dir=inline_dir
            )
            self.assertEqual(work_dir, str(Path.home()))
            self.assertIn(".py", cmd)
            self.assertIn("--flag", cmd)
            self.assertTrue((inline_dir / f"{loaded[0].id}.py").exists())

            # Changing script type replaces stale materialized file extension
            loaded[0].script_type = "bash"
            resolve_script_execution(loaded[0], inline_scripts_dir=inline_dir)
            self.assertFalse((inline_dir / f"{loaded[0].id}.py").exists())
            self.assertTrue((inline_dir / f"{loaded[0].id}.sh").exists())

            cleanup_inline_script(loaded[0].id, inline_scripts_dir=inline_dir)
            self.assertFalse((inline_dir / f"{loaded[0].id}.sh").exists())

    def test_run_inline_pasted_scripts_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            workdir = base / "work"
            workdir.mkdir()
            inline_dir = base / "inline"

            mgr = ProcessManager(
                active_store=ActiveRunStore(base / "active.json"),
                logs_dir=base / "logs",
            )

            pasted_bash = ScriptConfig(
                name="Pasted Bash",
                source_type="inline",
                script_type="bash",
                directory=str(workdir),
                args="world",
                script_content="msg='hello'\necho \"$msg $1\"\necho \"cwd=$(pwd)\"\n",
            )
            mgr.start(pasted_bash.to_run_config(inline_scripts_dir=inline_dir))
            _wait_until_stopped(mgr, pasted_bash.id)
            st_bash = mgr.get_state(pasted_bash.id)
            self.assertEqual(st_bash.status, "stopped")
            self.assertEqual(st_bash.exit_code, 0)
            bash_logs = "".join(st_bash.logs)
            self.assertIn("hello world", bash_logs)
            self.assertIn(f"cwd={workdir}", bash_logs)

            pasted_shebang_py = ScriptConfig(
                name="Pasted Shebang Py",
                source_type="inline",
                script_type="auto",
                directory=str(workdir),
                args="x y",
                script_content="#!/usr/bin/env python3\nimport sys\nprint('inline_py=' + ','.join(sys.argv[1:]))\n",
            )
            mgr.start(pasted_shebang_py.to_run_config(inline_scripts_dir=inline_dir))
            _wait_until_stopped(mgr, pasted_shebang_py.id)
            st_py = mgr.get_state(pasted_shebang_py.id)
            self.assertEqual(st_py.status, "stopped")
            self.assertEqual(st_py.exit_code, 0)
            self.assertIn("inline_py=x,y", "".join(st_py.logs))

    def test_check_script_executable_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            non_exec = base / "plain.txt"
            non_exec.write_text("echo hi\n", encoding="utf-8")

            # Available built-in interpreters
            self.assertIsNone(
                check_script_executable(
                    ScriptConfig(name="Bash", source_type="inline", script_type="bash", script_content="echo hi")
                )
            )
            self.assertIsNone(
                check_script_executable(
                    ScriptConfig(name="Py", source_type="inline", script_type="python", script_content="print(1)")
                )
            )

            # Missing lua interpreter
            lua_script = ScriptConfig(
                name="Lua", source_type="inline", script_type="lua", script_content="print(1)"
            )
            with mock.patch("cli_automator.models.shutil.which", return_value=None):
                err = check_script_executable(lua_script)
                self.assertIsNotNone(err)
                self.assertIn("Lua interpreter", err)
                self.assertIn("custom executable", err.lower())

            # Auto-detected .lua file when lua is missing
            lua_file = base / "test.lua"
            lua_file.write_text("print(1)\n", encoding="utf-8")
            with mock.patch("cli_automator.models.shutil.which", return_value=None):
                err = check_script_executable(
                    ScriptConfig(name="Auto Lua", script_path=str(lua_file), script_type="auto")
                )
                self.assertIsNotNone(err)
                self.assertIn("Lua interpreter", err)

            # Missing shebang interpreter in inline script
            bad_shebang = ScriptConfig(
                name="Bad Shebang",
                source_type="inline",
                script_type="auto",
                script_content="#!/usr/bin/env nonexistent_interp_xyz_123\nprint(1)\n",
            )
            err = check_script_executable(bad_shebang)
            self.assertIsNotNone(err)
            self.assertIn("nonexistent_interp_xyz_123", err)

            # Executable mode on non-executable file
            err = check_script_executable(
                ScriptConfig(name="NonExec", script_path=str(non_exec), script_type="executable")
            )
            self.assertIsNotNone(err)
            self.assertIn("not executable", err.lower())

            # Executable mode on inline script without shebang
            err = check_script_executable(
                ScriptConfig(name="NoShebang", source_type="inline", script_type="executable", script_content="echo hi")
            )
            self.assertIsNotNone(err)
            self.assertIn("shebang", err.lower())

            # Custom executable validation: nonexistent path, non-executable file, missing PATH cmd, valid path
            err = check_script_executable(
                ScriptConfig(name="Bad Custom Path", source_type="inline", script_content="x", custom_executable="/nonexistent/bin/lua")
            )
            self.assertIsNotNone(err)
            self.assertIn("not found", err.lower())

            err = check_script_executable(
                ScriptConfig(name="NonExec Custom", source_type="inline", script_content="x", custom_executable=str(non_exec))
            )
            self.assertIsNotNone(err)
            self.assertIn("not executable", err.lower())

            err = check_script_executable(
                ScriptConfig(name="Missing Cmd", source_type="inline", script_content="x", custom_executable="nonexistent_cmd_xyz_123")
            )
            self.assertIsNotNone(err)
            self.assertIn("not found in PATH", err)

            self.assertIsNone(
                check_script_executable(
                    ScriptConfig(
                        name="Valid Custom",
                        source_type="inline",
                        script_type="lua",
                        script_content="print(1)",
                        custom_executable=sys.executable,
                    )
                )
            )

    def test_custom_executable_persistence_and_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            store = ScriptStore(base / "scripts.json")
            inline_dir = base / "inline"

            cfg = ScriptConfig(
                name="Custom Python",
                source_type="inline",
                script_type="auto",
                custom_executable=sys.executable,
                directory=str(base),
                args="arg1 arg2",
                script_content="import sys\nprint('custom_ok=' + ','.join(sys.argv[1:]))\n",
            )
            store.save([cfg])
            loaded = store.load()
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].custom_executable, sys.executable)

            _, cmd = resolve_script_execution(loaded[0], inline_scripts_dir=inline_dir)
            self.assertIn(sys.executable, cmd)

            mgr = ProcessManager(
                active_store=ActiveRunStore(base / "active.json"),
                logs_dir=base / "logs",
            )
            mgr.start(loaded[0].to_run_config(inline_scripts_dir=inline_dir))
            _wait_until_stopped(mgr, loaded[0].id)
            st = mgr.get_state(loaded[0].id)
            self.assertEqual(st.status, "stopped")
            self.assertEqual(st.exit_code, 0)
            self.assertIn("custom_ok=arg1,arg2", "".join(st.logs))


if __name__ == "__main__":
    unittest.main()
