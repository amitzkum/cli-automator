from __future__ import annotations

import os
import re
import socket
from collections import defaultdict, deque
from pathlib import Path
from typing import Dict, List, Optional, Set


_LOG_PORT_RE = re.compile(
    r"(?:https?://)?(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]):(\d{2,5})\b"
)
_SOCKET_LINK_RE = re.compile(r"^socket:\[(\d+)\]$")


def get_descendant_pids(root_pid: int) -> Set[int]:
    """Return root_pid and all its descendant PIDs by inspecting /proc."""
    children_map: Dict[int, List[int]] = defaultdict(list)
    proc_path = Path("/proc")
    try:
        entries = list(proc_path.iterdir())
    except OSError:
        return {root_pid}

    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        stat_file = entry / "stat"
        try:
            data = stat_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rparen = data.rfind(")")
        if rparen == -1:
            continue
        rest = data[rparen + 1 :].split()
        if len(rest) < 2:
            continue
        try:
            ppid = int(rest[1])
        except ValueError:
            continue
        children_map[ppid].append(pid)

    result: Set[int] = set()
    queue = deque([root_pid])
    while queue:
        current = queue.popleft()
        if current in result:
            continue
        result.add(current)
        for child in children_map.get(current, ()):
            if child not in result:
                queue.append(child)
    return result


def get_listening_socket_inodes() -> Dict[str, int]:
    """Map listening TCP socket inodes to port numbers from /proc/net/tcp{,6}."""
    inode_to_port: Dict[str, int] = {}
    for net_file in (Path("/proc/net/tcp"), Path("/proc/net/tcp6")):
        try:
            lines = net_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines[1:]:
            parts = line.split()
            if len(parts) < 10:
                continue
            local_addr = parts[1]
            state = parts[3]
            inode = parts[9]
            if state != "0A":  # 0A == TCP_LISTEN
                continue
            if ":" not in local_addr:
                continue
            _, hex_port = local_addr.rsplit(":", 1)
            try:
                port = int(hex_port, 16)
            except ValueError:
                continue
            if port > 0 and inode != "0":
                inode_to_port[inode] = port
    return inode_to_port


def get_listening_ports_for_pid(root_pid: int) -> List[int]:
    """Return sorted TCP listening ports owned by root_pid or any descendant."""
    if root_pid <= 0:
        return []
    inode_to_port = get_listening_socket_inodes()
    if not inode_to_port:
        return []

    pids = get_descendant_pids(root_pid)
    ports: Set[int] = set()
    for pid in pids:
        fd_dir = Path(f"/proc/{pid}/fd")
        try:
            fds = list(fd_dir.iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            match = _SOCKET_LINK_RE.match(target)
            if not match:
                continue
            inode = match.group(1)
            port = inode_to_port.get(inode)
            if port is not None:
                ports.add(port)
    return sorted(ports)


def extract_port_from_log(line: str) -> Optional[int]:
    """Fallback: extract a localhost port mentioned in a log line."""
    match = _LOG_PORT_RE.search(line)
    if not match:
        return None
    port = int(match.group(1))
    if 1 <= port <= 65535:
        return port
    return None


def is_port_in_use(port: int) -> bool:
    """Return True if a TCP port is currently bound/listening on this machine."""
    if port < 1 or port > 65535:
        return False
    if port in get_listening_socket_inodes().values():
        return True
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        if sock.connect_ex(("127.0.0.1", port)) == 0:
            return True
    return False


def get_process_start_time(pid: int) -> Optional[int]:
    """Return the kernel starttime (field 22 in /proc/<pid>/stat) to guard against PID reuse."""
    try:
        data = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    rparen = data.rfind(")")
    if rparen == -1:
        return None
    rest = data[rparen + 1 :].split()
    if len(rest) <= 19:
        return None
    try:
        return int(rest[19])
    except ValueError:
        return None


def is_pid_alive(pid: int, expected_start_time: Optional[int] = None) -> bool:
    """Return True if pid exists and matches expected_start_time (if provided)."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except OSError:
        return False

    if expected_start_time is not None:
        actual = get_process_start_time(pid)
        if actual is None or actual != expected_start_time:
            return False
    return True
