"""Stage the isolated Windows TVTest viewer from already received services."""
import argparse
import json
from pathlib import Path
import shutil
import unicodedata
import uuid

APP_FILES = ("TVTest.exe", "TVTest_Image.dll", "TVTestVideoDecoder.ax",
             "TVTest.style.ini")
DATA_TAP = "Plugins/YuriData.tvtp"
AV_PROBE = "Plugins/LibreYuri_ViewerProbe.tvtp"

DRIVER = "BonDriver_YuriTuner"
HOST_PROFILE_FILES = (*APP_FILES, f"{DRIVER}.dll", f"{DRIVER}.ini", "TVTest-viewing.ini")
CAS_FILES = ("B25.tvcas", "Plugins/CasProcessor.tvtp")


def status_key(row):
    return row["if_hz"], row["tsid"], row["sid"]


def epg_network(row):
    onid = row.get("onid")
    return onid if onid is not None else 0


def is_nhk(row):
    name = unicodedata.normalize("NFKC", row["name"]).strip().upper()
    return ((row.get("standard") != "ISDB-T" and row["tsid"] == 0x40F1 and row["sid"] in (101, 102, 103))
            or (row.get("standard") == "ISDB-T" and row["tsid"] == 0x7FE0 and row["sid"] in (1024, 1025))) or name == "NHK" or name.startswith(
        ("NHK ", "NHKBS", "NHK総合", "NHK教育", "NHKEテレ"))


def plan(request):
    version = request.get("version")
    if version not in (1, 2) or type(request.get("allow_nhk")) is not bool:
        raise ValueError("Unknown viewer request version or NHK policy.")
    rows = request["channels"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= (512 if version == 2 else 256):
        raise ValueError("No channels or too many channels for this viewer.")
    routes = {}
    indices = [0, 0]
    for row in rows:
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
        standard = row.get("standard", "ISDB-S")
        if standard not in ("ISDB-S", "ISDB-T") or version == 1 and standard != "ISDB-S":
            raise ValueError("Invalid delivery standard.")
        remote = row.get("remote_no")
        if (remote is not None and (type(remote) is not int or not 0 <= remote <= 255)
                or row.get("enabled", True) is not True):
            raise ValueError("Invalid remote key or disabled service in the viewer request.")
        space = 1 if standard == "ISDB-T" else 0
        if indices[space] >= 256:
            raise ValueError("The viewer supports at most 256 services per tuning space.")
        key = (standard, *status_key(row))
        if key in routes:
            raise ValueError("The same IF/TSID/SID occurs more than once.")
        if not request["allow_nhk"] and is_nhk(row):
            raise ValueError("NHK services need explicit opt-in.")
        clean = name.strip().replace(",", "，")
        if not clean or len(clean) > 128 or clean.startswith(";") or any(ord(c) < 32 for c in clean):
            clean = f"SID {sid}"
        routes[key] = dict(row, index=indices[space], space=space, standard=standard, name=clean)
        indices[space] += 1
    start = request["start"]
    if version == 1 and isinstance(start, list):
        start = ["ISDB-S", *start]
    if (not isinstance(start, list) or len(start) != 4 or type(start[0]) is not str
            or any(type(x) is not int for x in start[1:]) or tuple(start) not in routes):
        raise ValueError("The requested start service is not in the viewer table.")
    return list(routes.values()), routes[tuple(start)]


def stage(rows, source, out, port=None):
    if port is not None and not 1<=port<=65535:
        raise ValueError("Invalid viewing relay")
    # Never write TVTest's original directory or any current player's files.
    if out.resolve() == source.resolve():
        raise ValueError("The catalogue viewer requires a separate profile.")
    dual = any(row["space"] == 1 for row in rows)
    tsv = ["standard\thz\ttsid\tsid\tname" if dual else "if_hz\ttsid\tsid\tname"]
    ch2 = []
    for space in range(1 + dual):
        ch2.append(";#SPACE(0,BS)" if space == 0 else ";#SPACE(1,ISDB-T)")
        for row in rows:
            if row["space"] != space:
                continue
            i, hz, tsid, sid, name = (row[k] for k in ("index", "if_hz", "tsid", "sid", "name"))
            payload = f"{hz}\t{tsid}\t{sid}\t{name}"
            tsv.append(row["standard"] + "\t" + payload if dual else payload)
            # Tune uses space/index/SID; EPG still uses ONID/TSID/SID.
            remote = row.get("remote_no") if space == 1 else None
            ch2.append(f"{name},{space},{i},{i+1 if remote is None else remote},1,{sid},{epg_network(row)},{tsid},1")
    work = out.with_name(out.name + ".stage-" + uuid.uuid4().hex[:12])
    work.mkdir()
    initialized = False
    try:
        cas = tuple(name for name in CAS_FILES if (source / name).is_file())
        if cas and cas != CAS_FILES:
            raise ValueError("Incomplete conditional access profile")
        files = (*HOST_PROFILE_FILES, *cas)
        if not out.exists():
            (work / "Plugins").mkdir()
            for filename in files:
                shutil.copyfile(source / filename, work / filename)
            if (source / AV_PROBE).is_file():
                shutil.copyfile(source / AV_PROBE, work / AV_PROBE)
            if (source / DATA_TAP).is_file():
                shutil.copyfile(source / DATA_TAP, work / DATA_TAP)
            for name in ("LogoData", "LogoData.ini", "EpgData"):
                if (source / name).is_file():
                    shutil.copyfile(source / name, work / name)
            initialized = True
        elif any(not (out / name).is_file() for name in files):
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
    print(json.dumps({"count": len(rows), "index": start["index"], "space": start["space"], "standard": start["standard"], "if_hz": start["if_hz"],
                      "tsid": start["tsid"], "sid": start["sid"]}))


if __name__ == "__main__":
    main()
