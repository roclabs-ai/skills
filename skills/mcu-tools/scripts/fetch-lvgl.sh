#!/bin/sh
set -eu

. "$(dirname "$0")/project-root.sh"
ROOT_DIR=$MCU_PROJECT

LVGL_COMMIT=$(cat "$ROOT_DIR/third_party/lvgl.commit")
LVGL_DIR=${LVGL_DIR:-"$ROOT_DIR/third_party/lvgl"}

if [ -n "${LVGL_VERSION:-}" ]; then
    echo "LVGL_VERSION no longer selects a tag; update third_party/lvgl.commit instead." >&2
    exit 1
fi
case "$LVGL_COMMIT" in
    *[!0-9a-f]*|'') echo 'Invalid pinned LVGL commit' >&2; exit 1 ;;
esac
if [ "${#LVGL_COMMIT}" -ne 40 ]; then
    echo 'LVGL requires a full 40-character commit' >&2
    exit 1
fi

check_checkout() {
    actual=$(git -C "$1" rev-parse --verify HEAD)
    if [ "$actual" != "$LVGL_COMMIT" ]; then
        echo "LVGL commit mismatch: expected $LVGL_COMMIT, found $actual in $1" >&2
        return 1
    fi
    changes=$(git -C "$1" status --porcelain --untracked-files=normal)
    if [ ! -f "$1/lvgl.h" ] || [ -n "$changes" ]; then
        echo "LVGL checkout is incomplete or locally modified: $1; preserve those changes before preparing dependencies." >&2
        return 1
    fi
}

if [ -e "$LVGL_DIR" ] || [ -L "$LVGL_DIR" ]; then
    check_checkout "$LVGL_DIR"
    echo "Using verified LVGL commit $LVGL_COMMIT"
    exit 0
fi

mkdir -p "$(dirname "$LVGL_DIR")"
temporary=$(mktemp -d "$(dirname "$LVGL_DIR")/.lvgl-fetch.XXXXXX")
trap 'rm -rf "$temporary"' EXIT
trap 'exit 1' HUP INT TERM
git init -q "$temporary"
git -C "$temporary" remote add origin https://github.com/lvgl/lvgl.git
git -C "$temporary" fetch --depth 1 origin "$LVGL_COMMIT"
git -C "$temporary" checkout --detach -q FETCH_HEAD
check_checkout "$temporary"
if [ -e "$LVGL_DIR" ] || [ -L "$LVGL_DIR" ]; then
    echo "LVGL destination appeared while fetching: $LVGL_DIR; leaving it unchanged." >&2
    exit 1
fi
mv "$temporary" "$LVGL_DIR"
echo "Fetched verified LVGL commit $LVGL_COMMIT"
