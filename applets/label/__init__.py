"""
Label applet for the Panorama panel.
Copyright 2026, <vlad@pan.gl>

The main purpose of this file is a demo, as such, this file,
and no other files unless otherwise stated, is subject to the
following licence notice:

Usage of the works is permitted provided that this instrument is
retained with the works, so that any entity that uses the works is
notified of this instrument.

DISCLAIMER: THE WORKS ARE WITHOUT WARRANTY.
"""

import locale
import panorama_panel
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")

from gi.repository import Gtk


module_directory = Path(__file__).resolve().parent
locale.bindtextdomain("panorama-panel-label", module_directory / "locale")
_ = lambda x: locale.dgettext("panorama-panel-label", x)


class LabelApplet(panorama_panel.Applet):
    name = _("Label")
    description = _("Show a text")

    def __init__(self, orientation=Gtk.Orientation.HORIZONTAL, config=None, **kwargs):
        super().__init__(orientation=orientation, config=config, **kwargs)
        if config is None:
            config = {}
        self.label = Gtk.Label()
        self.label.set_text(config.get("text", _("Label")))
        self.append(self.label)

    def get_config(self):
        return {"text": self.label.get_text()}
