"""Shared chrome and exit choices for fullscreen setup windows."""

import subprocess
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

from .branding import BRANDING


class SetupWindowBase(Adw.ApplicationWindow):
    def __init__(self, app, title, width):
        super().__init__(application=app, title=title)
        self.set_default_size(width, 760)
        self.add_css_class("installer")
        Gtk.IconTheme.get_for_display(self.get_display()).add_search_path(
            str(BRANDING / "icons")
        )
        self.fullscreen()
        self._close_dialog = None
        self.connect("close-request", self._close_requested)

        self.style_manager = Adw.StyleManager.get_default()
        self.css_provider = None
        self._update_style()
        self.style_manager.connect("notify::dark", self._update_style)
        self.style_manager.connect("notify::high-contrast", self._update_style)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(
            Gtk.Label(label="MertensiaOS", css_classes=["brand-name"])
        )
        header.add_css_class("flat")
        toolbar.add_top_bar(header)
        self.stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            transition_duration=180,
            vhomogeneous=False,
            hhomogeneous=False,
        )
        toolbar.set_content(self.stack)
        self.set_content(toolbar)


def show_exit_dialog(window, dialog, return_label, busy):
    dialog.add_response("return", return_label)
    if not busy:
        for response, label in (("restart", "Restart"), ("shutdown", "Shut down")):
            dialog.add_response(response, label)
            dialog.set_response_appearance(response, Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("return")
    dialog.set_close_response("return")
    dialog.connect("response", window._close_response)
    window._close_dialog = dialog
    dialog.present(window)
    return True


def handle_exit(window, response, busy):
    # Recheck at activation time so an old dialog cannot interrupt a helper.
    window._close_dialog = None
    if not busy and response in {"restart", "shutdown"}:
        subprocess.Popen(
            ["systemctl", "reboot" if response == "restart" else "poweroff"]
        )
