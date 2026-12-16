#!/usr/bin/env bash
set -euo pipefail

resolve_dir() {
    local candidate="${1/#\~/$HOME}"
    if [ -d "$candidate/Helioform Data Room" ]; then
        cd "$candidate/Helioform Data Room" && pwd
        return 0
    fi
    if [ -d "$candidate" ]; then
        cd "$candidate" && pwd
        return 0
    fi
    return 1
}

if [ -n "${DATA_ROOM_DIR:-}" ]; then
    if resolved="$(resolve_dir "$DATA_ROOM_DIR")"; then
        printf '%s\n' "$resolved"
        exit 0
    fi
    echo "DATA_ROOM_DIR does not exist: $DATA_ROOM_DIR" >&2
    exit 1
fi

if [ -t 0 ]; then
    printf 'Enter path to the data room folder: ' >&2
    IFS= read -r input_path
    if [ -n "$input_path" ] && resolved="$(resolve_dir "$input_path")"; then
        printf '%s\n' "$resolved"
        exit 0
    fi
    echo "Folder not found: ${input_path:-<empty>}" >&2
    exit 1
fi

echo "Set DATA_ROOM_DIR=/path/to/data-room" >&2
exit 1
