#!/usr/bin/env bash
set -euo pipefail

clean_path() {
    local p="$1"
    # Trim leading and trailing whitespace (e.g. macOS Terminal drag-and-drop)
    p="${p#"${p%%[![:space:]]*}"}"
    p="${p%"${p##*[![:space:]]}"}"
    # Strip matching surrounding single or double quotes
    case "$p" in
        \"*\") p="${p#\"}"; p="${p%\"}" ;;
        \'*\') p="${p#\'}"; p="${p%\'}" ;;
    esac
    # Expand leading tilde (POSIX / Bash 3.2 compatible)
    case "$p" in
        "~") p="$HOME" ;;
        "~/"*) p="$HOME/${p#??}" ;;
    esac
    printf '%s' "$p"
}

resolve_candidate() {
    local candidate="$1"
    if [ -d "$candidate/Helioform Data Room" ]; then
        (cd "$candidate/Helioform Data Room" && pwd -P)
        return 0
    fi
    if [ -d "$candidate" ]; then
        (cd "$candidate" && pwd -P)
        return 0
    fi
    return 1
}

resolve_dir() {
    local candidate
    candidate="$(clean_path "$1")"
    if resolve_candidate "$candidate"; then
        return 0
    fi
    # Handle backslash-escaped paths pasted from macOS Terminal drag-and-drop
    local unescaped
    unescaped="$(printf '%s' "$candidate" | sed 's/\\\(.\)/\1/g')"
    if [ "$unescaped" != "$candidate" ] && resolve_candidate "$unescaped"; then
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
