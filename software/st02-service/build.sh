#!/usr/bin/env bash
# Build the Linux daemon only. No firmware, systemd, privileged IO or network traffic.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")" && pwd)"
tree="$(cd -- "$here/../.." && pwd)"
out=${1:?usage: bash software/st02-service/build.sh NEW_OUTPUT_FILE}
if [[ -e "$out" || -L "$out" ]]; then
    echo "Output already exists: $out" >&2
    exit 2
fi
"${CXX:-g++}" -std=c++17 -O2 -Wall -Wextra -Wpedantic \
    -Wno-psabi -Werror -I "$tree/tools/isdbs-b2/service" \
    "$here/daemon/receiver.cpp" -o "$out"
