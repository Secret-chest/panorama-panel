import weakref
import types

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Gdk, Gio, GObject, GLib, Gtk4LayerShell


class Applet(Gtk.Box):
    name = "Generic applet"
    description = ""
    icon = Gio.ThemedIcon.new("applications-system")

    __gsignals__ = {
        "config-changed": (GObject.SIGNAL_RUN_FIRST, None, ())
    }

    @classmethod
    def startup_hook(cls, app):
        return

    def __init__(self, orientation=Gtk.Orientation.HORIZONTAL, config=None, application=None, **kwargs):
        super().__init__(orientation=orientation, **kwargs)
        self.add_css_class("panorama-panel-applet")
        if orientation == Gtk.Orientation.VERTICAL:
            self.set_hexpand(True)
            self.set_vexpand(False)
            self.add_css_class("vertical")
        elif orientation == Gtk.Orientation.HORIZONTAL:
            self.set_vexpand(True)
            self.set_hexpand(False)
            self.add_css_class("horizontal")

        self.drag_source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        self.drag_source.connect("prepare", self.provide_drag_data)
        self.drag_source.connect("drag-begin", self.drag_begin)
        self.drag_source.connect("drag-cancel", self.drag_cancel)

    def set_orientation(self, orientation):
        Gtk.Box.set_orientation(self, orientation)
        if orientation == Gtk.Orientation.HORIZONTAL:
            self.remove_css_class("vertical")
            self.add_css_class("horizontal")
        else:
            self.remove_css_class("horizontal")
            self.add_css_class("vertical")

    def provide_drag_data(self, source: Gtk.DragSource, x: float, y: float):
        app = self.get_root().get_application()
        app.drags[id(self)] = self
        value = GObject.Value()
        value.init(GObject.TYPE_UINT64)
        value.set_uint64(id(self))
        return Gdk.ContentProvider.new_for_value(value)

    def drag_begin(self, source: Gtk.DragSource, drag: Gdk.Drag):
        paintable = Gtk.WidgetPaintable.new(self).get_current_image()
        source.set_icon(paintable, 0, 0)
        self.hide()

    def drag_cancel(self, source: Gtk.DragSource, drag: Gdk.Drag, reason: Gdk.DragCancelReason):
        self.show()
        app = self.get_root().get_application()
        del app.drags[id(self)]
        return False

    def get_config(self):
        return {}

    def shutdown(self, app: Gtk.Application):
        return

    def set_panel_position(self, position: Gtk.PositionType):
        return

    def make_draggable(self):
        self.add_controller(self.drag_source)

    def restore_drag(self):
        self.remove_controller(self.drag_source)

    def output_changed(self):
        return

    def placed(self):
        return

    @classmethod
    def print_log(cls, *args, **kwargs):
        print(f"{cls.__name__}:", *args, **kwargs)

    def wl_output_enter(self, output, name):
        pass

    def foreign_toplevel_new(self, manager, toplevel):
        pass

    def foreign_toplevel_output_enter(self, toplevel, output):
        pass

    def foreign_toplevel_output_leave(self, toplevel, output):
        pass

    def foreign_toplevel_app_id(self, toplevel, app_id):
        pass

    def foreign_toplevel_title(self, toplevel, title):
        pass

    def foreign_toplevel_state(self, toplevel, state):
        pass

    def foreign_toplevel_closed(self, toplevel):
        pass


def track_popover(popover: Gtk.Popover):
    popover.connect("show", lambda *args: _popover_shown(popover))
    popover.connect("hide", lambda *args: _popover_hidden(popover))


def _popover_shown(popover: Gtk.Popover):
    popover.get_root().open_popovers.add(id(popover))
    if popover.get_root().autohide:
        GLib.timeout_add(popover.get_root().hide_time // (popover.get_root().size - 1),
                         popover.get_root().slide_in)
    if (Gtk4LayerShell.is_layer_window(popover.get_root())
            and not popover.get_root().can_capture_keyboard):
        Gtk4LayerShell.set_keyboard_mode(
                popover.get_root(),
                Gtk4LayerShell.KeyboardMode.ON_DEMAND
        )

def _popover_hidden(popover: Gtk.Popover):
    popover.get_root().open_popovers.remove(id(popover))
    if not popover.get_root().open_popovers:
        if popover.get_root().autohide:
            GLib.timeout_add(popover.get_root().hide_time // (popover.get_root().size - 1),
                             popover.get_root().slide_out)
        if (Gtk4LayerShell.is_layer_window(popover.get_root())
                and not popover.get_root().can_capture_keyboard):
            Gtk4LayerShell.set_keyboard_mode(
                    popover.get_root(),
                    Gtk4LayerShell.KeyboardMode.NONE
            )


