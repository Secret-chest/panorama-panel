"""
The MIT License (MIT)

Copyright (c) 2025 Scott Moreau <oreaus@gmail.com>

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
import locale
from pathlib import Path

import panorama_panel

import gi
gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Gdk, GLib, Gio

import asyncio
import pulsectl
import pulsectl_asyncio


module_directory = Path(__file__).resolve().parent

locale.bindtextdomain("panorama-panel-volume-control", module_directory / "locale")
_ = lambda x: locale.dgettext("panorama-panel-volume-control", x)


class Volume(panorama_panel.Applet):
    name = _("Volume")
    description = _("Output volume control applet")
    icon = Gio.ThemedIcon.new("audio-speakers")

    def __init__(self, orientation=Gtk.Orientation.HORIZONTAL, config=None, **kwargs):
        super().__init__(**kwargs)
        if config is None:
            config = {}
        self.popdown_after_manual = config.get("popdown_after_manual", 2000)
        self.percentage_reveal = config.get("percentage_reveal", 1000)
        self.percentage_animation_time = config.get("percentage_animation_time", 250)
        self.icon_size = config.get("icon_size", 24)
        self.scrolling_sign = config.get("scroll_direction", 1)
        self.volume_step = config.get("volume_step", 0.05)
        asyncio.create_task(self.main())

    async def main(self):
        self.menu_button = Gtk.MenuButton()
        self.pulse = pulsectl_asyncio.PulseAsync("panorama-panel-volume-manager")
        await self.pulse.connect()
        server_info = await self.pulse.server_info()
        self.default_sink = await self.pulse.get_sink_by_name(server_info.default_sink_name)
        self.current_volume = self.default_sink.volume.value_flat
        self.volume_adjustment = Gtk.Adjustment(value=0.5, lower=0.0, upper=1.0, step_increment=0.01, page_increment=0.1)
        self.volume_scale = Gtk.Scale.new(Gtk.Orientation.HORIZONTAL, self.volume_adjustment)
        self.volume_scale.set_hexpand(True)
        self.volume_scale.set_value(self.current_volume)
        self.volume_scale.set_size_request(200, -1)
        self.volume_scale_changed_handler = self.volume_scale.connect("value-changed", self.on_scale_changed)
        self.volume_popover = Gtk.Popover()
        self.volume_popover.set_child(self.volume_scale)
        self.menu_button.set_popover(self.volume_popover)
        panorama_panel.track_popover(self.volume_popover)
        self.menu_button.set_has_frame(False)
        self.button_content = Gtk.Box(orientation=self.get_orientation())
        self.icon = Gtk.Image(pixel_size=self.icon_size)
        self.button_content.append(self.icon)
        self.menu_button.set_child(self.button_content)
        scroll_controller = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.volume_popover.add_controller(scroll_controller)
        scroll_controller.connect("scroll", self.on_popover_scroll)
        scroll_controller = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.add_controller(scroll_controller)
        scroll_controller.connect("scroll", self.on_button_scroll)
        self.popdown_timeout = None
        self.conceal_timeout = None
        self.set_button_icon()
        gesture_click = Gtk.GestureClick()
        gesture_click.set_button(Gdk.BUTTON_MIDDLE)
        gesture_click.connect("released", self.on_middle_click_released)
        self.add_controller(gesture_click)
        self.append(self.menu_button)

        self.revealer = Gtk.Revealer(transition_duration=self.percentage_animation_time)
        self.button_content.append(self.revealer)

        if self.get_orientation() == Gtk.Orientation.HORIZONTAL:
            self.revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_RIGHT)
        elif self.get_orientation() == Gtk.Orientation.VERTICAL:
            self.revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)

        self.percentage_label = Gtk.Label()
        self.percentage_label.set_width_chars(5)
        self.update_text()
        self.revealer.set_child(self.percentage_label)

        self.volume_popover.connect("show", self.popover_shown)
        self.volume_popover.connect("closed", self.popover_hidden)

        if not self.percentage_reveal:
            self.revealer.set_reveal_child(True)

        loop = asyncio.get_event_loop()
        loop.create_task(self.listen())

    def popover_shown(self, *args):
        if self.percentage_reveal != -1:
            self.revealer.set_reveal_child(True)

    def popover_hidden(self, *args):
        if self.percentage_reveal:
            self.revealer.set_reveal_child(False)

    def set_panel_position(self, position: Gtk.PositionType):
        if not hasattr(self, "revealer"):
            return

        if position in {Gtk.PositionType.TOP, Gtk.PositionType.BOTTOM}:
            self.revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_RIGHT)
            self.button_content.set_orientation(Gtk.Orientation.HORIZONTAL)
        elif position in {Gtk.PositionType.LEFT, Gtk.PositionType.RIGHT}:
            self.revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
            self.button_content.set_orientation(Gtk.Orientation.VERTICAL)

    def on_middle_click_released(self, gesture, n_press, x, y):
        loop = asyncio.get_event_loop()
        loop.create_task(self.idle_on_middle_click_released())

    async def idle_on_middle_click_released(self):
        if self.default_sink.mute:
            await self.pulse.sink_mute(self.default_sink.index, False)
            self.default_sink.mute = False
        else:
            await self.pulse.sink_mute(self.default_sink.index, True)
            self.default_sink.mute = True
        self.set_button_icon()

    def set_button_icon(self):
        volume = self.current_volume
        threshold = 1 / 3
        if volume == 0.0 or self.default_sink.mute:
            self.icon.set_from_icon_name("audio-volume-muted-symbolic")
        elif volume < threshold:
            self.icon.set_from_icon_name("audio-volume-low-symbolic")
        elif volume < threshold * 2:
            self.icon.set_from_icon_name("audio-volume-medium-symbolic")
        else:
            self.icon.set_from_icon_name("audio-volume-high-symbolic")

    def on_button_scroll(self, controller, dx, dy):
        if dy:
            self.menu_button.popup()
        if dy * self.scrolling_sign > 0:
            new_volume = self.current_volume - self.volume_step
        elif dy * self.scrolling_sign < 0:
            new_volume = self.current_volume + self.volume_step
        else:
            new_volume = self.current_volume
        if new_volume < 0:
            new_volume = 0.0
        elif new_volume > 1:
            new_volume = 1.0
        if self.current_volume == new_volume:
            return Gdk.EVENT_STOP
        self.volume_scale.set_value(new_volume)
        self.current_volume = new_volume
        self.set_button_icon()
        return Gdk.EVENT_STOP

    def on_popover_scroll(self, controller, dx, dy):
        if dy * self.scrolling_sign > 0:
            new_volume = self.current_volume - self.volume_step
        elif dy * self.scrolling_sign < 0:
            new_volume = self.current_volume + self.volume_step
        else:
            new_volume = self.current_volume
        if new_volume < 0:
            new_volume = 0.0
        elif new_volume > 1:
            new_volume = 1.0
        if self.current_volume == new_volume:
            return Gdk.EVENT_STOP
        self.volume_scale.set_value(new_volume)
        self.current_volume = new_volume
        self.set_button_icon()

        if self.popdown_timeout is not None:
            GLib.source_remove(self.popdown_timeout)
        if self.popdown_after_manual:
            self.popdown_timeout = GLib.timeout_add(self.popdown_after_manual, self.close_scale_popover)
        return Gdk.EVENT_STOP

    async def idle_volume_update(self):
        new_volume = self.volume_scale.get_value()
        await self.pulse.volume_set_all_chans(self.default_sink, new_volume)
        self.current_volume = new_volume
        self.set_button_icon()

        if self.popdown_timeout is not None:
            GLib.source_remove(self.popdown_timeout)
        if self.popdown_after_manual:
            self.popdown_timeout = GLib.timeout_add(self.popdown_after_manual, self.close_scale_popover)
        return False

    def on_scale_changed(self, scale, *args):
        loop = asyncio.get_event_loop()
        loop.create_task(self.idle_volume_update())

    def update_text(self):
        self.percentage_label.set_text(f"{locale.format_string("%d", self.current_volume * 100)}%")

    async def idle_update_scale(self):
        server_info = await self.pulse.server_info()
        self.default_sink = await self.pulse.get_sink_by_name(server_info.default_sink_name)
        new_volume = self.default_sink.volume.value_flat
        if self.current_volume == new_volume:
            self.set_button_icon()
            return False
        self.current_volume = new_volume
        self.volume_scale.set_value(self.current_volume)
        self.set_button_icon()

        self.update_text()
        if self.percentage_reveal != -1:
            self.revealer.set_reveal_child(True)

        if self.conceal_timeout is not None:
            GLib.source_remove(self.conceal_timeout)
        if self.percentage_reveal > 0:
            self.conceal_timeout = GLib.timeout_add(self.percentage_reveal, self.conceal_percentage)
        return False

    def conceal_percentage(self):
        if not self.percentage_reveal:
            return

        if not self.volume_popover.get_visible():
            self.revealer.set_reveal_child(False)
        self.conceal_timeout = None

    def close_scale_popover(self):
        self.popdown_timeout = None
        self.menu_button.popdown()
        return False

    async def listen(self):
        async for event in self.pulse.subscribe_events("all"):
            if event.facility == pulsectl.PulseEventFacilityEnum.sink and \
                event.t == pulsectl.PulseEventTypeEnum.change:
                try:
                    sink = await self.pulse.sink_info(event.index)
                    loop = asyncio.get_event_loop()
                    loop.create_task(self.idle_update_scale())
                except pulsectl_asyncio.PulseOperationFailed:
                    print(_("Could not retrieve info for sink index {index}").format(index=event.index))

    def get_config(self):
        return {
            "percentage_reveal": self.percentage_reveal,
            "popdown_after_manual": self.popdown_after_manual,
            "percentage_animation_time": self.percentage_animation_time,
            "icon_size": self.icon_size,
            "scroll_direction": self.scrolling_sign,
            "volume_step": self.volume_step,
        }
