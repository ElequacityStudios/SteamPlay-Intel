#!/bin/bash
set -e
here="$(cd "$(dirname "$0")" && pwd -P)"
exec "$here/python/bin/python3" -B "$here/run.py" "$@"
