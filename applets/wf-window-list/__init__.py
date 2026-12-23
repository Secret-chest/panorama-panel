"""
Traditional window list applet for the Panorama panel, compatible
with wlroots-based compositors.
Copyright 2025, roundabout-host.com <vlad@roundabout-host.com>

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

import dataclasses
import sys
import mmap
import locale
import typing
from math import trunc
from pathlib import Path
from pywayland.utils import AnonymousFile
from pywayland.protocol.wayland import WlSeat, WlSurface, WlCompositor, WlOutput, WlBuffer, WlShmPool
from pywayland.protocol.wayland.wl_output import WlOutputProxy
from pywayland.protocol.wlr_foreign_toplevel_management_unstable_v1 import (
    ZwlrForeignToplevelManagerV1,
    ZwlrForeignToplevelHandleV1
)
from pywayland.protocol.wlr_screencopy_unstable_v1 import (
    ZwlrScreencopyManagerV1,
    ZwlrScreencopyFrameV1
)

import panorama_panel

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("GdkWayland", "4.0")

from gi.repository import Gtk, GLib, Gio, Gdk, Pango, GObject, GioUnix


module_directory = Path(__file__).resolve().parent

locale.bindtextdomain("panorama-window-list", module_directory / "locale")
_ = lambda x: locale.dgettext("panorama-window-list", x)

import ctypes
from cffi import FFI
ffi = FFI()
ffi.cdef("""
void * gdk_wayland_display_get_wl_display (void * display);
void * gdk_wayland_surface_get_wl_surface (void * surface);
void * gdk_wayland_monitor_get_wl_output (void * monitor);
""")
gtk = ffi.dlopen("libgtk-4.so.1")

T = typing.TypeVar("T")

@dataclasses.dataclass
class Box(typing.Generic[T]):
    value: typing.Optional[T]

@Gtk.Template(filename=str(module_directory / "panorama-window-list-options.ui"))
class WindowListOptions(Gtk.Window):
    __gtype_name__ = "WindowListOptions"
    button_width_adjustment: Gtk.Adjustment = Gtk.Template.Child()
    workspace_filter_checkbutton: Gtk.CheckButton = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        self.connect("close-request", lambda *args: self.destroy())


def split_bytes_into_ints(array: bytes, size: int = 4) -> list[int]:
    if len(array) % size:
        raise ValueError(f"The byte string's length must be a multiple of {size}")

    values: list[int] = []
    for i in range(0, len(array), size):
        values.append(int.from_bytes(array[i : i+size], byteorder=sys.byteorder))

    return values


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


@dataclasses.dataclass
class WindowState:
    minimised: bool
    maximised: bool
    fullscreen: bool
    focused: bool

    @classmethod
    def from_state_array(cls, array: bytes):
        values = split_bytes_into_ints(array)
        instance = cls(False, False, False, False)
        for value in values:
            match value:
                case 0:
                    instance.maximised = True
                case 1:
                    instance.minimised = True
                case 2:
                    instance.focused = True
                case 3:
                    instance.fullscreen = True

        return instance

    def toggling_minimised(self):
        if not self.minimised:
            return dataclasses.replace(self, minimised=True, focused=False)
        return dataclasses.replace(self, minimised=False)

    def minimising(self):
        return dataclasses.replace(self, minimised=True, focused=False)

    def toggling_maximised(self):
        return dataclasses.replace(self, maximised=(not self.maximised))

    def activating(self):
        return dataclasses.replace(self, focused=True, minimised=False)

    def deactivating(self):
        return dataclasses.replace(self, focused=False)


from gi.repository import Gtk, Gdk

class WindowButtonOptions(GObject.Object):
    def __init__(self, max_width: int, max_list_height: int, scroll_threshold: int):
        super().__init__()
        self._max_width = max_width
        self._max_list_height = max_list_height
        self._scroll_threshold = scroll_threshold

    @GObject.Property(type=int)
    def max_width(self):
        return self._max_width

    @max_width.setter
    def max_width(self, max_width):
        self._max_width = max_width

    @GObject.Property(type=int)
    def max_list_height(self):
        return self._max_list_height

    @max_list_height.setter
    def max_list_height(self, max_list_height):
        self._max_list_height = max_list_height

    @GObject.Property(type=int)
    def scroll_threshold(self):
        return self._scroll_threshold

    @scroll_threshold.setter
    def scroll_threshold(self, scroll_threshold):
        self._scroll_threshold = scroll_threshold


class WindowButtonLayoutManager(Gtk.LayoutManager):
    def __init__(self, options: WindowButtonOptions, button: Gtk.Button, **kwargs):
        super().__init__(**kwargs)
        self.options = options
        self.button = button

    def do_measure(self, widget, orientation, for_size):
        child = widget.get_first_child()
        # if child is None:
        #     return 0, 0, 0, 0

        if orientation == Gtk.Orientation.HORIZONTAL:
            min_width, nat_width, min_baseline, nat_baseline = child.measure(Gtk.Orientation.HORIZONTAL, for_size)
            width = self.options.max_width
            return min_width, width, min_baseline, nat_baseline
        else:
            min_height, nat_height, min_baseline, nat_baseline = child.measure(Gtk.Orientation.VERTICAL, for_size)
            return min_height, nat_height, min_baseline, nat_baseline

    def do_allocate(self, widget, width, height, baseline):
        alloc_width = min(width, self.options.max_width)
        alloc = Gdk.Rectangle()
        alloc.x = 0
        alloc.y = 0
        alloc.width = alloc_width
        alloc.height = height
        child = widget.get_first_child()
        while child is not None:
            if child.should_layout() and not GObject.type_is_a(child, Gtk.Native):
                child.allocate(alloc.width, alloc.height, baseline)
            child = child.get_next_sibling()
        if alloc.width > 0 and alloc.height > 0 and self.button.window_list.wl_surface and not isinstance(self.button.window_list, GroupingWFWindowList):
            self.button.set_rectangle()


class WindowModel(GObject.Object):
    def __init__(self, handle, seat_box, group, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._window_state = WindowState(False, False, False, False)
        self._title = None
        self._wf_ipc_id: typing.Optional[int] = None
        self._handle = handle
        self._app_id = None
        self.outputs = set()
        self.seat_box = seat_box
        self.group = group

    @GObject.Property(type=object)
    def window_state(self):
        return self._window_state

    @window_state.setter
    def window_state(self, value):
        if not self._window_state.minimised and value.minimised:
            self._handle.set_minimized()
        elif self._window_state.minimised and not value.minimised:
            self._handle.unset_minimized()
        if not self._window_state.maximised and value.maximised:
            self._handle.set_maximized()
        elif self._window_state.maximised and not value.maximised:
            self._handle.unset_maximized()
        if not self._window_state.focused and value.focused and self.seat_box.value is not None:
            self._handle.activate(self.seat_box.value)
        self._window_state = value

    @GObject.Property(type=str)
    def title(self):
        return self._title

    @title.setter
    def title(self, value):
        self._title = value

    @GObject.Property(type=int)
    def wf_ipc_id(self):
        return self._wf_ipc_id

    @wf_ipc_id.setter
    def wf_ipc_id(self, value):
        self._wf_ipc_id = value

    @GObject.Property(type=str)
    def app_id(self):
        return self._app_id

    @app_id.setter
    def app_id(self, value):
        app_ids = value.split()
        for app_id in app_ids:
            if app_id.startswith("wf-ipc-"):
                self.wf_ipc_id = int(app_id.removeprefix("wf-ipc-"))
        self._app_id = value

    @GObject.Signal(arg_types=(object,))
    def output_enter(self, output):
        self.outputs.add(output)

    @GObject.Signal(arg_types=(object,))
    def output_leave(self, output):
        self.outputs.discard(output)

    @GObject.Signal
    def closed(self): pass

    def close(self):
        self._handle.close()
        self.emit("closed")

    def set_rectangle(self, surface, x, y, w, h):
        self._handle.set_rectangle(surface, x, y, w, h)


class WindowGroup(GObject.Object):
    def __init__(self):
        super().__init__()
        self.windows: list[WindowModel] = []
        self.selected = None

    @GObject.Signal
    def reordering(self): pass

    @GObject.Signal(arg_types=(object, object))
    def inserted_after(self, window, previous): pass

    @GObject.Signal(arg_types=(object,))
    def removed(self, window): pass

    @GObject.Signal(arg_types=(object,))
    def select(self, window):
        if self.selected is not window:
            if self.selected is not None:
                self.selected.window_state = self.selected.window_state.minimising()
            self.selected = window

    def append(self, window: WindowModel):
        previous_window = self.windows[-1] if self.windows else None
        self.windows.append(window)
        if not window.window_state.minimised:
            self.emit("select", window)
        self.emit("reordering")
        self.emit("inserted_after", window, previous_window)

    def insert_after(self, window: WindowModel, previous: WindowModel):
        previous_index = self.windows.index(previous) if previous is not None else -1
        self.windows.insert(previous_index + 1, window)
        self.emit("reordering")
        self.emit("inserted_after", window, previous)

    def remove(self, window: WindowModel):
        i = self.windows.index(window)
        if i == len(self.windows) - 1:
            i = -1
        self.windows.remove(window)
        if self.selected is window:
            self.emit("select", None if not self.windows else self.windows[i])
        self.emit("reordering")
        self.emit("removed", window)


class WindowListForeignToplevelDelegate(GObject.Object):
    def __init__(self):
        super().__init__()
        self.windows_by_handle: dict[ZwlrForeignToplevelHandleV1, WindowModel] = {}
        self.windows_by_ipc_id: dict[int, WindowModel] = {}
        self.windows_ordered: list[WindowModel] = []
        self.window_groups: list[WindowGroup] = []
        self.seat_box: Box[WlSeat] = Box(None)

    @GObject.Signal
    def reordering(self): pass

    @GObject.Signal
    def reordering_groups(self): pass

    def ensure_handle(self, handle):
        if handle not in self.windows_by_handle:
            self.windows_by_handle[handle] = WindowModel(handle, self.seat_box, None)
            self.windows_ordered.append(self.windows_by_handle[handle])
            self.windows_by_handle[handle].connect("notify::wf-ipc-id", self.change_ipc_id)
            new_group = WindowGroup()
            self.windows_by_handle[handle].group = new_group
            new_group.append(self.windows_by_handle[handle])
            new_group.emit("select", self.windows_by_handle[handle])
            self.window_groups.append(new_group)

    def change_ipc_id(self, window, *args):
        self.windows_by_ipc_id[window.wf_ipc_id] = window

    @GObject.Signal(arg_types=(object, object))
    def output_enter(self, window, output):
        self.emit("reordering")
        self.emit("reordering_groups")

    def foreign_toplevel_output_enter(self, handle, output):
        self.ensure_handle(handle)
        self.windows_by_handle[handle].emit("output_enter", output)
        self.emit("output_enter", self.windows_by_handle[handle], output)

    @GObject.Signal(arg_types=(object, object))
    def output_leave(self, window, output):
        self.emit("reordering")
        self.emit("reordering_groups")

    def foreign_toplevel_output_leave(self, handle, output):
        self.ensure_handle(handle)
        self.windows_by_handle[handle].emit("output_leave", output)
        self.emit("output_leave", self.windows_by_handle[handle], output)

    @GObject.Signal(arg_types=(object, str))
    def title(self, window, title):
        pass

    def foreign_toplevel_title(self, handle, title):
        self.ensure_handle(handle)
        self.windows_by_handle[handle].title = title
        self.emit("title", self.windows_by_handle[handle], title)

    @GObject.Signal(arg_types=(object, object))
    def state(self, window, state):
        pass

    def foreign_toplevel_state(self, handle, state):
        self.ensure_handle(handle)
        window = self.windows_by_handle[handle]
        window._window_state = WindowState.from_state_array(state)
        window.notify("window_state")
        self.emit("state", window, state)
        if window.window_state.focused:
            window.group.emit("select", window)

    @GObject.Signal(arg_types=(object, str))
    def app_id(self, window, app_id):
        pass

    def foreign_toplevel_app_id(self, handle, app_id):
        self.ensure_handle(handle)
        self.windows_by_handle[handle].app_id = app_id
        self.emit("app_id", self.windows_by_handle[handle], app_id)

    @GObject.Signal(arg_types=(object,))
    def closed(self, window):
        window.group.remove(window)
        if not window.group.windows:
            self.window_groups.remove(window.group)
        self.emit("reordering")
        self.emit("reordering_groups")

    def foreign_toplevel_closed(self, handle):
        self.ensure_handle(handle)
        self.windows_by_handle[handle].emit("closed")
        if self.windows_by_handle[handle].wf_ipc_id in self.windows_by_ipc_id:
            self.windows_by_ipc_id.pop(self.windows_by_handle[handle].wf_ipc_id)
        self.windows_ordered.remove(self.windows_by_handle[handle])
        self.emit("closed", self.windows_by_handle[handle])
        self.windows_by_handle.pop(handle)


def ensure_delegate(application) -> WindowListForeignToplevelDelegate:
    if not hasattr(application, "wf_window_list_toplevel_delegate"):
        application.wf_window_list_toplevel_delegate = \
            WindowListForeignToplevelDelegate()
        application.foreign_toplevel_delegates.append(
            application.wf_window_list_toplevel_delegate
        )
    return application.wf_window_list_toplevel_delegate


class WindowButton(Gtk.ToggleButton):
    def __init__(self, window, window_list, **kwargs):
        super().__init__(**kwargs)

        self.window: WindowModel = window

        self.window_list = window_list
        self.popover_open = False
        self.set_has_frame(False)
        self.label = Gtk.Label()
        self.label.add_css_class("panorama-panel-window-list-label")
        self.icon = Gtk.Image.new_from_icon_name("application-x-executable")
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        box.append(self.icon)
        box.append(self.label)
        self.set_child(box)

        self.label.set_ellipsize(Pango.EllipsizeMode.END)
        self.window.bind_property(
                "title",
                self.label,
                "label",
                GObject.BindingFlags.DEFAULT | GObject.BindingFlags.SYNC_CREATE
        )
        self.window.bind_property(
                "title",
                self,
                "tooltip-text",
                GObject.BindingFlags.DEFAULT | GObject.BindingFlags.SYNC_CREATE
        )
        self.previously_minimised = False
        self.on_new_app_id()
        self.on_new_state()
        self.window.connect("notify::app-id", self.on_new_app_id)
        self.window.connect("notify::window-state", self.on_new_state)
        self.set_hexpand(True)
        self.set_vexpand(True)

        self.drag_source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        self.drag_source.connect("prepare", self.provide_drag_data)
        self.drag_source.connect("drag-begin", self.drag_begin)
        self.drag_source.connect("drag-cancel", self.drag_cancel)

        self.add_controller(self.drag_source)

        self.menu = Gio.Menu()
        # TODO: toggle the labels when needed
        self.minimise_item = Gio.MenuItem.new(_("_Minimise"), "button.minimise")
        self.maximise_item = Gio.MenuItem.new(_("Ma_ximise"), "button.maximise")
        self.menu.append_item(self.minimise_item)
        self.menu.append_item(self.maximise_item)
        self.menu.append(_("_Close"), "button.close")
        self.menu.append(_("Window list _options"), "applet.options")
        self.popover_menu = Gtk.PopoverMenu.new_from_model(self.menu)
        self.popover_menu.set_flags(Gtk.PopoverMenuFlags.NESTED)
        self.popover_menu.set_parent(self)
        self.popover_menu.set_has_arrow(False)
        self.popover_menu.set_halign(Gtk.Align.END)
        panorama_panel.track_popover(self.popover_menu)
        panorama_panel.put_context_menu(self, self.popover_menu)
        self.action_group = Gio.SimpleActionGroup()
        close_action = Gio.SimpleAction.new("close")
        close_action.connect("activate", self.close_associated)
        self.action_group.insert(close_action)
        minimise_action = Gio.SimpleAction.new("minimise")
        minimise_action.connect("activate", self.minimise_associated)
        self.action_group.insert(minimise_action)
        maximise_action = Gio.SimpleAction.new("maximise")
        maximise_action.connect("activate", self.maximise_associated)
        self.action_group.insert(maximise_action)

        self.insert_action_group("button", self.action_group)

        self.middle_click_controller = Gtk.GestureClick(button=2)
        self.middle_click_controller.connect("released", self.close_associated)
        self.add_controller(self.middle_click_controller)

        if not self.window_list.live_preview_tooltips:
            return

    def close_associated(self, *args):
        self.window.close()

    def minimise_associated(self, *args):
        self.window.window_state = self.window.window_state.toggling_minimised().deactivating()

    def maximise_associated(self, *args):
        self.window.window_state = self.window.window_state.toggling_maximised()

    def activate_window(self):
        self.window.window_state = self.window.window_state.activating()

    def provide_drag_data(self, source: Gtk.DragSource, x: float, y: float):
        app = self.window_list.application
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
        self.window_list.application.drags.pop(id(self), None)
        self.show()
        return False

    def set_icon_from_app_id(self, app_id):
        app_ids = app_id.split()

        # If on Wayfire, find the IPC ID
        for app_id in app_ids:
            if app_id.startswith("wf-ipc-"):
                self.wf_ipc_id = int(app_id.removeprefix("wf-ipc-"))
                break

        # Try getting an icon from the correct theme
        icon_theme = Gtk.IconTheme.get_for_display(self.get_display())

        for app_id in app_ids:
            if icon_theme.has_icon(app_id):
                self.icon.set_from_icon_name(app_id)
                return

        # If that doesn't work, try getting one from .desktop files
        for app_id in app_ids:
            try:
                desktop_file = GioUnix.DesktopAppInfo.new(app_id + ".desktop")
                if desktop_file:
                    self.icon.set_from_gicon(desktop_file.get_icon())
                    return
            except TypeError:
                # Due to a bug, the constructor may sometimes return C NULL
                pass

    def on_new_app_id(self, *args):
        self.set_icon_from_app_id(self.window.app_id)

    def sync_with_window_state(self, window_state: WindowState):
        if window_state.minimised != self.previously_minimised:
            if window_state.minimised:
                self.add_css_class("panorama-panel-window-list-minimised")
            else:
                self.remove_css_class("panorama-panel-window-list-minimised")
            self.previously_minimised = window_state.minimised

    def on_new_state(self, *args):
        self.sync_with_window_state(self.window.window_state)

    def do_clicked(self):
        if not isinstance(self.window_list, GroupingWFWindowList):
            self.set_rectangle()
        if self.window.window_state.minimised or not self.window.window_state.focused:
            self.activate_window()
        else:
            self.minimise_associated()

    def set_rectangle(self):
        self.window.set_rectangle(self.window_list.wl_surface, *get_widget_rect(self))


class MemberPopover(Gtk.Popover):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)


class WindowGroupButton(Gtk.ToggleButton):
    def __init__(self, window_group: WindowGroup, window_list, is_in_workspace, my_output, **kwargs):
        super().__init__(**kwargs, has_frame=False)

        self.window_state_connection = None
        self.app_id_connection = None
        self.title_tooltip_binding = None
        self.title_label_binding = None
        self.window = None
        self.previously_minimised = False

        self.label = Gtk.Label(ellipsize=Pango.EllipsizeMode.END, hexpand=True, xalign=0, halign=Gtk.Align.START)
        self.label.add_css_class("panorama-panel-window-list-label")
        self.icon = Gtk.Image.new_from_icon_name("application-x-executable")
        self.size_badge = Gtk.Label()
        self.size_badge.add_css_class("panorama-panel-window-list-group-size")
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        box.append(self.icon)
        box.append(self.label)
        box.append(self.size_badge)
        self.set_child(box)

        self.window_group: WindowGroup = window_group
        self.window_list = window_list
        self.is_in_workspace = is_in_workspace
        self.my_output = my_output

        self.list_popover = MemberPopover(
                has_arrow=False,
                autohide=False
        )
        self.list_popover.add_css_class("panorama-panel-window-list-group-list")
        self.list_popover.set_parent(self)
        panorama_panel.track_popover(self.list_popover)

        self.member_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        self.scroller = Gtk.ScrolledWindow(
                hscrollbar_policy=Gtk.PolicyType.NEVER,
                vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                propagate_natural_height=True
        )
        self.window_list.window_button_options.bind_property(
                "max_list_height",
                self.scroller,
                "max_content_height",
                GObject.BindingFlags.DEFAULT | GObject.BindingFlags.SYNC_CREATE
        )
        self.scroller.set_child(self.member_list)
        self.list_popover.set_child(self.scroller)

        # self.window_group.connect("reordering", self.on_reorder)
        self.window_group.connect("inserted_after", self.on_insert_after)
        self.window_group.connect("removed", self.on_remove)
        self.window_group.connect("select", self.on_select)

        self.on_select(self.window_group, self.window_group.selected)

        self.drag_source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        self.drag_source.connect("prepare", self.provide_drag_data)
        self.drag_source.connect("drag-begin", self.drag_begin)
        self.drag_source.connect("drag-cancel", self.drag_cancel)
        self.add_controller(self.drag_source)

        self.scroll = Gtk.EventControllerScroll(
                propagation_phase=Gtk.PropagationPhase.CAPTURE,
                flags=Gtk.EventControllerScrollFlags.VERTICAL
        )
        self.accumulated_scroll = 0
        self.scroll.connect("scroll", self.on_scroll)
        self.scroll.connect("scroll-end", self.on_scroll_end)
        self.add_controller(self.scroll)

        self.middle_click_controller = Gtk.GestureClick(button=2)
        self.middle_click_controller.connect("released", self.close_associated)
        self.add_controller(self.middle_click_controller)

        self.menu = Gio.Menu()
        self.menu.append(_("_Minimise"), "groupbutton.minimise")
        self.menu.append(_("Ma_ximise"), "groupbutton.maximise")
        self.menu.append(_("_Close current"), "groupbutton.close")
        self.menu.append(_("_Close all"), "groupbutton.close-all")
        self.menu.append(_("Window list _options"), "applet.options")
        self.popover_menu = Gtk.PopoverMenu.new_from_model(self.menu)
        self.popover_menu.set_parent(self)
        self.popover_menu.set_flags(Gtk.PopoverMenuFlags.NESTED)
        self.popover_menu.set_has_arrow(False)
        self.popover_menu.set_halign(Gtk.Align.END)
        panorama_panel.track_popover(self.popover_menu)
        panorama_panel.put_context_menu(self, self.popover_menu)
        self.window_buttons: dict[WindowModel, WindowButton] = {}

        self.action_group = Gio.SimpleActionGroup()
        close_action = Gio.SimpleAction.new("close")
        close_action.connect("activate",
                lambda *args: self.window_group.selected.close())
        self.action_group.insert(close_action)
        close_all_action = Gio.SimpleAction.new("close-all")
        close_all_action.connect("activate",
                lambda *args: [window.close()
                               for window in self.window_group.windows])
        self.action_group.insert(close_all_action)
        minimise_action = Gio.SimpleAction.new("minimise")
        minimise_action.connect("activate",
                lambda *args: setattr(
                        self.window_group.selected,
                        "window_state",
                        self.window_group.selected.window_state
                            .toggling_minimised()
                )
        )
        self.action_group.insert(minimise_action)
        maximise_action = Gio.SimpleAction.new("maximise")
        maximise_action.connect("activate",
                lambda *args: setattr(
                        self.window_group.selected,
                        "window_state",
                        self.window_group.selected.window_state
                            .toggling_maximised()
                )
        )
        self.action_group.insert(maximise_action)
        self.insert_action_group("groupbutton", self.action_group)

        self.drop_target = Gtk.DropTarget.new(GObject.TYPE_UINT64, Gdk.DragAction.MOVE)
        self.drop_target.set_gtypes([GObject.TYPE_UINT64])
        self.drop_target.connect("drop", self.drop_button)
        self.member_list.add_controller(self.drop_target)

        self.on_reorder(self.window_group)

    def close_associated(self, controller, n_presses, x, y):
        if len(self.window_group.windows) == 1:
            self.window_group.selected.close()

    def on_scroll(self, scroll, dx, dy):
        unit = scroll.get_unit()

        match unit:
            case Gdk.ScrollUnit.WHEEL:
                self.accumulated_scroll += dy
            case Gdk.ScrollUnit.SURFACE:
                self.accumulated_scroll += dy / self.window_list.window_button_options.scroll_threshold

        i = (
                (
                    self.window_group.windows
                        .index(self.window_group.selected)
                    + trunc(self.accumulated_scroll)
                ) % len(self.window_group.windows)
        )

        self.window_group.windows[i].window_state = \
            self.window_group.windows[i].window_state.activating()

        self.accumulated_scroll -= trunc(self.accumulated_scroll)

    def on_scroll_end(self, scroll):
        self.accumulated_scroll = 0

    def do_clicked(self):
        self.set_rectangle()
        if len(self.window_group.windows) == 1:
            if self.window.window_state.minimised or not self.window.window_state.focused:
                self.window.window_state = self.window.window_state.activating()
            else:
                self.window.window_state = self.window.window_state.minimising()
        else:
            if self.list_popover.get_visible():
                self.list_popover.popdown()
            else:
                self.member_list.set_size_request(self.window_list.window_button_options.max_width, -1)
                self.list_popover.popup()
    
    def do_size_allocate(self, width, height, baseline):
        Gtk.ToggleButton.do_size_allocate(self, width, height, baseline)
        self.list_popover.set_size_request(width, -1)
        self.list_popover.present()

    def do_dispose(self, *args):
        super().do_dispose(*args)
        self.list_popover.unparent()

    def popdown(self):
        if self.will_popdown:
            self.list_popover.popdown()
        self.will_popdown = False
        return False

    def on_reorder(self, group):
        child = self.member_list.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            if isinstance(child, WindowButton):
                self.member_list.remove(child)
            child = next_child
        for window in group.windows:
            window_button = WindowButton(window, self.window_list)
            self.window_buttons[window] = window_button
            self.member_list.append(window_button)

        self.set_size_badge()

    def set_size_badge(self):
        if len(self.window_group.windows) > 1:
            self.size_badge.set_label(locale.format_string("%d", len(self.window_group.windows)))
            self.size_badge.set_visible(True)
        else:
            self.size_badge.set_visible(False)

    def on_insert_after(self, group, window: WindowModel, previous: typing.Optional[WindowModel]):
        button = WindowButton(window, self.window_list)
        self.window_buttons[window] = button
        previous_button = self.window_buttons[previous] if previous is not None else previous
        button.insert_after(self.member_list, previous_button)
        self.set_size_badge()

    def on_remove(self, group, window: WindowModel):
        button = self.window_buttons[window]
        self.window_buttons.pop(window)
        button.unparent()
        self.set_size_badge()

    def set_rectangle(self):
        if not self.is_visible():
            return
        for window in self.window_group.windows:
            window.set_rectangle(self.window_list.wl_surface, *get_widget_rect(self))

    def provide_drag_data(self, source: Gtk.DragSource, x: float, y: float):
        app = self.window_list.application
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
        self.window_list.application.drags.pop(id(self), None)
        self.show()
        return False

    def set_icon_from_app_id(self, app_id):
        app_ids = app_id.split()

        # If on Wayfire, find the IPC ID
        for app_id in app_ids:
            if app_id.startswith("wf-ipc-"):
                self.wf_ipc_id = int(app_id.removeprefix("wf-ipc-"))
                break

        # Try getting an icon from the correct theme
        icon_theme = Gtk.IconTheme.get_for_display(self.get_display())

        for app_id in app_ids:
            if icon_theme.has_icon(app_id):
                self.icon.set_from_icon_name(app_id)
                return

        # If that doesn't work, try getting one from .desktop files
        for app_id in app_ids:
            try:
                desktop_file = GioUnix.DesktopAppInfo.new(app_id + ".desktop")
                if desktop_file:
                    self.icon.set_from_gicon(desktop_file.get_icon())
                    return
            except TypeError:
                # Due to a bug, the constructor may sometimes return C NULL
                pass

    def on_select(self, group, window):
        if window is None or window == self.window:
            return False

        if self.title_label_binding is not None:
            self.title_label_binding.unbind()
        if self.title_tooltip_binding is not None:
            self.title_tooltip_binding.unbind()
        if self.app_id_connection is not None:
            self.window.disconnect(self.app_id_connection)
        if self.window_state_connection is not None:
            self.window.disconnect(self.window_state_connection)
        self.window = window

        self.title_label_binding = self.window.bind_property(
                "title",
                self.label,
                "label",
                GObject.BindingFlags.DEFAULT | GObject.BindingFlags.SYNC_CREATE
        )
        self.title_tooltip_binding = self.window.bind_property(
                "title",
                self,
                "tooltip-text",
                GObject.BindingFlags.DEFAULT | GObject.BindingFlags.SYNC_CREATE
        )

        self.on_new_app_id()
        self.on_new_state()
        self.app_id_connection = self.window.connect("notify::app-id", self.on_new_app_id)
        self.window_state_connection = self.window.connect("notify::window-state", self.on_new_state)

    def on_new_app_id(self, *args):
        self.set_icon_from_app_id(self.window.app_id)

    def sync_with_window_state(self, window_state: WindowState):
        if window_state.minimised != self.previously_minimised:
            if window_state.minimised:
                self.add_css_class("panorama-panel-window-list-minimised")
            else:
                self.remove_css_class("panorama-panel-window-list-minimised")
            self.previously_minimised = window_state.minimised
        self.set_active(window_state.focused)

    def on_new_state(self, *args):
        self.sync_with_window_state(self.window.window_state)

    def drop_button(self, drop_target: Gtk.DropTarget, value: int, x: float, y: float):
        button: WindowButton = self.get_root().get_application().drags.pop(value)
        if button.get_parent() is not self.member_list:
            # Prevent dropping a button from another window list
            return False

        self.window_group.remove(button.window)
        # Find the position where to insert the button
        # Probably we could use the assumption that buttons are homogeneous here for efficiency
        child = self.member_list.get_first_child()
        previous_child = None
        while child:
            if isinstance(child, WindowButton) and child is not button:
                allocation = child.get_allocation()
                child_x, child_y = child.translate_coordinates(self.member_list, 0, 0)
                fraction = (y - child_y) / allocation.height
                if fraction < 0.5:
                    self.window_group.insert_after(
                            button.window,
                            previous_child.window if previous_child is not None else None
                    )
                    break
            previous_child = child
            child = child.get_next_sibling()
        else:
            # self.append(button)
            self.window_group.append(button.window)

        return True


class WFWindowList(panorama_panel.Applet):
    name = _("Wayfire window list")
    description = _("Traditional window list (for Wayfire and other wlroots compositors)")
    icon = Gio.ThemedIcon.new("preferences-system-windows")

    def __init__(self, application, orientation=Gtk.Orientation.HORIZONTAL, config=None, **kwargs):
        super().__init__(orientation=orientation, config=config, application=application, **kwargs)
        self.application = application
        if config is None:
            config = {}

        self.set_homogeneous(True)
        self.add_css_class("panorama-panel-window-list")
        self.window_button_options = WindowButtonOptions(config.get("max_button_width", 256), config.get("max_list_height", 576), 1)
        self.show_only_this_wf_workspace = config.get("show_only_this_wf_workspace", True)
        self.show_only_this_output = config.get("show_only_this_output", True)
        self.icon_size = config.get("icon_size", 24)

        self.toplevel_buttons: dict[ZwlrForeignToplevelHandleV1, WindowButton] = {}
        self.toplevel_buttons_by_wf_id: dict[int, WindowButton] = {}
        # This button doesn't belong to any window but is used for the button group and to be
        # selected when no window is focused
        self.initial_button = Gtk.ToggleButton()

        self.my_output: WlOutput = None
        self.wl_surface: WlSurface = None
        self.compositor: WlCompositor = None
        self.wl_seat: WlSeat = None
        self.output = None
        self.wl_shm: WlShmPool = None
        #self.manager = None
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
            GLib.io_add_watch(GLib.IOChannel.unix_new(fd), GLib.IO_IN, self.on_wf_event, priority=GLib.PRIORITY_HIGH)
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

        app = self.get_root().get_application()
        delegate = ensure_delegate(app)

        self.wl_seat = self.get_root().get_application().wl_seat

        if delegate.seat_box.value is None:
            delegate.seat_box.value = self.wl_seat

        self.regenerate_buttons(delegate)

        delegate.connect("reordering", self.regenerate_buttons)
        delegate.connect("state", self.focus_from_state)

    def focus_from_state(self, delegate, window, state):
        if window in self.toplevel_buttons:
            self.toplevel_buttons[window].set_active(True)
        else:
            self.initial_button.set_active(True)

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

        for button in self.toplevel_buttons.values():
            self.remove(button)
        self.toplevel_buttons = {}
        self.toplevel_buttons_by_wf_id = {}

        for window in delegate.windows_ordered:
            if ((not self.show_only_this_output
                    or self.my_output in window.outputs)
                    and is_in_workspace(window)):
                button = WindowButton(window, self)
                button.set_group(self.initial_button)
                button.set_layout_manager(WindowButtonLayoutManager(self.window_button_options, button))
                self.toplevel_buttons[window] = button
                if window.wf_ipc_id:
                    self.toplevel_buttons_by_wf_id[window.wf_ipc_id] = window
                    self.toplevel_buttons_by_wf_id[window.wf_ipc_id] = window
                self.append(button)

                if window.window_state.focused:
                    button.set_active(True)

        self.set_all_rectangles()

    def get_wf_output_by_name(self, name):
        if not self.wf_socket:
            return None
        for output in self.wf_socket.list_outputs():
            if output["name"] == name:
                return output
        return None

    def on_wf_event(self, source, condition):
        delegate = ensure_delegate(self.get_root().get_application())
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
        button: WindowButton = self.get_root().get_application().drags.pop(value)
        if button.get_parent() is not self:
            # Prevent dropping a button from another window list
            return False

        self.remove(button)
        delegate = ensure_delegate(self.get_root().get_application())
        delegate.windows_ordered.remove(button.window)
        # Find the position where to insert the button
        # Probably we could use the assumption that buttons are homogeneous here for efficiency
        child = self.get_first_child()
        while child:
            if isinstance(child, WindowButton) and child is not button:
                allocation = child.get_allocation()
                child_x, child_y = child.translate_coordinates(self, 0, 0)
                if self.get_orientation() == Gtk.Orientation.HORIZONTAL:
                    fraction = (x - child_x) / allocation.width
                    if self.get_default_direction() == Gtk.TextDirection.RTL:
                        fraction = 1 - fraction
                else:
                    fraction = (y - child_y) / allocation.height
                if fraction < 0.5:
                    i = delegate.windows_ordered.index(child.window)
                    delegate.windows_ordered.insert(i, button.window)
                    break
            child = child.get_next_sibling()
        else:
            # self.append(button)
            delegate.windows_ordered.append(button.window)
        delegate.emit("reordering")

        return True

    def get_wl_resources(self, widget):
        # if self.wf_socket is not None:
        #     self.filter_to_wf_workspace()

        if self.wl_shm:
            return

        self.my_output = None

        self.output = None
        self.wl_shm = self.get_root().get_application().wl_shm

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

    def set_all_rectangles(self):
        if self.get_root().get_native().get_surface():
            wl_surface_ptr = gtk.gdk_wayland_surface_get_wl_surface(
                    ffi.cast("void *", ctypes.pythonapi.PyCapsule_GetPointer(
                            self.get_root().get_native().get_surface().__gpointer__, None)))
            self.wl_surface = WlSurface()
            self.wl_surface._ptr = wl_surface_ptr

        child = self.get_first_child()
        while child is not None and self.wl_surface:
            if isinstance(child, WindowButton):
                x, y, w, h = get_widget_rect(child)
                if w > 0 and h > 0:
                    child.window.set_rectangle(self.wl_surface, x, y, w, h)

            child = child.get_next_sibling()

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

    def remove_workspace_filtering(self):
        for button in self.toplevel_buttons.values():
            if button.get_parent() is None:
                self.append(button)

    def update_workspace_filter(self, checkbutton):
        self.show_only_this_wf_workspace = checkbutton.get_active()
        # if checkbutton.get_active():
        #     self.filter_to_wf_workspace()
        # else:
        #     self.remove_workspace_filtering()
        self.regenerate_buttons(ensure_delegate(self.get_root().get_application()))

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
        }

    def make_draggable(self):
        for button in self.toplevel_buttons.values():
            button.remove_controller(button.drag_source)
            button.set_sensitive(False)

    def restore_drag(self):
        for button in self.toplevel_buttons.values():
            button.add_controller(button.drag_source)
            button.set_sensitive(True)


class GroupingWFWindowList(panorama_panel.Applet):
    name = _("Grouping Wayfire window list")
    description = _("Window list with user-managed exclusive groups (for Wayfire and other wlroots compositors)")
    icon = Gio.ThemedIcon.new("preferences-system-windows")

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

        self.toplevel_buttons: dict[ZwlrForeignToplevelHandleV1, WindowButton] = {}
        self.toplevel_buttons_by_wf_id: dict[int, WindowButton] = {}
        self.group_buttons: dict[WindowGroup, WindowGroupButton] = {}

        self.my_output: WlOutput = None
        self.wl_surface: WlSurface = None
        self.compositor: WlCompositor = None
        self.wl_seat: WlSeat = None
        self.output = None
        self.wl_shm: WlShmPool = None
        #self.manager = None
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
            GLib.io_add_watch(GLib.IOChannel.unix_new(fd), GLib.IO_IN, self.on_wf_event, priority=GLib.PRIORITY_HIGH)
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

        delegate.connect("reordering_groups", self.regenerate_buttons)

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
        self.toplevel_buttons = {}
        self.toplevel_buttons_by_wf_id = {}
        self.group_buttons = {}

        for group in delegate.window_groups:
            if any(is_in_workspace(window) for window in group.windows):
                button = WindowGroupButton(group, self, is_in_workspace, self.my_output)
                button.set_layout_manager(WindowButtonLayoutManager(self.window_button_options, button))
                button.on_reorder(group)
                self.append(button)
                self.group_buttons[group] = button

        GLib.idle_add(self.set_all_rectangles)

    def set_all_rectangles(self):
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

    def on_wf_event(self, source, condition):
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
            # self.append(button)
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
        # if self.wf_socket is not None:
        #     self.filter_to_wf_workspace()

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

    def remove_workspace_filtering(self):
        for button in self.toplevel_buttons.values():
            if button.get_parent() is None:
                self.append(button)

    def update_workspace_filter(self, checkbutton):
        self.show_only_this_wf_workspace = checkbutton.get_active()
        # if checkbutton.get_active():
        #     self.filter_to_wf_workspace()
        # else:
        #     self.remove_workspace_filtering()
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
        for button in self.toplevel_buttons.values():
            button.remove_controller(button.drag_source)
            button.set_sensitive(False)

    def restore_drag(self):
        for button in self.toplevel_buttons.values():
            button.add_controller(button.drag_source)
            button.set_sensitive(True)
