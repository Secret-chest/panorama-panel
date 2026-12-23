"""
Traditional window list applet for the Panorama panel, compatible
with wlroots-based compositors.
Copyright 2026, <vlad@pan.gl>

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public Licence as published by
the Free Software Foundation, either version 3 of the Licence, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
GNU General Public Licence for more details.

You should have received a copy of the GNU General Public Licence
along with this program. If not, see <https://www.gnu.org/licenses/>.
"""

__all__ = ["GroupingWFWindowList"]

import ctypes
import typing

from pywayland.protocol.wayland import WlSeat, WlSurface, WlCompositor, WlOutput, WlShmPool

from .common import *
from .model import *
from .buttons import *
from .config_gui import *

import panorama_panel

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("GdkWayland", "4.0")

from gi.repository import Gtk, GLib, Gio, Gdk, GObject


class GroupingWFWindowList(panorama_panel.Applet):
    name = _("Grouping Wayfire window list")
    description = _("Window list with user-managed exclusive groups (for Wayfire and other wlroots compositors)")
    icon = Gio.ThemedIcon.new("preferences-system-windows")
    is_grouping_window_list = True

    custom_css = """
    .panorama-panel-window-list-group-size {
        font-weight: 700;
        font-size: 1.125em;
        font-style: normal;
    }
    """

    def __init__(self, application, orientation=Gtk.Orientation.HORIZONTAL, config=None, **kwargs):
        super().__init__(orientation=orientation, config=config, application=application, **kwargs)
        self.application = application
        if config is None:
            config = {}

        self.set_homogeneous(True)
        self.add_css_class("panorama-panel-window-list")
        self.window_button_options = WindowButtonOptions(config.get("max_button_width", 256), config.get("max_list_height", 576), config.get("scroll_threshold", 24))
        self.show_only_this_wf_workspace = config.get("show_only_this_wf_workspace", True)
        self.show_only_this_output = config.get("show_only_this_output", True)
        self.icon_size = config.get("icon_size", 24)
        self.group_buttons: dict[WindowGroup, WindowGroupButton] = {}

        self.my_output: typing.Optional[WlOutput] = None
        self.wl_surface: typing.Optional[WlSurface] = None
        self.compositor: typing.Optional[WlCompositor] = None
        self.wl_seat: typing.Optional[WlSeat] = None
        self.output = None
        self.wl_shm: typing.Optional[WlShmPool] = None
        self.screencopy_manager = None
        self.live_preview_output_name = None

        self.context_menu = self.make_context_menu()
        panorama_panel.track_popover(self.context_menu)
        panorama_panel.put_context_menu(self, self.context_menu)

        action_group = Gio.SimpleActionGroup()
        options_action = Gio.SimpleAction.new("options", None)
        options_action.connect("activate", self.show_options)
        action_group.add_action(options_action)
        self.insert_action_group("applet", action_group)
        # Wait for the widget to be in a layer-shell window before doing this
        self.connect("realize", self.get_wl_resources)

        self.options_window = None

        # Support button reordering
        self.drop_target = Gtk.DropTarget.new(GObject.TYPE_UINT64, Gdk.DragAction.MOVE)
        self.drop_target.set_gtypes([GObject.TYPE_UINT64])
        self.drop_target.connect("drop", self.drop_button)

        self.add_controller(self.drop_target)

    @classmethod
    def startup_hook(cls, app):
        ensure_delegate(app)

        css_provider = Gtk.CssProvider()
        css_provider.load_from_data(cls.custom_css)
        Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(),
                css_provider,
                100
        )

    def placed(self):
        # Make a Wayfire socket for workspace handling
        self.live_preview_tooltips = False
        try:
            import wayfire
            from wayfire.core.template import get_msg_template
            self.wf_socket = wayfire.WayfireSocket()
            self.get_msg_template = get_msg_template
            self.wf_socket.watch(["view-workspace-changed", "wset-workspace-changed"])
            fd = self.wf_socket.client.fileno()
            GLib.io_add_watch(GLib.IOChannel.unix_new(fd), GLib.PRIORITY_HIGH, GLib.IOCondition(GLib.IO_IN), self.on_wf_event)
        except:
            # Wayfire raises Exception itself, so it cannot be narrowed down
            self.wf_socket = None

        self.wl_surface = None
        if self.get_root().get_native().get_surface():
            wl_surface_ptr = gtk.gdk_wayland_surface_get_wl_surface(
                    ffi.cast("void *", ctypes.pythonapi.PyCapsule_GetPointer(
                            self.get_root().get_native().get_surface().__gpointer__, None)))
            self.wl_surface = WlSurface()
            self.wl_surface._ptr = wl_surface_ptr

        delegate = ensure_delegate(self.application)

        self.wl_seat = self.application.wl_seat

        if delegate.seat_box.value is None:
            delegate.seat_box.value = self.wl_seat

        self.regenerate_buttons(delegate)

        panorama_panel.connect_object(
                delegate,
                "reordering_groups",
                GroupingWFWindowList.regenerate_buttons,
                self
        )

    def regenerate_buttons(self, delegate):
        def is_in_workspace(window):
            return True

        ipc_output = self.get_wf_output_by_name(self.get_root().monitor_name)
        if ipc_output and self.show_only_this_wf_workspace:
            def is_in_workspace(window: WindowModel):
                wf_id = window.wf_ipc_id
                view = self.wf_socket.get_view(wf_id)
                mid_x = view["geometry"]["x"] + view["geometry"]["width"] / 2
                mid_y = view["geometry"]["y"] + view["geometry"]["height"] / 2
                output_width = ipc_output["geometry"]["width"]
                output_height = ipc_output["geometry"]["height"]
                return 0 <= mid_x < output_width and 0 <= mid_y < output_height and self.my_output in window.outputs

        for button in self.group_buttons.values():
            self.remove(button)
        old_group_buttons = self.group_buttons
        self.group_buttons = {}

        for group in delegate.window_groups:
            if any(is_in_workspace(window) for window in group.windows):
                if group not in old_group_buttons:
                    button = WindowGroupButton(group, self, is_in_workspace, self.my_output)
                    button.set_layout_manager(WindowButtonLayoutManager(self.window_button_options, button))
                else:
                    button = old_group_buttons[group]
                button.set_visible(True)
                self.append(button)
                self.group_buttons[group] = button

        GLib.idle_add(self.set_all_rectangles)

    def set_all_rectangles(self, *args):
        if self.get_root().get_native().get_surface():
            wl_surface_ptr = gtk.gdk_wayland_surface_get_wl_surface(
                    ffi.cast("void *", ctypes.pythonapi.PyCapsule_GetPointer(
                            self.get_root().get_native().get_surface().__gpointer__, None)))
            self.wl_surface = WlSurface()
            self.wl_surface._ptr = wl_surface_ptr

        child = self.get_first_child()
        while child is not None and self.wl_surface is not None:
            if isinstance(child, WindowGroupButton):
                child.set_rectangle()

            child = child.get_next_sibling()

        return False

    def get_wf_output_by_name(self, name):
        if not self.wf_socket:
            return None
        for output in self.wf_socket.list_outputs():
            if output["name"] == name:
                return output
        return None

    def on_wf_event(self, source, condition, *args):
        delegate = ensure_delegate(self.application)
        if condition & GLib.IO_IN:
            try:
                message = self.wf_socket.read_next_event()
                event = message.get("event")
                match event:
                    case "view-workspace-changed":
                        view = message.get("view", {})
                        if view["output-name"] == self.get_root().monitor_name:
                            self.regenerate_buttons(delegate)
                    case "wset-workspace-changed":
                        output_name = self.get_root().monitor_name
                        if message["wset-data"]["output-name"] == output_name:
                            # It has changed on this monitor; refresh the window list
                            self.regenerate_buttons(delegate)

            except Exception as e:
                self.print_log("Error reading Wayfire event:", e)
        return True

    def drop_button(self, drop_target: Gtk.DropTarget, value: int, x: float, y: float):
        button: WindowGroupButton | WindowButton = self.application.drags.pop(value)
        if button.window_list is not self:
            # Prevent dropping a button from another window list
            return False
        # Since the original button has disappeared, reset the
        # rectangles to reflect the shifting of the others.
        self.set_all_rectangles()
        delegate = ensure_delegate(self.application)
        # Find the position where to insert the button
        # Probably we could use the assumption that buttons are homogeneous here for efficiency
        child = self.get_first_child()
        while child:
            if isinstance(child, WindowGroupButton) and child is not button:
                allocation = child.get_allocation()
                child_x, child_y = child.translate_coordinates(self, 0, 0)
                if self.get_orientation() == Gtk.Orientation.HORIZONTAL:
                    fraction = (x - child_x) / allocation.width
                    if self.get_default_direction() == Gtk.TextDirection.RTL:
                        fraction = 1 - fraction
                else:
                    fraction = (y - child_y) / allocation.height
                if fraction <= 0.25:
                    if isinstance(button, WindowGroupButton):
                        delegate.window_groups.remove(button.window_group)
                        i = delegate.window_groups.index(child.window_group)
                        delegate.window_groups.insert(i, button.window_group)
                    elif isinstance(button, WindowButton):
                        new_group = WindowGroup()
                        window = button.window
                        window.group.remove(window)
                        new_group.append(window)
                        window.group = new_group
                        new_group.emit("select", window)
                        i = delegate.window_groups.index(child.window_group)
                        delegate.window_groups.insert(i, new_group)
                    delegate.emit("reordering_groups")
                    break
                elif fraction < 0.75:
                    if isinstance(button, WindowGroupButton):
                        for window in button.window_group.windows:
                            window.group = child.window_group
                            child.window_group.append(window)
                        button.window_group.windows = []
                        delegate.window_groups.remove(button.window_group)
                        child.window_group.emit("reordering")
                        delegate.emit("reordering_groups")
                    elif isinstance(button, WindowButton):
                        window = button.window
                        window.group.remove(window)
                        if not window.group.windows:
                            delegate.window_groups.remove(window.group)
                        window.group = child.window_group
                        child.window_group.append(window)
                        delegate.emit("reordering_groups")
                    break

            child = child.get_next_sibling()
        else:
            if isinstance(button, WindowGroupButton):
                delegate.window_groups.remove(button.window_group)
                delegate.window_groups.append(button.window_group)
            elif isinstance(button, WindowButton):
                new_group = WindowGroup()
                window = button.window
                window.group.remove(window)
                if not window.group.windows:
                    delegate.window_groups.remove(window.group)
                window.group = new_group
                new_group.append(window)
                new_group.emit("select", window)
                delegate.window_groups.append(new_group)
            delegate.emit("reordering_groups")

        return True

    def get_wl_resources(self, widget):
        if self.wl_shm:
            return

        self.my_output = None

        self.output = None
        self.wl_shm = self.application.wl_shm

    def wl_output_enter(self, output, name):
        if not self.my_output and name == self.get_root().monitor_name:
            self.wl_surface = None
            if self.get_root().get_native().get_surface():
                wl_surface_ptr = gtk.gdk_wayland_surface_get_wl_surface(
                        ffi.cast("void *", ctypes.pythonapi.PyCapsule_GetPointer(
                                self.get_root().get_native().get_surface().__gpointer__, None)))
                self.wl_surface = WlSurface()
                self.wl_surface._ptr = wl_surface_ptr
            self.my_output = output

    def make_context_menu(self):
        menu = Gio.Menu()
        menu.append(_("Window list _options"), "applet.options")
        context_menu = Gtk.PopoverMenu.new_from_model(menu)
        context_menu.set_has_arrow(False)
        context_menu.set_parent(self)
        context_menu.set_halign(Gtk.Align.START)
        context_menu.set_flags(Gtk.PopoverMenuFlags.NESTED)
        return context_menu

    def show_options(self, _0=None, _1=None):
        if self.options_window is None:
            self.options_window = WindowListOptions()
            self.options_window.button_width_adjustment.set_value(self.window_button_options.max_width)
            self.options_window.button_width_adjustment.connect("value-changed", self.update_button_options)
            self.options_window.workspace_filter_checkbutton.set_active(self.show_only_this_wf_workspace)
            self.options_window.workspace_filter_checkbutton.connect("toggled", self.update_workspace_filter)

            def reset_window(*args):
                self.options_window = None

            self.options_window.connect("close-request", reset_window)
        self.options_window.present()

    def update_workspace_filter(self, checkbutton):
        self.show_only_this_wf_workspace = checkbutton.get_active()
        self.regenerate_buttons(ensure_delegate(self.application))

    def update_button_options(self, adjustment):
        self.window_button_options.max_width = adjustment.get_value()
        child: Gtk.Widget = self.get_first_child()
        while child:
            child.queue_allocate()
            child.queue_resize()
            child.queue_draw()
            child = child.get_next_sibling()

        self.emit("config-changed")

    def get_config(self):
        return {
            "max_button_width": self.window_button_options.max_width,
            "show_only_this_wf_workspace": self.show_only_this_wf_workspace,
            "show_only_this_output": self.show_only_this_output,
            "max_list_height": self.window_button_options.max_list_height,
            "scroll_threshold": self.window_button_options.scroll_threshold,
        }

    def make_draggable(self):
        for button in self.group_buttons.values():
            button.remove_controller(button.drag_source)
            button.set_sensitive(False)

    def restore_drag(self):
        for button in self.group_buttons.values():
            button.add_controller(button.drag_source)
            button.set_sensitive(True)
