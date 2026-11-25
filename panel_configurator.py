from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from main import Panel, PanoramaPanel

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
