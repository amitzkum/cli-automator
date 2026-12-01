from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import __author__, __build_date__, __version__  # noqa: E402
from .models import (  # noqa: E402
    SCRIPT_TYPES,
    RunConfig,
    RunStore,
    ScriptConfig,
    ScriptStore,
    check_script_executable,
    cleanup_inline_script,
)
from .port_detector import is_port_in_use  # noqa: E402
from .runner import ProcessManager  # noqa: E402


APP_CSS = """
.status-dot {
    font-size: 14px;
    margin-right: 4px;
}
.status-running {
    color: #2ec27e;
}
.status-stopped {
    color: #9a9996;
}
.status-error {
    color: #e01b24;
}
.port-pill {
    background-color: alpha(#3584e4, 0.14);
    border-radius: 999px;
    padding: 2px 10px;
    font-family: monospace;
    font-size: 12px;
}
.mono-subtitle {
    font-family: monospace;
    font-size: 12px;
}
.log-view {
    font-family: monospace;
    font-size: 12px;
    padding: 8px;
}
.error-text {
    color: #e01b24;
    font-size: 12px;
}
"""


class RunDialog(Adw.Window):
    """Modal dialog for adding or editing a RunConfig."""

    def __init__(
        self,
        parent: Gtk.Window,
        on_save,
        existing: Optional[RunConfig] = None,
        existing_runs: Optional[List[RunConfig]] = None,
    ) -> None:
        super().__init__(
            transient_for=parent,
            modal=True,
            default_width=520,
            resizable=False,
        )
        self._on_save = on_save
        self._existing = existing
        self._existing_runs = existing_runs or []
        self.set_title("Edit Run" if existing else "Add New Run")

        toolbar_view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        header.set_show_start_title_buttons(False)

        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda *_: self.close())
        header.pack_start(cancel_btn)

        save_btn = Gtk.Button(label="Save")
        save_btn.add_css_class("suggested-action")
        save_btn.connect("clicked", self._handle_save)
        header.pack_end(save_btn)

        toolbar_view.add_top_bar(header)

        content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=16,
            margin_bottom=16,
            margin_start=16,
            margin_end=16,
        )

        group = Adw.PreferencesGroup()

        self.name_row = Adw.EntryRow(title="Name (e.g. Frontend Dev)")
        if existing:
            self.name_row.set_text(existing.name)
        group.add(self.name_row)

        self.dir_row = Adw.EntryRow(title="Directory (cd target)")
        if existing:
            self.dir_row.set_text(existing.directory)
        browse_btn = Gtk.Button(
            icon_name="folder-open-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text="Choose directory",
        )
        browse_btn.add_css_class("flat")
        browse_btn.connect("clicked", self._handle_browse)
        self.dir_row.add_suffix(browse_btn)
        group.add(self.dir_row)

        self.cmd_row = Adw.EntryRow(title="Command (e.g. npm start)")
        if existing:
            self.cmd_row.set_text(existing.command)
        self.cmd_row.connect("entry-activated", self._handle_save)
        group.add(self.cmd_row)

        self.port_row = Adw.EntryRow(
            title="Port (optional, e.g. 3000 — sets PORT env)"
        )
        if existing and existing.port is not None:
            self.port_row.set_text(str(existing.port))
        self.port_row.connect("entry-activated", self._handle_save)
        group.add(self.port_row)

        content.append(group)

        self.error_label = Gtk.Label(xalign=0, wrap=True)
        self.error_label.add_css_class("error-text")
        self.error_label.set_visible(False)
        content.append(self.error_label)

        toolbar_view.set_content(content)
        self.set_content(toolbar_view)

    def _handle_browse(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(title="Select Working Directory")
        current_dir = Path(self.dir_row.get_text().strip()).expanduser()
        if current_dir.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(current_dir)))

        def _on_selected(dlg: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
            try:
                folder = dlg.select_folder_finish(result)
            except GLib.Error:
                return
            if folder is not None and folder.get_path():
                self.dir_row.set_text(folder.get_path())

        dialog.select_folder(self, None, _on_selected)

    def _handle_save(self, *_args) -> None:
        name = self.name_row.get_text().strip()
        directory = self.dir_row.get_text().strip()
        command = self.cmd_row.get_text().strip()

        if not name:
            self._show_error("Please enter a name for this run.")
            return
        if not directory:
            self._show_error("Please enter a working directory.")
            return
        expanded_dir = Path(directory).expanduser()
        if not expanded_dir.exists() or not expanded_dir.is_dir():
            self._show_error(f"Directory does not exist: {expanded_dir}")
            return
        if not command:
            self._show_error("Please enter a command to execute.")
            return

        port_text = self.port_row.get_text().strip()
        port: Optional[int] = None
        if port_text:
            try:
                port = int(port_text)
            except ValueError:
                self._show_error("Port must be a number between 1 and 65535.")
                return
            if port < 1 or port > 65535:
                self._show_error("Port must be between 1 and 65535.")
                return
            existing_id = self._existing.id if self._existing is not None else None
            for other in self._existing_runs:
                if other.id != existing_id and other.port == port:
                    self._show_error(
                        f"Port {port} is already assigned to '{other.name}'."
                    )
                    return
            if is_port_in_use(port):
                self._show_error(
                    f"Port {port} is already in use. Please choose another port."
                )
                return

        if self._existing is not None:
            updated = RunConfig(
                id=self._existing.id,
                name=name,
                directory=str(expanded_dir),
                command=command,
                port=port,
            )
        else:
            updated = RunConfig(
                name=name,
                directory=str(expanded_dir),
                command=command,
                port=port,
            )
        self._on_save(updated)
        self.close()

    def _show_error(self, message: str) -> None:
        self.error_label.set_text(message)
        self.error_label.set_visible(True)


_SCRIPT_TYPE_LABELS = [
    ("auto", "Auto (shebang / extension)"),
    ("bash", "Bash"),
    ("python", "Python"),
    ("lua", "Lua"),
    ("sh", "Shell (sh)"),
    ("executable", "Executable (direct)"),
]


class ScriptDialog(Adw.Window):
    """Modal dialog for registering or editing an independent ScriptConfig."""

    def __init__(
        self,
        parent: Gtk.Window,
        on_save,
        existing: Optional[ScriptConfig] = None,
    ) -> None:
        super().__init__(
            transient_for=parent,
            modal=True,
            default_width=580,
            resizable=True,
        )
        self._on_save = on_save
        self._existing = existing
        self.set_title("Edit Script" if existing else "Add New Script")

        toolbar_view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        header.set_show_start_title_buttons(False)

        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda *_: self.close())
        header.pack_start(cancel_btn)

        save_btn = Gtk.Button(label="Save")
        save_btn.add_css_class("suggested-action")
        save_btn.connect("clicked", self._handle_save)
        header.pack_end(save_btn)

        toolbar_view.add_top_bar(header)

        content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=16,
            margin_bottom=16,
            margin_start=16,
            margin_end=16,
        )

        group = Adw.PreferencesGroup()

        self.name_row = Adw.EntryRow(title="Name (e.g. Backup DB)")
        if existing:
            self.name_row.set_text(existing.name)
        group.add(self.name_row)

        source_model = Gtk.StringList.new(["Script File", "Paste Script"])
        self.source_row = Adw.ComboRow(title="Source", model=source_model)
        if existing and existing.source_type == "inline":
            self.source_row.set_selected(1)
        group.add(self.source_row)

        self.path_row = Adw.EntryRow(title="Script File (.sh, .py, .lua, etc.)")
        if existing:
            self.path_row.set_text(existing.script_path)
        file_btn = Gtk.Button(
            icon_name="document-open-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text="Choose script file",
        )
        file_btn.add_css_class("flat")
        file_btn.connect("clicked", self._handle_browse_file)
        self.path_row.add_suffix(file_btn)
        group.add(self.path_row)

        type_model = Gtk.StringList.new([label for _, label in _SCRIPT_TYPE_LABELS])
        self.type_row = Adw.ComboRow(title="Interpreter", model=type_model)
        if existing:
            for idx, (key, _) in enumerate(_SCRIPT_TYPE_LABELS):
                if key == existing.script_type:
                    self.type_row.set_selected(idx)
                    break
        group.add(self.type_row)

        self.exec_row = Adw.EntryRow(
            title="Custom Executable Path (optional, e.g. /usr/bin/lua5.4)"
        )
        if existing and existing.custom_executable:
            self.exec_row.set_text(existing.custom_executable)
        exec_btn = Gtk.Button(
            icon_name="document-open-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text="Choose custom executable",
        )
        exec_btn.add_css_class("flat")
        exec_btn.connect("clicked", self._handle_browse_exec)
        self.exec_row.add_suffix(exec_btn)
        group.add(self.exec_row)

        self.args_row = Adw.EntryRow(title="Arguments (optional)")
        if existing and existing.args:
            self.args_row.set_text(existing.args)
        group.add(self.args_row)

        self.dir_row = Adw.EntryRow(
            title="Working Directory (optional, defaults to script folder)"
        )
        if existing and existing.directory:
            self.dir_row.set_text(existing.directory)
        dir_btn = Gtk.Button(
            icon_name="folder-open-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text="Choose working directory",
        )
        dir_btn.add_css_class("flat")
        dir_btn.connect("clicked", self._handle_browse_dir)
        self.dir_row.add_suffix(dir_btn)
        group.add(self.dir_row)

        content.append(group)

        self.code_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            vexpand=True,
        )
        code_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        code_label = Gtk.Label(label="Script Content", xalign=0, hexpand=True)
        code_label.add_css_class("heading")
        code_header.append(code_label)

        paste_btn = Gtk.Button(
            label="Paste from Clipboard",
            icon_name="edit-paste-symbolic",
        )
        paste_btn.add_css_class("flat")
        paste_btn.connect("clicked", self._handle_paste_clipboard)
        code_header.append(paste_btn)
        self.code_box.append(code_header)

        code_scroll = Gtk.ScrolledWindow(vexpand=True)
        code_scroll.set_has_frame(True)
        code_scroll.set_min_content_height(180)
        self.code_view = Gtk.TextView(accepts_tab=True)
        self.code_view.set_wrap_mode(Gtk.WrapMode.NONE)
        self.code_view.add_css_class("log-view")
        self.code_buffer = self.code_view.get_buffer()
        if existing and existing.script_content:
            self.code_buffer.set_text(existing.script_content)
        code_scroll.set_child(self.code_view)
        self.code_box.append(code_scroll)
        content.append(self.code_box)

        self.source_row.connect("notify::selected", self._on_source_changed)
        self._sync_source_mode()

        self.error_label = Gtk.Label(xalign=0, wrap=True)
        self.error_label.add_css_class("error-text")
        self.error_label.set_visible(False)
        content.append(self.error_label)

        toolbar_view.set_content(content)
        self.set_content(toolbar_view)

    def _is_inline_mode(self) -> bool:
        return self.source_row.get_selected() == 1

    def _on_source_changed(self, *_args) -> None:
        self._sync_source_mode()

    def _sync_source_mode(self) -> None:
        is_inline = self._is_inline_mode()
        self.path_row.set_visible(not is_inline)
        self.code_box.set_visible(is_inline)
        self.dir_row.set_title(
            "Working Directory (optional, defaults to home folder)"
            if is_inline
            else "Working Directory (optional, defaults to script folder)"
        )

    def _handle_paste_clipboard(self, _btn: Gtk.Button) -> None:
        clipboard = self.get_clipboard()

        def _on_text(cb: Gdk.Clipboard, result: Gio.AsyncResult) -> None:
            try:
                text = cb.read_text_finish(result)
            except GLib.Error:
                return
            if text:
                self.code_buffer.set_text(text)

        clipboard.read_text_async(None, _on_text)

    def _handle_browse_file(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(title="Select Script File")
        current = Path(self.path_row.get_text().strip()).expanduser()
        if current.parent.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(current.parent)))

        def _on_selected(dlg: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
            try:
                selected = dlg.open_finish(result)
            except GLib.Error:
                return
            if selected is not None and selected.get_path():
                self.path_row.set_text(selected.get_path())

        dialog.open(self, None, _on_selected)

    def _handle_browse_exec(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(title="Select Custom Executable")
        current = Path(self.exec_row.get_text().strip()).expanduser()
        if current.parent.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(current.parent)))

        def _on_selected(dlg: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
            try:
                selected = dlg.open_finish(result)
            except GLib.Error:
                return
            if selected is not None and selected.get_path():
                self.exec_row.set_text(selected.get_path())

        dialog.open(self, None, _on_selected)

    def _handle_browse_dir(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(title="Select Working Directory")
        current_dir = Path(self.dir_row.get_text().strip()).expanduser()
        if current_dir.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(current_dir)))

        def _on_selected(dlg: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
            try:
                folder = dlg.select_folder_finish(result)
            except GLib.Error:
                return
            if folder is not None and folder.get_path():
                self.dir_row.set_text(folder.get_path())

        dialog.select_folder(self, None, _on_selected)

    def _handle_save(self, *_args) -> None:
        name = self.name_row.get_text().strip()
        is_inline = self._is_inline_mode()
        script_path_raw = self.path_row.get_text().strip()
        start_iter, end_iter = self.code_buffer.get_bounds()
        script_content = self.code_buffer.get_text(start_iter, end_iter, True)
        args = self.args_row.get_text().strip()
        dir_raw = self.dir_row.get_text().strip()
        custom_executable = self.exec_row.get_text().strip()

        if not name:
            self._show_error("Please enter a name for this script.")
            return

        if is_inline:
            if not script_content.strip():
                self._show_error("Please paste or enter script content.")
                return
            resolved_path = ""
            source_type = "inline"
        else:
            if not script_path_raw:
                self._show_error("Please select or enter a script file path.")
                return
            script_path = Path(script_path_raw).expanduser()
            if not script_path.exists() or not script_path.is_file():
                self._show_error(f"Script file does not exist: {script_path}")
                return
            resolved_path = str(script_path)
            source_type = "file"
            script_content = ""

        directory = ""
        if dir_raw:
            expanded_dir = Path(dir_raw).expanduser()
            if not expanded_dir.exists() or not expanded_dir.is_dir():
                self._show_error(f"Working directory does not exist: {expanded_dir}")
                return
            directory = str(expanded_dir)

        sel_idx = self.type_row.get_selected()
        script_type = (
            _SCRIPT_TYPE_LABELS[sel_idx][0]
            if 0 <= sel_idx < len(_SCRIPT_TYPE_LABELS)
            else "auto"
        )
        if script_type not in SCRIPT_TYPES:
            script_type = "auto"

        if self._existing is not None:
            updated = ScriptConfig(
                id=self._existing.id,
                name=name,
                script_path=resolved_path,
                script_type=script_type,
                directory=directory,
                args=args,
                source_type=source_type,
                script_content=script_content,
                custom_executable=custom_executable,
            )
        else:
            updated = ScriptConfig(
                name=name,
                script_path=resolved_path,
                script_type=script_type,
                directory=directory,
                args=args,
                source_type=source_type,
                script_content=script_content,
                custom_executable=custom_executable,
            )

        exec_error = check_script_executable(updated)
        if exec_error:
            self._show_error(exec_error)
            return

        self._on_save(updated)
        self.close()

    def _show_error(self, message: str) -> None:
        self.error_label.set_text(message)
        self.error_label.set_visible(True)


class RunRow(Gtk.ListBoxRow):
    """List row representing a single RunConfig and its live controls."""

    def __init__(
        self,
        run: RunConfig,
        on_start,
        on_stop,
        on_edit,
        on_delete,
    ) -> None:
        super().__init__()
        self.run_id = run.id
        self._run = run

        outer = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=12,
            margin_top=10,
            margin_bottom=10,
            margin_start=12,
            margin_end=12,
        )

        self.status_dot = Gtk.Label(label="●")
        self.status_dot.add_css_class("status-dot")
        self.status_dot.add_css_class("status-stopped")
        outer.append(self.status_dot)

        text_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=3,
            hexpand=True,
        )
        self.title_label = Gtk.Label(xalign=0)
        self.title_label.set_markup(f"<b>{GLib.markup_escape_text(run.name)}</b>")
        text_box.append(self.title_label)

        self.subtitle_label = Gtk.Label(
            label=self._format_subtitle(run),
            xalign=0,
            ellipsize=3,  # Pango.EllipsizeMode.END
        )
        self.subtitle_label.add_css_class("dim-label")
        self.subtitle_label.add_css_class("mono-subtitle")
        text_box.append(self.subtitle_label)

        outer.append(text_box)

        self.port_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
            valign=Gtk.Align.CENTER,
        )
        outer.append(self.port_box)

        self.start_btn = Gtk.Button(label="Start", valign=Gtk.Align.CENTER)
        self.start_btn.add_css_class("suggested-action")
        self.start_btn.connect("clicked", lambda *_: on_start(self.run_id))
        outer.append(self.start_btn)

        self.stop_btn = Gtk.Button(label="Stop", valign=Gtk.Align.CENTER)
        self.stop_btn.add_css_class("destructive-action")
        self.stop_btn.set_sensitive(False)
        self.stop_btn.connect("clicked", lambda *_: on_stop(self.run_id))
        outer.append(self.stop_btn)

        self.edit_btn = Gtk.Button(
            icon_name="document-edit-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text="Edit run",
        )
        self.edit_btn.add_css_class("flat")
        self.edit_btn.connect("clicked", lambda *_: on_edit(self.run_id))
        outer.append(self.edit_btn)

        self.delete_btn = Gtk.Button(
            icon_name="user-trash-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text="Delete run",
        )
        self.delete_btn.add_css_class("flat")
        self.delete_btn.connect("clicked", lambda *_: on_delete(self.run_id))
        outer.append(self.delete_btn)

        self.set_child(outer)

    @staticmethod
    def _format_subtitle(run: RunConfig) -> str:
        port_part = f"  •  PORT={run.port}" if run.port is not None else ""
        return f"{run.command}{port_part}  •  {run.directory}"

    def update_config(self, run: RunConfig) -> None:
        self._run = run
        self.title_label.set_markup(f"<b>{GLib.markup_escape_text(run.name)}</b>")
        self.subtitle_label.set_text(self._format_subtitle(run))

    def update_state(self, status: str, ports: List[int]) -> None:
        for cls in ("status-running", "status-stopped", "status-error"):
            self.status_dot.remove_css_class(cls)
        self.status_dot.add_css_class(f"status-{status}")

        is_running = status == "running"
        self.start_btn.set_sensitive(not is_running)
        self.stop_btn.set_sensitive(is_running)
        self.edit_btn.set_sensitive(not is_running)

        child = self.port_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.port_box.remove(child)
            child = nxt

        if is_running:
            if ports:
                for port in ports:
                    link = Gtk.LinkButton(
                        uri=f"http://localhost:{port}",
                        label=f"localhost:{port}",
                    )
                    link.add_css_class("port-pill")
                    self.port_box.append(link)
            else:
                lbl = Gtk.Label(label="running")
                lbl.add_css_class("dim-label")
                self.port_box.append(lbl)


