import typing
from shared import panorama_panel
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from main import Panel, PanoramaPanel, AppletArea

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("GdkWayland", "4.0")

from gi.repository import Gtk, GLib, Gtk4LayerShell, Gio, Gdk, Pango, GObject, GioUnix

module_directory = Path(__file__).resolve().parent

@Gtk.Template(filename=str(module_directory / "panel-configurator.ui"))
class PanelConfigurator(Gtk.Frame):
    __gtype_name__ = "PanelConfigurator"

    panel_size_adjustment: Gtk.Adjustment = Gtk.Template.Child()
    monitor_number_adjustment: Gtk.Adjustment = Gtk.Template.Child()
    top_position_radio: Gtk.CheckButton = Gtk.Template.Child()
    bottom_position_radio: Gtk.CheckButton = Gtk.Template.Child()
    left_position_radio: Gtk.CheckButton = Gtk.Template.Child()
    right_position_radio: Gtk.CheckButton = Gtk.Template.Child()
    autohide_switch: Gtk.Switch = Gtk.Template.Child()

    def __init__(self, panel: Panel, **kwargs):
        super().__init__(**kwargs)
        self.panel = panel
        self.panel_size_adjustment.set_value(panel.size)

        match self.panel.position:
            case Gtk.PositionType.TOP:
                self.top_position_radio.set_active(True)
            case Gtk.PositionType.BOTTOM:
                self.bottom_position_radio.set_active(True)
            case Gtk.PositionType.LEFT:
                self.left_position_radio.set_active(True)
            case Gtk.PositionType.RIGHT:
                self.right_position_radio.set_active(True)

        self.top_position_radio.panel_position_target = Gtk.PositionType.TOP
        self.bottom_position_radio.panel_position_target = Gtk.PositionType.BOTTOM
        self.left_position_radio.panel_position_target = Gtk.PositionType.LEFT
        self.right_position_radio.panel_position_target = Gtk.PositionType.RIGHT
        self.autohide_switch.set_active(self.panel.autohide)

    @Gtk.Template.Callback()
    def update_panel_size(self, adjustment: Gtk.Adjustment):
        if not self.get_root():
            return
        self.panel.set_size(int(adjustment.get_value()))

        self.panel.get_application().save_config()

    @Gtk.Template.Callback()
    def toggle_autohide(self, switch: Gtk.Switch, value: bool):
        if not self.get_root():
            return
        self.panel.set_autohide(value, self.panel.hide_time)

        self.panel.get_application().save_config()

    @Gtk.Template.Callback()
    def move_panel(self, button: Gtk.CheckButton):
        if not self.get_root():
            return
        if not button.get_active():
            return

        self.panel.set_position(button.panel_position_target)
        self.update_panel_size(self.panel_size_adjustment)

        # Make the applets aware of the changed orientation
        for area in (self.panel.left_area, self.panel.centre_area, self.panel.right_area):
            applet = area.get_first_child()
            while applet:
                applet.set_orientation(self.panel.get_orientation())
                applet.set_panel_position(self.panel.position)
                applet.queue_resize()
                applet = applet.get_next_sibling()

        self.panel.get_application().save_config()

    @Gtk.Template.Callback()
    def move_to_monitor(self, adjustment: Gtk.Adjustment):
        if not self.get_root():
            return
        app: PanoramaPanel = self.get_root().get_application()
        monitor = app.monitors[int(self.monitor_number_adjustment.get_value())]
        self.panel.unmap()
        self.panel.monitor_index = int(self.monitor_number_adjustment.get_value())
        Gtk4LayerShell.set_monitor(self.panel, monitor)
        self.panel.show()

        # Make the applets aware of the changed monitor
        for area in (self.panel.left_area, self.panel.centre_area, self.panel.right_area):
            applet = area.get_first_child()
            while applet:
                applet.output_changed()
                applet = applet.get_next_sibling()

        self.panel.get_application().save_config()


PANEL_POSITIONS_HUMAN = {
    Gtk.PositionType.TOP: "top",
    Gtk.PositionType.BOTTOM: "bottom",
    Gtk.PositionType.LEFT: "left",
    Gtk.PositionType.RIGHT: "right",
}


