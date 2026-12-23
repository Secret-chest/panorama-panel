#!/bin/bash
set -e

shopt -s nullglob

mkdir -p po
touch po/messages.pot po/ui.pot

set +e
xgettext --language=Python -o po/messages.pot -- *.py
xgettext --language=Glade -o po/ui.pot -- *.ui
set -e

msgcat po/messages po/ui.pot -o po/messages.pot
rm po/ui.pot