def get_panel_position(applet: Applet) -> Gtk.PositionType:
    return applet.get_root().position


OPPOSITE_POSITION = {
    Gtk.PositionType.TOP: Gtk.PositionType.BOTTOM,
    Gtk.PositionType.BOTTOM: Gtk.PositionType.TOP,
    Gtk.PositionType.LEFT: Gtk.PositionType.RIGHT,
    Gtk.PositionType.RIGHT: Gtk.PositionType.LEFT,
}

POSITION_TO_ARROW = {
    Gtk.PositionType.TOP: Gtk.ArrowType.UP,
    Gtk.PositionType.BOTTOM: Gtk.ArrowType.DOWN,
    Gtk.PositionType.LEFT: Gtk.ArrowType.LEFT,
    Gtk.PositionType.RIGHT: Gtk.ArrowType.RIGHT,
}


def add_icons_to_menu(popover: Gtk.PopoverMenu, size: Gtk.IconSize = Gtk.IconSize.LARGE):
    section = popover.get_child().get_first_child().get_first_child().get_first_child()
    while section is not None:
        child = section.get_first_child().get_first_child()

        while child is not None:
            gutter_box: Gtk.Box = child.get_first_child()
            if isinstance(gutter_box.get_next_sibling(), Gtk.Image):
                # For some reason GTK creates images but they're hidden?
                image: Gtk.Image = gutter_box.get_next_sibling()
                label: Gtk.Label = image.get_next_sibling()

                image.set_icon_size(Gtk.IconSize.LARGE)
                image.set_margin_start(8)
                image.set_margin_end(8)

                child.add_css_class("no-menu-item-padding")

                # Push the arrow to the left
                label.set_halign(Gtk.Align.FILL)
                label.set_hexpand(True)
                label.set_xalign(0)

                # GTK pushes its stance on icons so hard it makes them invisible multiple times;
                # force it visible
                image.set_visible(True)
                image.connect("notify::visible", force_visible_on_visible_notify)

            # Find the submenu if there is one
            subchild = child.get_first_child()
            submenu = None
            while subchild is not None:
                if isinstance(subchild, Gtk.PopoverMenu):
                    submenu = subchild
                subchild = subchild.get_next_sibling()

            # Recursive
            if submenu is not None:
                add_icons_to_menu(submenu)

            child = child.get_next_sibling()

        section = section.get_next_sibling()


def force_visible_on_visible_notify(widget, *args):
    if not widget.get_visible():
        widget.set_visible(True)


def put_context_menu(widget: Gtk.Widget, popover: Gtk.Popover):
    if not popover.get_parent():
        popover.set_parent(widget)

    def show_at(x=None, y=None):
        if x is not None and y is not None:
            rect = Gdk.Rectangle()
            rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
            popover.set_pointing_to(rect)
        else:
            popover.set_pointing_to(None)
        popover.popup()

        return True

    def on_click(controller, n_presses, x, y):
        show_at(x, y)

    def on_long_touch(controller, x, y):
        show_at(x, y)

    right_click_controller = Gtk.GestureClick(button=3)
    right_click_controller.connect("pressed", on_click)
    widget.add_controller(right_click_controller)

    long_press_controller = Gtk.GestureLongPress(touch_only=True)
    long_press_controller.connect("pressed", on_long_touch)
    widget.add_controller(long_press_controller)

    shortcuts = Gtk.ShortcutController(scope=Gtk.ShortcutScope.LOCAL)
    trigger = Gtk.ShortcutTrigger.parse_string("Menu|<Shift>F10")
    action = Gtk.CallbackAction.new(lambda *args: show_at())
    shortcuts.add_shortcut(Gtk.Shortcut.new(trigger, action))
    widget.add_controller(shortcuts)


def connect_object(
        emitter: GObject.GObject, detailed_signal: str,
        callback: Callable, instance: GObject.Object, *args
):
    if (isinstance(callback, types.MethodType)
            and callback.__self__ is instance):
        callback = callback.__func__

    instance_ref = weakref.ref(instance)
    emitter_ref = weakref.ref(emitter)
    handler_id = None

    def proxy(*callback_args):
        self = instance_ref()
        if self is not None:
            return callback(self, *callback_args, *args)
        return None

    def on_finalise():
        source: GObject.Object = emitter_ref()
        if source is not None and handler_id is not None:
            source.disconnect(handler_id)

    handler_id = emitter.connect(detailed_signal, proxy)
    instance.weak_ref(on_finalise)
    return handler_id