@Gtk.Template(filename=str(module_directory / "panel-manager.ui"))
class PanelManager(Gtk.Window):
    __gtype_name__ = "PanelManager"

    panel_editing_switch: Gtk.Switch = Gtk.Template.Child()
    panel_stack: Gtk.Stack = Gtk.Template.Child()
    current_panel: typing.Optional[Panel] = None

    def __init__(self, application: Gtk.Application, **kwargs):
        super().__init__(application=application, **kwargs)

        self.connect("close-request", lambda *args: self.destroy())

        action_group = Gio.SimpleActionGroup()

        self.next_panel_action = Gio.SimpleAction(name="next-panel")
        action_group.add_action(self.next_panel_action)
        self.next_panel_action.connect("activate", lambda *args: self.panel_stack.set_visible_child(self.panel_stack.get_visible_child().get_next_sibling()))

        self.previous_panel_action = Gio.SimpleAction(name="previous-panel")
        action_group.add_action(self.previous_panel_action)
        self.previous_panel_action.connect("activate", lambda *args: self.panel_stack.set_visible_child(self.panel_stack.get_visible_child().get_prev_sibling()))

        self.insert_action_group("win", action_group)
        self.panel_editing_switch.set_active(application.edit_mode)
        self.panel_editing_switch.connect("state-set", self.set_edit_mode)

        self.connect("close-request", lambda *args: self.unflash_old_panel())
        self.connect("close-request", lambda *args: self.destroy())

        app: PanoramaPanel = self.get_application()
        for panel in app.panels:
            configurator = PanelConfigurator(panel)
            self.panel_stack.add_child(configurator)
            configurator.monitor_number_adjustment.set_upper(len(app.monitors))

        self.panel_stack.set_visible_child(self.panel_stack.get_first_child())
        self.panel_stack.connect("notify::visible-child", self.set_visible_panel)
        self.panel_stack.notify("visible-child")

    def unflash_old_panel(self):
        if self.current_panel:
            for area in (self.current_panel.left_area, self.current_panel.centre_area, self.current_panel.right_area):
                area.unflash()

    def set_visible_panel(self, stack: Gtk.Stack, pspec: GObject.ParamSpec):
        self.unflash_old_panel()

        panel: Panel = stack.get_visible_child().panel

        self.current_panel = panel
        self.next_panel_action.set_enabled(stack.get_visible_child().get_next_sibling() is not None)
        self.previous_panel_action.set_enabled(stack.get_visible_child().get_prev_sibling() is not None)

        # Start an animation to show the user what panel is being edited
        for area in (panel.left_area, panel.centre_area, panel.right_area):
            area.flash()

    def set_edit_mode(self, switch, value):
        if isinstance(self.get_application(), PanoramaPanel):
            self.get_application().set_edit_mode(value)

    @Gtk.Template.Callback()
    def save_settings(self, *args):
        if isinstance(self.get_application(), PanoramaPanel):
            self.get_application().save_config()


class AppletChoice(Gtk.Box):
    def __init__(self, applet_class, **kwargs):
        super().__init__(**kwargs, orientation=Gtk.Orientation.VERTICAL)

        self.label = Gtk.Label(label=applet_class.name, halign=Gtk.Align.CENTER, xalign=0.5, wrap_mode=Pango.WrapMode.WORD)
        self.icon = Gtk.Image(gicon=applet_class.icon, icon_size=Gtk.IconSize.LARGE, halign=Gtk.Align.CENTER, hexpand=False)
        self.append(self.icon)
        self.append(self.label)
        self.AppletClass = applet_class

        self.drag_source = Gtk.DragSource(actions=Gdk.DragAction.COPY)
        self.add_controller(self.drag_source)
        self.drag_source.connect("prepare", self.provide_drag_data)
        self.drag_source.connect("drag-begin", self.drag_begin)

    def provide_drag_data(self, source: Gtk.DragSource, x: float, y: float):
        app = self.get_root().get_application()
        app.drags[id(self)] = self.AppletClass
        value = GObject.Value()
        value.init(GObject.TYPE_UINT64)
        value.set_uint64(id(self))
        return Gdk.ContentProvider.new_for_value(value)

    def drag_begin(self, source: Gtk.DragSource, drag: Gdk.Drag):
        paintable = Gtk.WidgetPaintable.new(self.icon)
        source.set_icon(paintable, 0, 0)


@Gtk.Template(filename=str(module_directory / "applet-listing.ui"))
class AppletListing(Gtk.Window):
    __gtype_name__ = "AppletListing"

    flowbox: Gtk.FlowBox = Gtk.Template.Child()

    def __init__(self, application: PanoramaPanel, **kwargs):
        super().__init__(application=application, **kwargs)

        self.connect("close-request", lambda *args: self.destroy())

        for class_name, applet in sorted(application.applets_by_name.items(), key=lambda x: x[0]):
            applet_widget = AppletChoice(applet)
            self.flowbox.append(applet_widget)

        self.drop_target = Gtk.DropTarget.new(GObject.TYPE_UINT64, Gdk.DragAction.MOVE)
        self.drop_target.set_gtypes([GObject.TYPE_UINT64])
        self.drop_target.connect("drop", self.drop_applet)
        self.add_controller(self.drop_target)

    def drop_applet(self, drop_target: Gtk.DropTarget, value: int, x: float, y: float):
        # Applet deletion
        applet = self.get_root().get_application().drags[value]

        if not isinstance(applet, panorama_panel.Applet):
            return False

        old_area: AppletArea = applet.get_parent()
        if old_area:
            old_area.remove(applet)

        del applet

        self.get_root().get_application().drags.pop(value)
        self.get_root().get_application().save_config()

        return True

