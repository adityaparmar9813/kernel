"""Top-of-screen, notification-style overlay (GTK4 + gtk4-layer-shell, Wayland).

Run `python3 -m kernel.overlay --demo` to preview with a hard-coded conversation.
The daemon will drive it through `Overlay.set_conversation(...)`.
"""
import math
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
box.card { transition: opacity 250ms ease-out; }
box.card.fading, drawingarea.orb.fading { opacity: 0; }
drawingarea.orb { transition: opacity 250ms ease-out; margin: 12px; }
label.user { background: #3b4261; color: #e6e6f0; }
label.kernel { background: #2f5d8a; color: #ffffff; }
label.tool { background: #2a2a36; color: #9a9aac; font-size: 12px; }
"""

MAX_LINES = 6
ORB_SIZE = 72


class Orb(Gtk.DrawingArea):
    """A soft glowing ball that breathes while Kernel is loading, Siri-style."""

    def __init__(self):
        super().__init__()
        self.add_css_class("orb")
        self.set_content_width(ORB_SIZE)
        self.set_content_height(ORB_SIZE)
        self.set_halign(Gtk.Align.CENTER)
        self.set_draw_func(self._draw)
        self._tick = None
        self._t0 = 0.0

    def start(self):
        if self._tick is None:
            self._t0 = GLib.get_monotonic_time() / 1e6
            self._tick = self.add_tick_callback(lambda *_: self.queue_draw() or True)

    def stop(self):
        if self._tick is not None:
            self.remove_tick_callback(self._tick)
            self._tick = None

    def _draw(self, _area, cr, w, h):
        import cairo
        t = GLib.get_monotonic_time() / 1e6 - self._t0
        breathe = 0.5 + 0.5 * math.sin(t * 2.6)
        cx, cy = w / 2, h / 2
        core = w * (0.20 + 0.03 * breathe)
        # Outer glow
        glow = cairo.RadialGradient(cx, cy, core * 0.6, cx, cy, w / 2)
        glow.add_color_stop_rgba(0, 1.0, 0.35, 0.30, 0.55 + 0.25 * breathe)
        glow.add_color_stop_rgba(0.5, 0.90, 0.20, 0.45, 0.20 + 0.10 * breathe)
        glow.add_color_stop_rgba(1, 0.90, 0.20, 0.45, 0.0)
        cr.set_source(glow)
        cr.arc(cx, cy, w / 2, 0, 2 * math.pi)
        cr.fill()
        # Two drifting colour blobs inside the core
        for phase, (r, g, b) in ((0.0, (1.0, 0.65, 0.25)), (math.pi, (1.0, 0.20, 0.50))):
            ox = math.cos(t * 1.7 + phase) * core * 0.35
            oy = math.sin(t * 1.3 + phase) * core * 0.35
            blob = cairo.RadialGradient(cx + ox, cy + oy, 0, cx + ox, cy + oy, core * 1.1)
            blob.add_color_stop_rgba(0, r, g, b, 0.95)
            blob.add_color_stop_rgba(1, r, g, b, 0.0)
            cr.save()
            cr.arc(cx, cy, core, 0, 2 * math.pi)
            cr.clip()
            cr.set_source(blob)
            cr.paint()
            cr.restore()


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
        self.orb = Orb()
        self.orb.set_visible(False)
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.append(self.orb)
        root.append(self.card)
        self.set_child(root)
        self.card.set_visible(False)
        self._fade_id = 0

    def _cancel_fade(self):
        if self._fade_id:
            GLib.source_remove(self._fade_id)
            self._fade_id = 0
        self.card.remove_css_class("fading")
        self.orb.remove_css_class("fading")

    def show_activating(self):
        """Kernel is waking but its tools are still loading: show only the orb."""
        self._cancel_fade()
        self.card.set_visible(False)
        self.orb.set_visible(True)
        self.orb.start()
        self.present()

    def set_conversation(self, lines):
        """lines: list of (role, text); role in {'user', 'kernel', 'tool'}."""
        self._cancel_fade()
        self.orb.stop()
        self.orb.set_visible(False)
        self.card.set_visible(True)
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
        """Fade out, then hide."""
        self.card.add_css_class("fading")
        self.orb.add_css_class("fading")

        def done():
            self._fade_id = 0
            self.orb.stop()
            self.set_visible(False)
            return False
        self._fade_id = GLib.timeout_add(260, done)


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

        ov.show_activating()  # orb while tools load, then the conversation
        GLib.timeout_add(2500, advance)
        GLib.timeout_add(4000, advance)

    app.connect("activate", on_activate)
    app.run([])


if __name__ == "__main__":
    if "--demo" in sys.argv:
        run_demo()
    else:
        print("use --demo to preview")
