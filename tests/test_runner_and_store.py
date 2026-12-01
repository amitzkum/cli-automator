from __future__ import annotations

import socket
import tempfile
import time
import unittest
from pathlib import Path

from cli_automator.models import ActiveRunStore, RunConfig, RunStore
from cli_automator.port_detector import extract_port_from_log, is_port_in_use
from cli_automator.runner import ProcessManager


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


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

            deadline = time.monotonic() + 2.0
            while mgr.is_running(run.id) and time.monotonic() < deadline:
                time.sleep(0.05)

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

            # Wait until server is listening
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if is_port_in_use(port):
                    break
                time.sleep(0.1)
            self.assertTrue(is_port_in_use(port))

            # Simulate app restart: new ProcessManager reattaches to running PID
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

            deadline = time.monotonic() + 2.0
            while mgr2.is_running(run.id) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertFalse(mgr2.is_running(run.id))


if __name__ == "__main__":
    unittest.main()