class ScriptRow(Gtk.ListBoxRow):
    """List row representing a single ScriptConfig and its execution controls."""

    def __init__(
        self,
        script: ScriptConfig,
        on_start,
        on_stop,
        on_edit,
        on_delete,
    ) -> None:
        super().__init__()
        self.script_id = script.id
        self._script = script

        outer = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=12,
            margin_top=10,
            margin_bottom=10,
            margin_start=12,
            margin_end=12,
        )

        self.status_dot = Gtk.Label(label="●")
        self.status_dot.add_css_class("status-dot")
        self.status_dot.add_css_class("status-stopped")
        outer.append(self.status_dot)

        text_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=3,
            hexpand=True,
        )
        self.title_label = Gtk.Label(xalign=0)
        self.title_label.set_markup(f"<b>{GLib.markup_escape_text(script.name)}</b>")
        text_box.append(self.title_label)

        self.subtitle_label = Gtk.Label(
            label=self._format_subtitle(script),
            xalign=0,
            ellipsize=3,
        )
        self.subtitle_label.add_css_class("dim-label")
        self.subtitle_label.add_css_class("mono-subtitle")
        text_box.append(self.subtitle_label)

        outer.append(text_box)

        self.status_label = Gtk.Label(label="", valign=Gtk.Align.CENTER)
        self.status_label.add_css_class("dim-label")
        outer.append(self.status_label)

        self.start_btn = Gtk.Button(label="Run", valign=Gtk.Align.CENTER)
        self.start_btn.add_css_class("suggested-action")
        self.start_btn.connect("clicked", lambda *_: on_start(self.script_id))
        outer.append(self.start_btn)

        self.stop_btn = Gtk.Button(label="Stop", valign=Gtk.Align.CENTER)
        self.stop_btn.add_css_class("destructive-action")
        self.stop_btn.set_sensitive(False)
        self.stop_btn.connect("clicked", lambda *_: on_stop(self.script_id))
        outer.append(self.stop_btn)

        self.edit_btn = Gtk.Button(
            icon_name="document-edit-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text="Edit script",
        )
        self.edit_btn.add_css_class("flat")
        self.edit_btn.connect("clicked", lambda *_: on_edit(self.script_id))
        outer.append(self.edit_btn)

        self.delete_btn = Gtk.Button(
            icon_name="user-trash-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text="Delete script",
        )
        self.delete_btn.add_css_class("flat")
        self.delete_btn.connect("clicked", lambda *_: on_delete(self.script_id))
        outer.append(self.delete_btn)

        self.set_child(outer)

    @staticmethod
    def _format_subtitle(script: ScriptConfig) -> str:
        if script.source_type == "inline":
            line_count = len(script.script_content.splitlines())
            source_part = f"inline ({line_count} {'line' if line_count == 1 else 'lines'})"
        else:
            source_part = script.script_path
        type_part = (
            f"custom: {script.custom_executable}"
            if script.custom_executable
            else script.script_type
        )
        args_part = f" {script.args}" if script.args else ""
        dir_part = f"  •  cwd: {script.directory}" if script.directory else ""
        return f"[{type_part}]  •  {source_part}{args_part}{dir_part}"

    def update_config(self, script: ScriptConfig) -> None:
        self._script = script
        self.title_label.set_markup(f"<b>{GLib.markup_escape_text(script.name)}</b>")
        self.subtitle_label.set_text(self._format_subtitle(script))

    def update_state(self, status: str, exit_code: Optional[int] = None) -> None:
        for cls in ("status-running", "status-stopped", "status-error"):
            self.status_dot.remove_css_class(cls)
        self.status_dot.add_css_class(f"status-{status}")

        is_running = status == "running"
        self.start_btn.set_sensitive(not is_running)
        self.stop_btn.set_sensitive(is_running)
        self.edit_btn.set_sensitive(not is_running)

        if is_running:
            self.status_label.set_text("running")
        elif exit_code is not None:
            self.status_label.set_text(f"exit {exit_code}")
        else:
            self.status_label.set_text("")


