#!/bin/sh
# The tests, with the Python Cubi runs the plugin with (/usr/bin/python3, the system's): isolated
# (-I), so nothing from the user's site-packages or PYTHON* variables can make them pass.
set -eu
cd "$(dirname "$0")/.."
/usr/bin/python3 --version
/usr/bin/python3 -I -m unittest discover -s tests -t .
