__all__ = [
    "WindowButtonOptions", "WindowButtonLayoutManager",
    "WindowButton", "WindowGroupButton"
]

import locale
import typing

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GObject, Gtk, Gdk, Gio, GioUnix, Pango

from math import trunc

import panorama_panel

from .common import *
from .model import *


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
        if (alloc.width > 0 and alloc.height > 0
                and self.button.window_list.wl_surface):
            self.button.set_rectangle()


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
        panorama_panel.connect_object(self.window, "notify::app-id", WindowButton.on_new_app_id, self)
        panorama_panel.connect_object(self.window, "notify::window-state", WindowButton.on_new_state, self)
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
        if not self.window_list.is_grouping_window_list:
            self.set_rectangle()
        if self.window.window_state.minimised or not self.window.window_state.focused:
            self.activate_window()
        else:
            self.minimise_associated()

    def set_rectangle(self):
        if self.window_list.is_grouping_window_list:
            # This depends on the widget layout.
            assert isinstance(self.get_native(), Gtk.Widget)
            if isinstance(self.get_native(), Gtk.Widget):
                self.window.set_rectangle(
                        self.window_list.wl_surface,
                        *get_widget_rect(self.get_native().get_parent())
                )
        else:
            self.window.set_rectangle(
                    self.window_list.wl_surface,
                    *get_widget_rect(self)
            )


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
        self.window: typing.Optional[GObject.Object] = None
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

        panorama_panel.connect_object(self.window_group, "inserted_after", WindowGroupButton.on_insert_after, self)
        panorama_panel.connect_object(self.window_group, "removed", WindowGroupButton.on_remove, self)
        panorama_panel.connect_object(self.window_group, "select", WindowGroupButton.on_select, self)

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
        self.menu.append(_("Close _all"), "groupbutton.close-all")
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
            return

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
        self.app_id_connection = panorama_panel.connect_object(
                self.window,
                "notify::app-id",
                WindowGroupButton.on_new_app_id,
                self
        )
        self.window_state_connection = panorama_panel.connect_object(
                self.window,
                "notify::window-state",
                WindowGroupButton.on_new_state,
                self
        )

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
            self.window_group.append(button.window)

        return True
