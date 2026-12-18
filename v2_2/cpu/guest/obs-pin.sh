#!/bin/bash
# Flathub moved OBS stable to 33.x and retired some old objects. Keep the
# configured Flathub trust keys and install the exact app and platform commits.
set -euo pipefail
spec=$1
app=$(jq -r .app "$spec")
platform=$(jq -r .runtime "$spec")
flatpak install -y --noninteractive --system flathub "$platform"
original=$(flatpak remotes --system --columns=name,url | awk '$1=="flathub" {print $2}')
test -n "$original"
trap 'flatpak remote-modify --system --url="$original" flathub' EXIT
pin_flatpak() {
    local ref=$1 commit=$2 url
    for url in "$original" https://mirror.sjtu.edu.cn/flathub https://mirrors.ustc.edu.cn/flathub; do
        if [[ $(flatpak info --system --show-commit "$ref") == "$commit" ]]; then return 0; fi
        flatpak remote-modify --system --url="$url" flathub
        if flatpak update --no-deps -y --noninteractive --system --commit="$commit" "$ref" &&
            [[ $(flatpak info --system --show-commit "$ref") == "$commit" ]]; then return 0; fi
    done
    echo "No signed mirror supplied $ref at $commit" >&2
    return 1
}
pin_flatpak "$app//stable" "$(jq -r .app_commit "$spec")"
pin_flatpak "$platform" "$(jq -r .runtime_commit "$spec")"
