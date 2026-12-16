# Keep the project-local link when resolving the checkout. An alias to an
# embedded copy can also be called from outside the checkout.
SCRIPT_DIR=$(CDPATH='' cd -L "$(dirname "$0")" && pwd -L)
case "$SCRIPT_DIR" in
    */.agents/skills/mcu-tools/scripts) ;;
    *) SCRIPT_DIR=$(CDPATH='' cd "$SCRIPT_DIR" && pwd -P) ;;
esac
case "$SCRIPT_DIR" in
    */.agents/skills/mcu-tools/scripts)
        MCU_PROJECT=$(CDPATH='' cd -L "$SCRIPT_DIR/../../../.." && pwd -P) ;;
    *)
        echo 'Run via .agents/skills/mcu-tools/scripts/ in the MCU checkout.' >&2
        exit 2 ;;
esac

# A user-wide link is for discovery only, never a deployment target.
if [ ! -f "$MCU_PROJECT/Makefile" ] || [ ! -f "$MCU_PROJECT/config/product-profile.json" ]; then
    # Only the container launcher is also shipped in the standalone relink kit.
    if [ "${0##*/}" != run-tina-container.sh ] || [ ! -f "$MCU_PROJECT/verify-relink.sh" ]; then
        echo 'Missing MCU project markers. Use the project-local skill entry.' >&2
        exit 2
    fi
fi
