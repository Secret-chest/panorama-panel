"""
Weather applet for the Panorama panel.

Requires some script such as https://github.com/WayfireWM/wf-shell/blob/wf-panel-weather-widget/data/weather-fetch.py.

Copyright 2026, roundabout-host.com <vlad@roundabout-host.com>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""
import json
import os
import locale
from pathlib import Path
import enum
import panorama_panel

import gi
gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, GLib, Gio, Gdk


module_directory = Path(__file__).resolve().parent

locale.bindtextdomain("panorama-panel-weather", module_directory / "locale")
_ = lambda x: locale.dgettext("panorama-panel-weather", x)


weather_location = Path(os.environ.get("XDG_DATA_HOME") or "~/.local/share").expanduser() / "owf"


custom_css = """
.panorama-panel-weather-temperature {
    font-weight: 700;
}
"""

css_provider = Gtk.CssProvider()
css_provider.load_from_data(custom_css)
Gtk.StyleContext.add_provider_for_display(
    Gdk.Display.get_default(),
    css_provider,
    100
)


class IconPosition(enum.Enum):
    FIRST = "first"
    LAST = "last"


class SimpleWeatherApplet(panorama_panel.Applet):
    name = _("Weather")
    description = _("Read the current weather conditions (requires script such as https://github.com/WayfireWM/wf-shell/blob/wf-panel-weather-widget/data/weather-fetch.py)")
    icon = Gio.ThemedIcon.new("weather-overcast")

    def __init__(self, orientation=Gtk.Orientation.HORIZONTAL, config=None, **kwargs):
        super().__init__(orientation=orientation, spacing=4, margin_start=4, margin_end=4, config=config, **kwargs)
        if config is None:
            config = {}
        self.icon = Gtk.Image(pixel_size=config.get("icon_size", 24))
        self.icon_position = IconPosition(config.get("icon_position", "last"))
        self.label = Gtk.Label()
        self.label.add_css_class("panorama-panel-weather-temperature")
        self.append(self.label)
        if self.icon_position == IconPosition.LAST:
            self.append(self.icon)
        else:
            self.prepend(self.icon)

        if not weather_location.exists():
            dialog = Gtk.AlertDialog(message=_("Do you have the weather updater script?"))
            return

        self.update_weather_data()

        self.file_monitor = Gio.File.new_for_path(str(weather_location / "data" / "data.json")).monitor_file(Gio.FileMonitorFlags.NONE)
        self.file_monitor.connect("changed", self.update_weather_data)

    def update_weather_data(self, *args):
        with open(weather_location / "data" / "data.json") as f:
            data = json.load(f)
            self.label.set_text(data["temp"])
            self.icon.set_from_file(data["icon"])

    def get_config(self):
        return {
            "icon_size": self.icon.get_pixel_size(),
            "icon_position": self.icon_position.value
        }
