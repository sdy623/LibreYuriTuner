#!/usr/bin/env bash
# Native Linux/WSL only; temporary build and a loopback-only mock.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")" && pwd)"
out="$(mktemp -d)"
trap 'rm -f -- "$out/yuritunerd"; rmdir -- "$out"' EXIT
bash "$here/build.sh" "$out/yuritunerd"
python3 -IB "$here/tests/test_transport.py" "$out/yuritunerd"
python3 -IB "$here/tests/test_safety.py"
