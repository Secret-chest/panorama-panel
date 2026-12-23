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

__all__ = [
    "Box", "WindowState", "WindowModel", "WindowGroup",
    "WindowListForeignToplevelDelegate", "ensure_delegate"
]

import dataclasses
import sys
import typing

import gi

from gi.repository import GObject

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

T = typing.TypeVar("T")


def split_bytes_into_ints(array: bytes, size: int = 4) -> list[int]:
    if len(array) % size:
        raise ValueError(f"The byte string's length must be a multiple of {size}")

    values: list[int] = []
    for i in range(0, len(array), size):
        values.append(int.from_bytes(array[i : i+size], byteorder=sys.byteorder))

    return values


@dataclasses.dataclass
class Box(typing.Generic[T]):
    value: typing.Optional[T]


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

