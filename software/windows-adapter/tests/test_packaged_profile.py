"""Verify the staged EPG/TVTest routing and launcher imports without TVTest or RF."""
import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("portable", type=Path)
    args = parser.parse_args()
    receiver = args.portable.resolve() / "receiver"
    viewer_path = receiver / "profile/view_catalog.py"
    scanner = receiver / "scanner/channel_scan.py"
    spec = importlib.util.spec_from_file_location("viewer", viewer_path)
    viewer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(viewer)
    result = subprocess.run([sys.executable, "-X", "utf8", "-B", str(scanner), "--help"],
                            capture_output=True, encoding="utf-8", check=True)
    assert "usage:" in result.stdout

    rows = [{"if_hz": 1049480000, "tsid": 0x4012, "sid": 171, "name": "BS fixture", "onid": None},
            {"if_hz": 1049480000, "tsid": 0x4012, "sid": 172, "name": "Identified", "onid": 5},
            {"if_hz": 1087840000, "tsid": 0x4012, "sid": 173, "name": "Other IF", "onid": None}]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / "player-source"
        dest = root / "player-catalogue"
        for name in viewer.HOST_PROFILE_FILES:
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("Placeholder; not a player binary.", encoding="utf-8")
        request = root / "request.json"
        request.write_text(json.dumps({"version": 1, "allow_nhk": False, "channels": rows,
                                       "start": [1049480000, 0x4012, 171]}), encoding="utf-8")
        player = subprocess.run([sys.executable, "-B", str(viewer_path), str(request), str(source), str(dest)],
                                capture_output=True, text=True, check=True)
        meta = json.loads(player.stdout)
        assert (meta["count"], meta["index"], meta["sid"]) == (3, 0, 171)
        assert not (dest / viewer.AV_PROBE).exists()
        profile_lines = (dest / "BonDriver_YuriTuner.ch2").read_text(encoding="utf-16").splitlines()
        assert [tuple(row.split(",")[5:8]) for row in profile_lines[1:]] == [
            ("171", "4", "16402"), ("172", "5", "16402"), ("173", "0", "16402")]
        assert not (source / "BonDriver_YuriTuner.ch2").exists()
        assert rows[0]["onid"] is None
    print("PASS installed scanner imports, isolated TVTest catalogue, exact BS Teleto EPG key, explicit ONID precedence, optional A/V probe")


if __name__ == "__main__":
    main()
