#!/usr/bin/env python3
"""
D-Bus app indicator/system tray for the Panorama panel.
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

from __future__ import annotations
import os
import traceback
import uuid
import locale
from pathlib import Path

import gi
from ctypes import CDLL
CDLL("libdbusmenu-glib.so")
gi.require_version("Dbusmenu", "0.4")

import panorama_panel
from gi.repository import Gtk, GLib, Gio, Gdk

from . import dbusmenu

module_directory = Path(__file__).resolve().parent
locale.bindtextdomain("panorama-indicator-applet", module_directory / "locale")
_ = lambda x: locale.dgettext("panorama-indicator-applet", x)


@Gtk.Template(filename=str(module_directory / "panorama-indicator-applet.ui"))
class IndicatorOptions(Gtk.Window):
    __gtype_name__ = "IndicatorOptions"
    icon_size_adjustment = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        self.connect("close-request", lambda *args: self.destroy())


class StatusNotifierService:
    """
    <node>
      <interface name="org.kde.StatusNotifierHost">
      </interface>
    </node>
    """

    def __init__(self, applet: IndicatorApplet):
        self.bus_id = None
        self.applet = applet
        self.xml = """
        <node>
          <interface name="org.kde.StatusNotifierHost">
          </interface>
        </node>
        """
        self.node_info = Gio.DBusNodeInfo.new_for_xml(self.xml)
        self.iface_info = self.node_info.interfaces[0]

    def export(self, connection: Gio.DBusConnection):
        self.bus_id = connection.register_object(
            "/StatusNotifierHost",
            self.iface_info,
            self.handle_method_call,
            None,
            None,
        )

    def unexport(self, connection: Gio.DBusConnection):
        connection.unregister_object(self.bus_id)

    def handle_method_call(self, conn, sender, obj_path, iface_name, method, params, invocation):
        # It has no methods
        invocation.return_value(None)


class StatusIcon(Gtk.MenuButton):
    def __init__(self, applet: IndicatorApplet, service: str):
        super().__init__(has_frame=False)
        self.applet = applet
        self.service = service
        self.icon = Gtk.Image(icon_name="image-missing", pixel_size=self.applet.icon_size)
        self.set_child(self.icon)
        self.popover_menu = Gtk.PopoverMenu(flags=Gtk.PopoverMenuFlags.NESTED, has_arrow=False, halign=Gtk.Align.START)
        self.set_popover(self.popover_menu)
        panorama_panel.track_popover(self.popover_menu)

        connection, _0, path = self.service.rpartition(":")
        self.menu = None

        try:
            self.proxy = Gio.DBusProxy.new_sync(
                self.applet.connection,
                Gio.DBusProxyFlags.NONE,
                None,
                connection,
                path,
                "org.kde.StatusNotifierItem",
                None
            )
            self.applet.item_id += 1
            icon_name = self.proxy.get_cached_property("IconName")
            if icon_name:
                icon_name = icon_name.unpack()
                self.icon.set_from_icon_name(icon_name)
            menu = self.proxy.get_cached_property("Menu")
            if menu:
                self.menu = dbusmenu.CanonicalMenuModel()
                self.menu.connect("menu_changed", lambda x: panorama_panel.add_icons_to_menu(self.popover_menu, Gtk.IconSize.NORMAL))
                self.menu.connect_dbus(connection, menu.get_string(), f"ac{self.applet.item_id}")
                self.insert_action_group(f"ac{self.applet.item_id}", self.menu.actions)
                self.popover_menu.set_menu_model(self.menu.menu)

            # TODO: NewTitle etc.
            self.applet.connection.signal_subscribe(
                connection,
                "org.kde.StatusNotifierItem",
                "NewIcon",
                path,
                None,
                Gio.DBusSignalFlags.NONE,
                self.on_icon_change,
            )
        except Exception as e:
            print(f"Could not get properties from {service}: {e}")
            traceback.print_exc()

    def on_icon_change(self, *args):
        icon_name = self.proxy.call_sync(
                "org.freedesktop.DBus.Properties.Get",
                GLib.Variant("(ss)", ("org.kde.StatusNotifierItem", "IconName")),
                Gio.DBusCallFlags.NONE,
                -1,
                None
        )
        if icon_name:
            self.icon.set_from_icon_name(icon_name.unpack()[0])


class IndicatorApplet(panorama_panel.Applet):
    name = _("Indicators")
    description = _("Show application status icons")
    icon = Gio.ThemedIcon.new("dialog-warning")

    def shutdown(self, app: Gtk.Application):
        super().shutdown(app)
        self.service.unexport(self.connection)

    def __init__(self, orientation=Gtk.Orientation.HORIZONTAL, config=None, **kwargs):
        super().__init__(orientation=orientation, config=config or {}, **kwargs)
        self.items = {}
        self.item_id = 0

        if config is None:
            config = {}

        self.icon_size = config.get("icon_size", 24)

        self.context_menu = self.make_context_menu()
        panorama_panel.track_popover(self.context_menu)

        right_click_controller = Gtk.GestureClick()
        right_click_controller.set_button(3)
        right_click_controller.connect("pressed", self.show_context_menu)

        self.add_controller(right_click_controller)

        action_group = Gio.SimpleActionGroup()
        options_action = Gio.SimpleAction.new("options", None)
        options_action.connect("activate", self.show_options)
        action_group.add_action(options_action)
        self.insert_action_group("applet", action_group)

        self.options_window = None

        self.connection = Gio.bus_get_sync(Gio.BusType.SESSION)

        # Make the host name unique
        self.bus_name = f"org.kde.StatusNotifierHost-{os.getpid()}-pan-{uuid.uuid4()}"

        self.service = StatusNotifierService(self)
        self.service.export(self.connection)
        Gio.bus_own_name(
            Gio.BusType.SESSION,
            self.bus_name,
            Gio.BusNameOwnerFlags.NONE,
            None,
            None,
            None,
        )

        try:
            self.watcher = Gio.DBusProxy.new_sync(
                self.connection,
                Gio.DBusProxyFlags.NONE,
                None,
                "org.kde.StatusNotifierWatcher",
                "/StatusNotifierWatcher",
                "org.kde.StatusNotifierWatcher",
                None,
            )
        except Exception as e:
            print("Could not connect to StatusNotifierWatcher:", e)
            self.watcher = None

        if self.watcher:
            try:
                self.watcher.call_sync(
                    "RegisterStatusNotifierHost",
                    GLib.Variant("(s)", (self.bus_name,)),
                    Gio.DBusCallFlags.NONE,
                    -1,
                    None,
                )
            except Exception as e:
                print("Failed to register host:", e)

            # Add the existing items
            existing_items = self.watcher.call_sync(
                    "org.freedesktop.DBus.Properties.Get",
                    GLib.Variant("(ss)", ("org.kde.StatusNotifierWatcher", "RegisteredStatusNotifierItems")),
                    Gio.DBusCallFlags.NONE,
                    -1,
                    None
            )
            for item in existing_items[0]:
                self.on_item_registered(item)

            # Watch for new items
            self.connection.signal_subscribe(
                None,
                "org.kde.StatusNotifierWatcher",
                "StatusNotifierItemRegistered",
                "/StatusNotifierWatcher",
                None,
                Gio.DBusSignalFlags.NONE,
                self.on_item_registered_signal,
            )
            # Watch for vanishing items
            self.connection.signal_subscribe(
                None,
                "org.kde.StatusNotifierWatcher",
                "StatusNotifierItemUnregistered",
                "/StatusNotifierWatcher",
                None,
                Gio.DBusSignalFlags.NONE,
                self.on_item_unregistered_signal,
            )
            # TODO: watch for things such as icon changes.

    def on_item_registered_signal(self, conn, sender_name, obj_path, iface_name, signal_name, params):
        (service,) = params.unpack()
        self.on_item_registered(service)

    def on_item_unregistered_signal(self, conn, sender_name, obj_path, iface_name, signal_name, params):
        (service,) = params.unpack()
        self.on_item_unregistered(service)

    def on_item_registered(self, service):
        icon = StatusIcon(self, service)
        self.append(icon)
        self.items[service] = icon

    def on_item_unregistered(self, service):
        if service in self.items:
            self.remove(self.items[service])
            del self.items[service]

    def make_context_menu(self):
        menu = Gio.Menu()
        menu.append(_("Indicator _options"), "applet.options")
        context_menu = Gtk.PopoverMenu(menu_model=menu, has_arrow=False, halign=Gtk.Align.START, flags=Gtk.PopoverMenuFlags.NESTED)
        context_menu.set_parent(self)
        return context_menu

    def show_context_menu(self, gesture, n_presses, x, y):
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1

        self.context_menu.set_pointing_to(rect)
        self.context_menu.popup()

    def show_options(self, _0=None, _1=None):
        if self.options_window is None:
            self.options_window = IndicatorOptions()
            self.options_window.icon_size_adjustment.set_value(self.icon_size)
            self.options_window.icon_size_adjustment.connect("value-changed", self.update_icon_size)

            def reset_window(*args):
                self.options_window = None

            self.options_window.connect("close-request", reset_window)
        self.options_window.present()

    def update_icon_size(self, adjustment, *args):
        self.icon_size = int(adjustment.get_value())
        item = self.get_first_child()
        while item is not None:
            if isinstance(item, StatusIcon):
                item.icon.set_pixel_size(self.icon_size)
            item = item.get_next_sibling()
        self.emit("config-changed")

    def get_config(self):
        return {
            "icon_size": self.icon_size,
        }
