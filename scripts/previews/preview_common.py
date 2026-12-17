"""GTK screenshot support shared by the desktop previews."""

import subprocess
from unittest.mock import patch

from gi.repository import GLib, Graphene, Gtk


def save_preview(window, path, *, form=None, background=False):
    # Adw.Dialog can use a separate native surface on Broadway.
    target = form.get_child() if form else window
    width, height = target.get_width(), target.get_height()
    snapshot = Gtk.Snapshot.new()
    Gtk.WidgetPaintable.new(target).snapshot(snapshot, width, height)
    node = snapshot.to_node()
    if node is None:
        window.queue_draw()
        return False
    if background:
        found, color = window.get_style_context().lookup_color("window_bg_color")
        assert found
        filled = Gtk.Snapshot.new()
        filled.append_color(color, Graphene.Rect().init(0, 0, width, height))
        filled.append_node(node)
        node = filled.to_node()
    texture = window.get_renderer().render_texture(node, None)
    if not texture.save_to_png(str(path)):
        raise RuntimeError(f"Could not save {path}")
    print(path, flush=True)
    return True


def run_preview(app, activate, *, capture):
    """Surface callback failures to the CLI and keep previews off host services."""
    errors = []

    def checked(callback, *args):
        try:
            return callback(*args)
        except Exception as error:
            errors.append(error)
            app.quit()
            return GLib.SOURCE_REMOVE

    def schedule(delay, callback, *args):
        GLib.timeout_add(delay, checked, callback, *args)

    def timed_out():
        raise TimeoutError(f"{app.get_application_id()} capture timed out")

    def start(app):
        if capture:
            schedule(30000, timed_out)
        checked(activate, app, schedule)

    def forbidden(*args, **kwargs):
        raise RuntimeError("Preview blocks processes")

    app.connect("activate", start)
    with (
        patch.object(subprocess, "Popen", forbidden),
        patch.object(subprocess, "run", forbidden),
    ):
        app.run([])
    if errors:
        raise errors[0]