class MainWindow(Adw.ApplicationWindow):
    """Main application window for CLI Automator."""

    def __init__(
        self,
        app: Adw.Application,
        store: Optional[RunStore] = None,
        script_store: Optional[ScriptStore] = None,
    ) -> None:
        super().__init__(
            application=app,
            title="CLI Automator",
            default_width=940,
            default_height=700,
        )
        self.store = store or RunStore()
        self.script_store = script_store or ScriptStore()
        self.runs: List[RunConfig] = self.store.load()
        self.scripts: List[ScriptConfig] = self.script_store.load()
        self.rows: Dict[str, RunRow] = {}
        self.script_rows: Dict[str, ScriptRow] = {}
        self.selected_run_id: Optional[str] = None
        self.selected_script_id: Optional[str] = None

        self.manager = ProcessManager(
            on_output=self._on_process_output_thread,
            on_state_change=self._on_process_state_thread,
        )

        self._build_ui()
        self._populate_runs()
        self._populate_scripts()

        all_configs = list(self.runs) + [s.to_run_config() for s in self.scripts]
        reattached = self.manager.reattach(all_configs)
        if reattached:
            self.manager.refresh_ports()
            for rid in reattached:
                st = self.manager.get_state(rid)
                row = self.rows.get(rid)
                if row is not None:
                    row.update_state(st.status, list(st.ports))
                srow = self.script_rows.get(rid)
                if srow is not None:
                    srow.update_state(st.status, st.exit_code)
            self._refresh_log_view()
            self._refresh_script_log_view()

        self.connect("close-request", self._on_close_request)
        GLib.timeout_add(1000, self._poll_ports)

    def _build_ui(self) -> None:
        toolbar_view = Adw.ToolbarView()

        self.view_stack = Adw.ViewStack()
        self.view_stack.connect("notify::visible-child-name", self._on_tab_changed)

        header = Adw.HeaderBar()
        switcher = Adw.ViewSwitcher(
            stack=self.view_stack,
            policy=Adw.ViewSwitcherPolicy.WIDE,
        )
        header.set_title_widget(switcher)

        menu = Gio.Menu()
        menu.append("About CLI Automator", "app.about")
        menu_btn = Gtk.MenuButton(
            icon_name="open-menu-symbolic",
            menu_model=menu,
            tooltip_text="Main Menu",
        )
        header.pack_end(menu_btn)

        self.add_btn = Gtk.Button(label="Add Run")
        self.add_btn.add_css_class("suggested-action")
        self.add_btn.connect("clicked", self._on_add_clicked)
        header.pack_end(self.add_btn)
        toolbar_view.add_top_bar(header)

        # --- Tab 1: Servers ---
        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        paned.set_position(340)
        paned.set_wide_handle(True)

        self.top_stack = Gtk.Stack()
        self.empty_page = Adw.StatusPage(
            title="No Runs Configured",
            description="Click 'Add Run' to configure a local web server or script.",
            icon_name="network-server-symbolic",
        )
        self.top_stack.add_named(self.empty_page, "empty")

        runs_scroll = Gtk.ScrolledWindow(vexpand=True)
        self.runs_list = Gtk.ListBox()
        self.runs_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.runs_list.add_css_class("boxed-list")
        self.runs_list.set_margin_top(12)
        self.runs_list.set_margin_bottom(12)
        self.runs_list.set_margin_start(12)
        self.runs_list.set_margin_end(12)
        self.runs_list.connect("row-selected", self._on_row_selected)
        runs_scroll.set_child(self.runs_list)
        self.top_stack.add_named(runs_scroll, "list")

        paned.set_start_child(self.top_stack)

        log_container = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            margin_top=8,
            margin_bottom=10,
            margin_start=12,
            margin_end=12,
        )
        log_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.log_title = Gtk.Label(label="Output Logs", xalign=0, hexpand=True)
        self.log_title.add_css_class("heading")
        log_header.append(self.log_title)

        clear_btn = Gtk.Button(label="Clear Logs")
        clear_btn.add_css_class("flat")
        clear_btn.connect("clicked", self._on_clear_logs)
        log_header.append(clear_btn)
        log_container.append(log_header)

        log_scroll = Gtk.ScrolledWindow(vexpand=True)
        log_scroll.set_has_frame(True)
        self.log_view = Gtk.TextView(editable=False, cursor_visible=False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_view.add_css_class("log-view")
        self.log_buffer = self.log_view.get_buffer()
        log_scroll.set_child(self.log_view)
        log_container.append(log_scroll)

        paned.set_end_child(log_container)
        servers_page = self.view_stack.add_titled(paned, "servers", "Servers")
        servers_page.set_icon_name("network-server-symbolic")

        # --- Tab 2: Scripts ---
        script_paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        script_paned.set_position(340)
        script_paned.set_wide_handle(True)

        self.script_top_stack = Gtk.Stack()
        self.script_empty_page = Adw.StatusPage(
            title="No Scripts Registered",
            description="Click 'Add Script' to register a Bash, Python, Lua, or executable script.",
            icon_name="utilities-terminal-symbolic",
        )
        self.script_top_stack.add_named(self.script_empty_page, "empty")

        scripts_scroll = Gtk.ScrolledWindow(vexpand=True)
        self.scripts_list = Gtk.ListBox()
        self.scripts_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.scripts_list.add_css_class("boxed-list")
        self.scripts_list.set_margin_top(12)
        self.scripts_list.set_margin_bottom(12)
        self.scripts_list.set_margin_start(12)
        self.scripts_list.set_margin_end(12)
        self.scripts_list.connect("row-selected", self._on_script_row_selected)
        scripts_scroll.set_child(self.scripts_list)
        self.script_top_stack.add_named(scripts_scroll, "list")

        script_paned.set_start_child(self.script_top_stack)

        script_log_container = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            margin_top=8,
            margin_bottom=10,
            margin_start=12,
            margin_end=12,
        )
        script_log_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.script_log_title = Gtk.Label(
            label="Script Output", xalign=0, hexpand=True
        )
        self.script_log_title.add_css_class("heading")
        script_log_header.append(self.script_log_title)

        script_clear_btn = Gtk.Button(label="Clear Logs")
        script_clear_btn.add_css_class("flat")
        script_clear_btn.connect("clicked", self._on_clear_script_logs)
        script_log_header.append(script_clear_btn)
        script_log_container.append(script_log_header)

        script_log_scroll = Gtk.ScrolledWindow(vexpand=True)
        script_log_scroll.set_has_frame(True)
        self.script_log_view = Gtk.TextView(editable=False, cursor_visible=False)
        self.script_log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.script_log_view.add_css_class("log-view")
        self.script_log_buffer = self.script_log_view.get_buffer()
        script_log_scroll.set_child(self.script_log_view)
        script_log_container.append(script_log_scroll)

        script_paned.set_end_child(script_log_container)
        scripts_page = self.view_stack.add_titled(script_paned, "scripts", "Scripts")
        scripts_page.set_icon_name("utilities-terminal-symbolic")

        toolbar_view.set_content(self.view_stack)
        self.set_content(toolbar_view)

    def _on_tab_changed(self, stack: Adw.ViewStack, _param) -> None:
        name = stack.get_visible_child_name()
        self.add_btn.set_label("Add Script" if name == "scripts" else "Add Run")

    def _on_add_clicked(self, _btn: Gtk.Button) -> None:
        if self.view_stack.get_visible_child_name() == "scripts":
            self._open_add_script_dialog()
        else:
            self._open_add_dialog()

    def _populate_runs(self) -> None:
        for run in self.runs:
            self._add_run_row(run)
        self._update_empty_state()
        if self.runs:
            first_row = self.rows.get(self.runs[0].id)
            if first_row is not None:
                self.runs_list.select_row(first_row)

    def _update_empty_state(self) -> None:
        self.top_stack.set_visible_child_name("list" if self.runs else "empty")

    def _add_run_row(self, run: RunConfig) -> RunRow:
        row = RunRow(
            run=run,
            on_start=self._start_run,
            on_stop=self._stop_run,
            on_edit=self._open_edit_dialog,
            on_delete=self._delete_run,
        )
        self.rows[run.id] = row
        self.runs_list.append(row)
        return row

    def _find_run(self, run_id: str) -> Optional[RunConfig]:
        for run in self.runs:
            if run.id == run_id:
                return run
        return None

    def _open_add_dialog(self) -> None:
        def _save(new_run: RunConfig) -> None:
            self.runs.append(new_run)
            self.store.save(self.runs)
            row = self._add_run_row(new_run)
            self._update_empty_state()
            self.runs_list.select_row(row)

        dlg = RunDialog(parent=self, on_save=_save, existing_runs=self.runs)
        dlg.present()

    def _open_edit_dialog(self, run_id: str) -> None:
        existing = self._find_run(run_id)
        if existing is None:
            return

        def _save(updated: RunConfig) -> None:
            for idx, item in enumerate(self.runs):
                if item.id == updated.id:
                    self.runs[idx] = updated
                    break
            self.store.save(self.runs)
            row = self.rows.get(updated.id)
            if row is not None:
                row.update_config(updated)
            if self.selected_run_id == updated.id:
                self.log_title.set_text(f"Output Logs — {updated.name}")

        dlg = RunDialog(
            parent=self, on_save=_save, existing=existing, existing_runs=self.runs
        )
        dlg.present()

    def _delete_run(self, run_id: str) -> None:
        if self.manager.is_running(run_id):
            self.manager.stop(run_id, wait=False)
        self.runs = [r for r in self.runs if r.id != run_id]
        self.store.save(self.runs)
        row = self.rows.pop(run_id, None)
        if row is not None:
            self.runs_list.remove(row)
        if self.selected_run_id == run_id:
            self.selected_run_id = None
            self.log_title.set_text("Output Logs")
            self.log_buffer.set_text("")
        self._update_empty_state()

    def _start_run(self, run_id: str) -> None:
        run = self._find_run(run_id)
        if run is None:
            return
        row = self.rows.get(run_id)
        if row is not None:
            self.runs_list.select_row(row)
        self.manager.start(run)

    def _stop_run(self, run_id: str) -> None:
        self.manager.stop(run_id, wait=False)

    def _on_row_selected(self, _listbox: Gtk.ListBox, row: Optional[Gtk.ListBoxRow]) -> None:
        if row is None or not isinstance(row, RunRow):
            return
        self.selected_run_id = row.run_id
        run = self._find_run(row.run_id)
        if run is not None:
            self.log_title.set_text(f"Output Logs — {run.name}")
        self._refresh_log_view()

    def _on_clear_logs(self, _btn: Gtk.Button) -> None:
        if self.selected_run_id is None:
            return
        self.manager.clear_logs(self.selected_run_id)
        self.log_buffer.set_text("")

    def _refresh_log_view(self) -> None:
        if self.selected_run_id is None:
            self.log_buffer.set_text("")
            return
        state = self.manager.get_state(self.selected_run_id)
        self.log_buffer.set_text("".join(state.logs))
        self._scroll_logs_to_end()

    def _scroll_logs_to_end(self) -> None:
        end_iter = self.log_buffer.get_end_iter()
        mark = self.log_buffer.create_mark(None, end_iter, False)
        self.log_view.scroll_to_mark(mark, 0.0, False, 0.0, 1.0)
        self.log_buffer.delete_mark(mark)

    def _on_process_output_thread(self, run_id: str, line: str) -> None:
        GLib.idle_add(self._handle_output_ui, run_id, line)

    def _handle_output_ui(self, run_id: str, line: str) -> bool:
        if self.selected_run_id == run_id:
            end_iter = self.log_buffer.get_end_iter()
            self.log_buffer.insert(end_iter, line)
            self._scroll_logs_to_end()
        if self.selected_script_id == run_id:
            end_iter = self.script_log_buffer.get_end_iter()
            self.script_log_buffer.insert(end_iter, line)
            self._scroll_script_logs_to_end()
        return GLib.SOURCE_REMOVE

    def _on_process_state_thread(self, run_id: str) -> None:
        GLib.idle_add(self._handle_state_ui, run_id)

    def _handle_state_ui(self, run_id: str) -> bool:
        state = self.manager.get_state(run_id)
        row = self.rows.get(run_id)
        if row is not None:
            row.update_state(state.status, list(state.ports))
        srow = self.script_rows.get(run_id)
        if srow is not None:
            srow.update_state(state.status, state.exit_code)
        return GLib.SOURCE_REMOVE

    # --- Script Tab Handlers ---

    def _populate_scripts(self) -> None:
        for script in self.scripts:
            self._add_script_row(script)
        self._update_script_empty_state()
        if self.scripts:
            first = self.script_rows.get(self.scripts[0].id)
            if first is not None:
                self.scripts_list.select_row(first)

    def _update_script_empty_state(self) -> None:
        self.script_top_stack.set_visible_child_name(
            "list" if self.scripts else "empty"
        )

    def _add_script_row(self, script: ScriptConfig) -> ScriptRow:
        row = ScriptRow(
            script=script,
            on_start=self._start_script,
            on_stop=self._stop_script,
            on_edit=self._open_edit_script_dialog,
            on_delete=self._delete_script,
        )
        self.script_rows[script.id] = row
        self.scripts_list.append(row)
        return row

    def _find_script(self, script_id: str) -> Optional[ScriptConfig]:
        for script in self.scripts:
            if script.id == script_id:
                return script
        return None

    def _open_add_script_dialog(self) -> None:
        def _save(new_script: ScriptConfig) -> None:
            self.scripts.append(new_script)
            self.script_store.save(self.scripts)
            row = self._add_script_row(new_script)
            self._update_script_empty_state()
            self.scripts_list.select_row(row)

        dlg = ScriptDialog(parent=self, on_save=_save)
        dlg.present()

    def _open_edit_script_dialog(self, script_id: str) -> None:
        existing = self._find_script(script_id)
        if existing is None:
            return

        def _save(updated: ScriptConfig) -> None:
            for idx, item in enumerate(self.scripts):
                if item.id == updated.id:
                    self.scripts[idx] = updated
                    break
            self.script_store.save(self.scripts)
            row = self.script_rows.get(updated.id)
            if row is not None:
                row.update_config(updated)
            if self.selected_script_id == updated.id:
                self.script_log_title.set_text(f"Script Output — {updated.name}")

        dlg = ScriptDialog(parent=self, on_save=_save, existing=existing)
        dlg.present()

    def _delete_script(self, script_id: str) -> None:
        if self.manager.is_running(script_id):
            self.manager.stop(script_id, wait=False)
        self.scripts = [s for s in self.scripts if s.id != script_id]
        self.script_store.save(self.scripts)
        cleanup_inline_script(script_id)
        row = self.script_rows.pop(script_id, None)
        if row is not None:
            self.scripts_list.remove(row)
        if self.selected_script_id == script_id:
            self.selected_script_id = None
            self.script_log_title.set_text("Script Output")
            self.script_log_buffer.set_text("")
        self._update_script_empty_state()

    def _start_script(self, script_id: str) -> None:
        script = self._find_script(script_id)
        if script is None:
            return
        row = self.script_rows.get(script_id)
        if row is not None:
            self.scripts_list.select_row(row)
        self.manager.start(script.to_run_config())

    def _stop_script(self, script_id: str) -> None:
        self.manager.stop(script_id, wait=False)

    def _on_script_row_selected(
        self, _listbox: Gtk.ListBox, row: Optional[Gtk.ListBoxRow]
    ) -> None:
        if row is None or not isinstance(row, ScriptRow):
            return
        self.selected_script_id = row.script_id
        script = self._find_script(row.script_id)
        if script is not None:
            self.script_log_title.set_text(f"Script Output — {script.name}")
        self._refresh_script_log_view()

    def _on_clear_script_logs(self, _btn: Gtk.Button) -> None:
        if self.selected_script_id is None:
            return
        self.manager.clear_logs(self.selected_script_id)
        self.script_log_buffer.set_text("")

    def _refresh_script_log_view(self) -> None:
        if self.selected_script_id is None:
            self.script_log_buffer.set_text("")
            return
        state = self.manager.get_state(self.selected_script_id)
        self.script_log_buffer.set_text("".join(state.logs))
        self._scroll_script_logs_to_end()

    def _scroll_script_logs_to_end(self) -> None:
        end_iter = self.script_log_buffer.get_end_iter()
        mark = self.script_log_buffer.create_mark(None, end_iter, False)
        self.script_log_view.scroll_to_mark(mark, 0.0, False, 0.0, 1.0)
        self.script_log_buffer.delete_mark(mark)

    def _poll_ports(self) -> bool:
        changed = self.manager.refresh_ports()
        for rid in changed:
            row = self.rows.get(rid)
            if row is not None:
                state = self.manager.get_state(rid)
                row.update_state(state.status, list(state.ports))
        return GLib.SOURCE_CONTINUE

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        # Leave running servers alive so the next session can re-attach and track them.
        return False


class CliAutomatorApp(Adw.Application):
    """GTK4/Libadwaita Application entry class."""

    def __init__(self) -> None:
        super().__init__(
            application_id="dev.cli_automator.App",
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )
        self._window: Optional[MainWindow] = None

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        about_action = Gio.SimpleAction.new("about", None)
        about_action.connect("activate", self._on_about)
        self.add_action(about_action)

    def do_activate(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_string(APP_CSS)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
            icon_theme = Gtk.IconTheme.get_for_display(display)
            assets_dir = Path(__file__).resolve().parents[2] / "assets"
            if assets_dir.is_dir():
                icon_theme.add_search_path(str(assets_dir))

        if self._window is None:
            self._window = MainWindow(self)
            self._window.set_icon_name("cli-automator")
        self._window.present()

    def _on_about(self, _action: Gio.SimpleAction, _param) -> None:
        about = Adw.AboutWindow(
            transient_for=self._window,
            application_name="CLI Automator",
            application_icon="cli-automator",
            developer_name=__author__,
            version=__version__,
            comments=(
                "Manage and run local web servers and scripts.\n"
                f"Build released: {__build_date__}"
            ),
        )
        about.present()


def main() -> int:
    app = CliAutomatorApp()
    return app.run(None)
