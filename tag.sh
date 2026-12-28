#!/bin/bash
# The same as "jvt", for running from a clone: creates .venv on the first start.
set -e
project_folder="$(cd "$(dirname "$0")" && pwd)"

if [[ ! -x "$project_folder/.venv/bin/jvt" ]]; then
  python3 -m venv "$project_folder/.venv"
  "$project_folder/.venv/bin/pip" install --quiet --editable "$project_folder"
fi

exec "$project_folder/.venv/bin/jvt" "$@"
