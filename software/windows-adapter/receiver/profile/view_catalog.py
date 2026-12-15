"""Stage the isolated Windows TVTest viewer from already received services."""
import argparse
import json
from pathlib import Path
import shutil
import unicodedata
import uuid

APP_FILES = ("TVTest.exe", "TVTest_Image.dll", "TVTestVideoDecoder.ax",
             "TVTest.style.ini", "B25.tvcas", "Plugins/CasProcessor.tvtp")
DATA_TAP = "Plugins/YuriData.tvtp"
AV_PROBE = "Plugins/LibreYuri_ViewerProbe.tvtp"

DRIVER = "BonDriver_YuriTuner"
HOST_PROFILE_FILES = (*APP_FILES, f"{DRIVER}.dll", f"{DRIVER}.ini", "TVTest-viewing.ini")

# CRC-valid SDT-actual and EIT-actual in the local BS-01/0x4012 recording.
# Used by TVTest's EPG key only; the saved scan's missing ONID stays unknown.
# See verify_bs_teleto_epg.py and CATALOG.md. Never infer by name, SID alone or IF.
CAPTURED_EPG_NETWORK = {(1_049_480_000, 0x4012, sid): 4 for sid in (171, 172, 173)}


def status_key(row):
    return row["if_hz"], row["tsid"], row["sid"]


def epg_network(row):
    onid = row.get("onid")
    return onid if onid is not None else CAPTURED_EPG_NETWORK.get(status_key(row), 0)


def is_nhk(row):
    name = unicodedata.normalize("NFKC", row["name"]).strip().upper()
    return (row["tsid"] == 0x40F1 and row["sid"] in (101, 102, 103)) or name == "NHK" or name.startswith(
        ("NHK ", "NHKBS", "NHK総合", "NHK教育", "NHKEテレ"))


def plan(request):
    if request.get("version") != 1 or type(request.get("allow_nhk")) is not bool:
        raise ValueError("Unknown viewer request version or NHK policy.")
    rows = request["channels"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 256:
        raise ValueError("A viewer needs 1–256 received services.")
    routes = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError("Invalid channel record.")
        hz, tsid, sid = status_key(row)
        onid, name = row.get("onid"), row.get("name")
        if not (type(hz) is int and 70_000_000 <= hz <= 6_000_000_000
                and type(tsid) is int and 1 <= tsid <= 65535
                and type(sid) is int and 1 <= sid <= 65535
                and (onid is None or type(onid) is int and 1 <= onid <= 65535)
                and isinstance(name, str)):
            raise ValueError("Invalid IF, TSID, SID, ONID, or channel name.")
        if status_key(row) in routes:
            raise ValueError("The same IF/TSID/SID occurs more than once.")
        if not request["allow_nhk"] and is_nhk(row):
            raise ValueError("NHK services need explicit opt-in.")
        clean = name.strip().replace(",", "，")
        if not clean or len(clean) > 128 or clean.startswith(";") or any(ord(c) < 32 for c in clean):
            clean = f"SID {sid}"
        routes[status_key(row)] = dict(row, index=index, name=clean)
    start = request["start"]
    if (not isinstance(start, list) or len(start) != 3 or any(type(x) is not int for x in start)
            or tuple(start) not in routes):
        raise ValueError("The requested start service is not in the viewer table.")
    return list(routes.values()), routes[tuple(start)]


def stage(rows, source, out, port=None):
    if port is not None and not 1<=port<=65535:
        raise ValueError("Invalid viewing relay")
    # Never write TVTest's original directory or any current player's files.
    if out.resolve() == source.resolve():
        raise ValueError("The catalogue viewer requires a separate profile.")
    tsv = ["if_hz\ttsid\tsid\tname"]
    ch2 = [";#SPACE(0,BS)"]
    for row in rows:
        i, hz, tsid, sid, name = (row[k] for k in ("index", "if_hz", "tsid", "sid", "name"))
        tsv.append(f"{hz}\t{tsid}\t{sid}\t{name}")
        # Tune uses index/SID; the EPG grid separately matches ONID/TSID/SID.
        ch2.append(f"{name},0,{i},{i+1},1,{sid},{epg_network(row)},{tsid},1")
    work = out.with_name(out.name + ".stage-" + uuid.uuid4().hex[:12])
    work.mkdir()
    initialized = False
    try:
        if not out.exists():
            (work / "Plugins").mkdir()
            for filename in HOST_PROFILE_FILES:
                shutil.copyfile(source / filename, work / filename)
            if (source / AV_PROBE).is_file():
                shutil.copyfile(source / AV_PROBE, work / AV_PROBE)
            if (source / DATA_TAP).is_file():
                shutil.copyfile(source / DATA_TAP, work / DATA_TAP)
            initialized = True
        elif any(not (out / name).is_file() for name in HOST_PROFILE_FILES):
            raise ValueError(f"The isolated TVTest profile is incomplete: {out}")
        (work / (DRIVER + ".tsv")).write_text("\n".join(tsv) + "\n", encoding="utf-8", newline="\n")
        (work / (DRIVER + ".ch2")).write_text("\n".join(ch2) + "\n", encoding="utf-16", newline="\r\n")
        suffixes = [".tsv", ".ch2"]
        if port is not None:
            (work / (DRIVER + ".ini")).write_bytes(f"[Receiver]\r\nHost=127.0.0.1\r\nPort={port}\r\n".encode("ascii"))
            suffixes.append(".ini")
        if initialized:
            work.rename(out)
        else:
            for suffix in suffixes:
                name = DRIVER + suffix
                (work / name).replace(out / name)
    finally:
        # Only remove this invocation's generated empty stage on success.
        if work.exists() and not any(work.iterdir()):
            work.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("request", "source", "out"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    rows, start = plan(json.loads(args.request.read_text(encoding="utf-8-sig")))
    stage(rows, args.source, args.out, args.port)
    print(json.dumps({"count": len(rows), "index": start["index"], "if_hz": start["if_hz"],
                      "tsid": start["tsid"], "sid": start["sid"]}))


if __name__ == "__main__":
    main()
