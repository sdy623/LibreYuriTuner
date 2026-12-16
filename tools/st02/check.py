"""Check the ST-02 public tree; optionally exercise only the native loopback fixture."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
RELEASE = "v0.2.0-rc.1"
REQUIRED = (
    "AGENT.md", "docs/evidence/st02.json", "docs/explorer/index.html",
    "docs/explorer/map.js", "docs/explorer/viewer.js",
    "fpga/dfx-st-02/check_sources.py", "fpga/dfx-st-02/simulate.sh",
    "software/st02-service/smoke.sh", "software/st02-service/build.sh",
    "software/st02-service/board/stworker.py", "software/st02-service/daemon/receiver.cpp",
    "software/st02-windows/Build-Windows.ps1", "software/windows-adapter/libreyuridtv-b2.patch",
)
PASS = (
    "PASS ST-02 synthetic S/T to TS188, stop/drain", "PASS old TSF1",
    "PASS failed partial", "PASS Fix-01", "PASS contiguous ring", "PASS malformed TST2",
)


def run(command, markers):
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    lines = result.stdout.splitlines()
    if result.returncode or not all(any(line.startswith(m) for line in lines) for m in markers):
        print(result.stdout, result.stderr, file=sys.stderr)
        raise ValueError("test failed or PASS marker missing: " + command[1])
    return [line for line in lines if line.startswith("PASS ")]


def check(service):
    if sys.version_info < (3, 10):
        raise ValueError("Python 3.10+ required")
    for name in REQUIRED:
        path = ROOT / name
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError("missing or empty: " + name)
    with (ROOT / "docs/evidence/st02.json").open(encoding="utf-8") as stream:
        if json.load(stream)["release"] != RELEASE:
            raise ValueError("unexpected release")
    lines = run([sys.executable, "-B", "fpga/dfx-st-02/check_sources.py"],
                ["PASS ST-02 source manifests and slot ROM"])
    if service:
        if sys.platform != "linux":
            raise ValueError("use Linux or WSL for --service")
        for tool in ("bash", "g++", "python3", "mktemp"):
            if not shutil.which(tool):
                raise ValueError("missing tool: " + tool)
        lines += run(["bash", "software/st02-service/smoke.sh"], PASS)
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service", action="store_true", help="compile and test a synthetic local stream")
    parser.add_argument("--json", action="store_true", help="emit one JSON result to stdout")
    args = parser.parse_args()
    result = dict(release=RELEASE, stage="service" if args.service else "source",
                  hardware=False, board_installable=False, status="STOP")
    try:
        result["checks"] = check(args.service)
        result["status"] = "PASS"
    except (OSError, ValueError, KeyError, TypeError) as error:
        result["error"] = str(error)
    if args.json:
        print(json.dumps(result))
    else:
        for line in result.get("checks", []):
            print(line)
        print(result["status"], result["stage"], result.get("error", "offline only"))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
