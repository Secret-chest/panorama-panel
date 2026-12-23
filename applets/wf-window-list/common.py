__all__ = [
    "module_directory", "_", "get_widget_rect", "ffi", "gtk"
]

import locale

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Gdk

from pathlib import Path

module_directory = Path(__file__).resolve().parent

locale.bindtextdomain("panorama-window-list", module_directory / "locale")
_ = lambda x: locale.dgettext("panorama-window-list", x)


def get_widget_rect(widget: Gtk.Widget) -> tuple[int, int, int, int]:
    width = int(widget.get_width())
    height = int(widget.get_height())

    toplevel = widget.get_root()
    if not toplevel:
        return 0, 0, width, height

    x, y = widget.translate_coordinates(toplevel, 0, 0)
    x = int(x)
    y = int(y)

    return x, y, width, height


from cffi import FFI

ffi = FFI()
ffi.cdef("""
void * gdk_wayland_display_get_wl_display (void * display);
void * gdk_wayland_surface_get_wl_surface (void * surface);
void * gdk_wayland_monitor_get_wl_output (void * monitor);
""")
gtk = ffi.dlopen("libgtk-4.so.1")

