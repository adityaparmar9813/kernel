"""Top-of-screen, notification-style overlay (GTK4 + gtk4-layer-shell, Wayland).

Run `python3 -m kernel.overlay --demo` to preview with a hard-coded conversation.
The daemon will drive it through `Overlay.set_conversation(...)`.
"""
import os
import sys

# gtk4-layer-shell must load before libwayland-client; re-exec once with it
# preloaded. Also skip the xdg-desktop-portal lookups (none runs on Hyprland).
_LIB = "/usr/lib64/libgtk4-layer-shell.so"
if os.path.exists(_LIB) and _LIB not in os.environ.get("LD_PRELOAD", ""):
    os.environ["LD_PRELOAD"] = (_LIB + ":" + os.environ.get("LD_PRELOAD", "")).rstrip(":")
    os.environ["GDK_DEBUG"] = "no-portals"
    os.execv(sys.executable, sys.orig_argv)
# Already loaded into this process; keep it out of child processes' environment.
os.environ["LD_PRELOAD"] = ":".join(
    p for p in os.environ.get("LD_PRELOAD", "").split(":") if p and p != _LIB)
if not os.environ["LD_PRELOAD"]:
    del os.environ["LD_PRELOAD"]

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell as LayerShell  # noqa: E402

CSS = b"""
window.kernel { background: transparent; }
box.card {
    background: rgba(24, 24, 32, 0.92);
    border-radius: 14px;
    padding: 12px 16px;
    margin: 12px;
    min-width: 420px;
}
label.bubble {
    font-size: 14px;
    border-radius: 12px;
    padding: 7px 12px;
}
label.user { background: #3b4261; color: #e6e6f0; }
label.kernel { background: #2f5d8a; color: #ffffff; }
label.tool { background: #2a2a36; color: #9a9aac; font-size: 12px; }
"""

MAX_LINES = 6


class Overlay(Gtk.Window):
    def __init__(self, app):
        super().__init__(application=app)
        self.add_css_class("kernel")
        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, "kernel")
        LayerShell.set_layer(self, LayerShell.Layer.OVERLAY)
        LayerShell.set_anchor(self, LayerShell.Edge.TOP, True)
        LayerShell.set_margin(self, LayerShell.Edge.TOP, 28)  # floats off the edge
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.NONE)

        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.card.add_css_class("card")
        self.set_child(self.card)

    def set_conversation(self, lines):
        """lines: list of (role, text); role in {'user', 'kernel', 'tool'}."""
        child = self.card.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.card.remove(child)
            child = nxt
        for role, text in lines[-MAX_LINES:]:
            label = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=48)
            label.add_css_class("bubble")
            label.add_css_class(role)
            # you on the left; Kernel and its tool calls on the right
            label.set_halign(Gtk.Align.START if role == "user" else Gtk.Align.END)
            self.card.append(label)
        self.present()

    def hide_overlay(self):
        self.set_visible(False)


def apply_css():
    css = Gtk.CssProvider()
    css.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def run_demo():
    app = Gtk.Application(application_id="dev.kernel.overlay")

    def on_activate(app):
        apply_css()
        ov = Overlay(app)
        steps = [
            [("kernel", "copy")],
            [("kernel", "copy"), ("user", "How much disk space is free?")],
            [("kernel", "copy"), ("user", "How much disk space is free?"),
             ("tool", "df -h /")],
            [("kernel", "copy"), ("user", "How much disk space is free?"),
             ("tool", "df -h /"), ("kernel", "312 GB free on /.")],
        ]
        i = {"n": 0}

        def advance():
            if i["n"] < len(steps):
                ov.set_conversation(steps[i["n"]])
                i["n"] += 1
                return True
            GLib.timeout_add(2500, app.quit)
            return False

        advance()
        GLib.timeout_add(1500, advance)

    app.connect("activate", on_activate)
    app.run([])


if __name__ == "__main__":
    if "--demo" in sys.argv:
        run_demo()
    else:
        print("use --demo to preview")
