#!/bin/bash
# Double-click this file in Finder to start TrackKit.
# The first run sets things up (about a minute); afterwards it starts instantly.
# It uses a Python version that all of TrackKit's libraries support (3.10 - 3.14).
cd "$(dirname "$0")" || exit 1

OKVER='import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,14) else 1)'
PY=""
for c in python3.13 python3.12 python3.14 python3.11 python3.10 python3 \
         /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 /opt/homebrew/bin/python3.13 /usr/local/bin/python3.13; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c "$OKVER" >/dev/null 2>&1; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  have=$(python3 -c 'import sys; print(sys.version.split()[0])' 2>/dev/null)
  echo "TrackKit needs Python 3.10 - 3.14${have:+ (you have $have, which is too new or too old for some of its libraries)}."
  echo "Install Python 3.13 from https://www.python.org/downloads/ (your other Python can stay) and start again."
  read -r -p "Press Enter to close..."
  exit 1
fi

# If this folder is a copy of a git repository, fetch the latest version first
if [ -d .git ] && command -v git >/dev/null 2>&1; then
  GIT_TERMINAL_PROMPT=0 git pull --ff-only --quiet 2>/dev/null && echo "TrackKit is up to date."
fi

# an environment made with an unsuitable Python is made again
if [ -x ".venv/bin/python" ] && ! ./.venv/bin/python -c "$OKVER" >/dev/null 2>&1; then
  echo "Setting TrackKit up again with $("$PY" -c 'import sys; print(sys.version.split()[0])')..."
  rm -rf .venv
fi
if [ ! -x ".venv/bin/python" ]; then
  echo "First start: setting up TrackKit..."
  "$PY" -m venv .venv || { read -r -p "Setup failed. Press Enter to close..."; exit 1; }
fi
# (re)install the libraries when requirements.txt is new or changed
if ! cmp -s requirements.txt .venv/requirements.installed; then
  ./.venv/bin/python -m pip install --quiet --upgrade pip
  if ! ./.venv/bin/python -m pip install --quiet --prefer-binary -r requirements.txt; then
    echo "Some libraries could not be installed - installing the essential ones so TrackKit can start..."
    grep -viE '^(h5py|pynwb|ndx-pose)' requirements.txt > /tmp/trackkit-core.txt
    ./.venv/bin/python -m pip install --quiet --prefer-binary -r /tmp/trackkit-core.txt || { read -r -p "Setup failed. Press Enter to close..."; exit 1; }
    echo "TrackKit starts, but .h5 / .nwb files can't be opened until those libraries are installed."
  fi
  cp requirements.txt .venv/requirements.installed
fi

./.venv/bin/python app.py "$@"
