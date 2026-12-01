from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import __author__, __build_date__, __version__  # noqa: E402
from .models import RunConfig, RunStore  # noqa: E402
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

        self.error_label = Gtk.Label(xalign=0)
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


class MainWindow(Adw.ApplicationWindow):
    """Main application window for CLI Automator."""

    def __init__(self, app: Adw.Application, store: Optional[RunStore] = None) -> None:
        super().__init__(
            application=app,
            title="CLI Automator",
            default_width=920,
            default_height=680,
        )
        self.store = store or RunStore()
        self.runs: List[RunConfig] = self.store.load()
        self.rows: Dict[str, RunRow] = {}
        self.selected_run_id: Optional[str] = None

        self.manager = ProcessManager(
            on_output=self._on_process_output_thread,
            on_state_change=self._on_process_state_thread,
        )

        self._build_ui()
        self._populate_runs()

        reattached = self.manager.reattach(self.runs)
        if reattached:
            self.manager.refresh_ports()
            for rid in reattached:
                row = self.rows.get(rid)
                if row is not None:
                    st = self.manager.get_state(rid)
                    row.update_state(st.status, list(st.ports))
            self._refresh_log_view()

        self.connect("close-request", self._on_close_request)
        GLib.timeout_add(1000, self._poll_ports)

    def _build_ui(self) -> None:
        toolbar_view = Adw.ToolbarView()

        header = Adw.HeaderBar()

        menu = Gio.Menu()
        menu.append("About CLI Automator", "app.about")
        menu_btn = Gtk.MenuButton(
            icon_name="open-menu-symbolic",
            menu_model=menu,
            tooltip_text="Main Menu",
        )
        header.pack_end(menu_btn)

        add_btn = Gtk.Button(label="Add Run")
        add_btn.add_css_class("suggested-action")
        add_btn.connect("clicked", lambda *_: self._open_add_dialog())
        header.pack_end(add_btn)
        toolbar_view.add_top_bar(header)

        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        paned.set_position(340)
        paned.set_wide_handle(True)

        # Top: Runs list or empty state
        self.top_stack = Gtk.Stack()
        self.empty_page = Adw.StatusPage(
            title="No Runs Configured",
            description="Click 'Add Run' to configure a local web server or script.",
            icon_name="utilities-terminal-symbolic",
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

        # Bottom: Output logs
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
        toolbar_view.set_content(paned)
        self.set_content(toolbar_view)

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
        return GLib.SOURCE_REMOVE

    def _on_process_state_thread(self, run_id: str) -> None:
        GLib.idle_add(self._handle_state_ui, run_id)

    def _handle_state_ui(self, run_id: str) -> bool:
        row = self.rows.get(run_id)
        if row is not None:
            state = self.manager.get_state(run_id)
            row.update_state(state.status, list(state.ports))
        return GLib.SOURCE_REMOVE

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
