#!/bin/sh
# Keep all work inside the function so a truncated download cannot run it.
main() {
    set -eu
    repo=https://github.com/luuchorocha/qwen3-tts-studio.git
    dest=${QWEN_TTS_INSTALL_DIR:-"$HOME/.local/share/qwen3-tts-studio"}

    for arg in "$@"; do
        case "$arg" in
            --skip-models|--all-models) ;;
            -h|--help) echo "Usage: sh -s -- [--skip-models] [--all-models]"; return ;;
            *) echo "Unknown argument: $arg" >&2; exit 2 ;;
        esac
    done
    for cmd in git bash; do
        command -v "$cmd" >/dev/null || { echo "Missing required command: $cmd" >&2; exit 1; }
    done

    if [ -e "$dest" ] || [ -L "$dest" ]; then
        if [ ! -d "$dest/.git" ] || [ "$(git -C "$dest" config --get remote.origin.url)" != "$repo" ]; then
            echo "Refusing to overwrite $dest. Choose another QWEN_TTS_INSTALL_DIR." >&2
            exit 1
        fi
        echo "Reusing existing checkout at $dest"
    else
        git clone --depth 1 --branch main "$repo" "$dest"
    fi
    bash "$dest/scripts/install.sh" "$@"
    printf '\nStart Qwen3-TTS Studio with\n'
    bash -c 'printf "%q\n" "$1"' bash "$dest/start.sh"
}

main "$@" </dev/null
