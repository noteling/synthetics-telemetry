#!/bin/sh
# One-time owner deploy step, from the telemetry checkout with the listener stopped.
set -eu
umask 077
if [ "$#" -lt 4 ]; then
    echo "usage: sh tools/bind-access.sh DATA TENANT VIEWER_ID HOME [HOME ...]" >&2
    exit 2
fi
data=$1 tenant=$2 viewer=$3
shift 3
py=${PYTHON:-python3}
"$py" -m telemetry --data "$data" access-bind "$tenant" "$viewer"
if ! "$py" -m tools.access_export --data "$data" "$tenant" "$@"; then
    echo "Export failed; clearing binding. Keep listener stopped until reviewed." >&2
    "$py" -m telemetry --data "$data" access-unbind
    exit 1
fi
echo "Check the printed ID and login before restarting the local portal."
