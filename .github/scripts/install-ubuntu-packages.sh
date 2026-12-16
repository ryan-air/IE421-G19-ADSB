#!/usr/bin/env bash
set -euo pipefail

# Keep the runner's Ubuntu mirrors and signing keys. These dependencies come
# from Ubuntu, so third-party feeds cannot block the refresh or installation.
ubuntu_sources=/etc/apt/sources.list.d/ubuntu.sources
if [[ ! -s "$ubuntu_sources" ]]; then
    echo "Expected Ubuntu 24.04 APT sources at $ubuntu_sources" >&2
    exit 1
fi

apt_options=(
    -o "Dir::Etc::sourcelist=$ubuntu_sources"
    -o Dir::Etc::sourceparts=-
)
sudo apt-get "${apt_options[@]}" -o APT::Update::Error-Mode=any update
sudo apt-get "${apt_options[@]}" install -y "$@"
