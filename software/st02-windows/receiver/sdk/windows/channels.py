"""Turn a LibreYuriTuner Receiver Service scan into a fresh TVTest x64 channel profile."""
import argparse
import csv
import ipaddress
from pathlib import Path
import shutil

NAME = "BonDriver_YuriTuner"


def decimal(s, low=1, high=65535):
    if not s.isascii() or not s.isdecimal() or not low <= int(s) <= high:
        raise ValueError(f"invalid channel number: {s!r}")
    return int(s)


def convert(scan):
    # One BonDriver channel per mux. The unmodified TS carries every service;
    # switching SID within the same mux is the player's job.
    muxes, services = {}, set()
    ch2 = [";#SPACE(0,LibreYuriTuner ISDB-S)"]
    table = ["if_hz\ttsid\tsid\tname"]
    with scan.open(encoding="utf-8-sig", newline="") as source:
        rows = csv.reader(source, delimiter="\t", quoting=csv.QUOTE_NONE, strict=True)
        if next(rows, []) != ["if_hz", "tsid", "sid", "name", "onid"]:
            raise ValueError("expected Receiver Service scan header: if_hz, tsid, sid, name, onid")
        for hz, ts, sid, name, network in rows:
            freq = decimal(hz, 70_000_000, 6_000_000_000)
            tsid, sid, onid = decimal(ts), decimal(sid), decimal(network)
            name = name.strip().replace(",", "，")
            if not name or len(name) > 128 or name.startswith(";") or any(ord(c) < 32 for c in name):
                raise ValueError(f"invalid service name: {name!r}")
            key = freq, tsid
            if key not in muxes:
                muxes[key] = (len(muxes), onid)
                table.append(f"{freq}\t{tsid}\t{sid}\t{name} / {freq} Hz [TS 0x{tsid:04X}]")
            idx, network_id = muxes[key]
            if onid != network_id or (key, sid) in services:
                raise ValueError(f"inconsistent network or duplicate service: {key} SID {sid}")
            services.add((key, sid))
            # The scanner does not infer a broadcaster's remote key; use mux order.
            ch2.append(f"{name},0,{idx},{idx+1},1,{sid},{onid},{tsid},1")
    if not muxes:
        raise ValueError("no services found; leave the previous channel profile intact")
    return table, ch2


def prepare(scan, dll, out, host="127.0.0.1", port=21520):
    host = ipaddress.IPv4Address(host)
    if not 1 <= port <= 65535 or not dll.is_file():
        raise ValueError("invalid port or missing BonDriver DLL")
    table, ch2 = convert(scan)
    out.mkdir(parents=True, exist_ok=False)
    (out / (NAME + ".tsv")).write_text("\n".join(table)+"\n", encoding="utf-8", newline="\n")
    (out / (NAME + ".ch2")).write_text("\n".join(ch2)+"\n", encoding="utf-16", newline="\r\n")
    (out / (NAME + ".ini")).write_text(f"[Receiver]\nHost={host}\nPort={port}\n", encoding="ascii")
    target = out / (NAME + ".dll")
    shutil.copyfile(dll, target)
    return target


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("scan", "dll", "out"):
        p.add_argument(arg, type=Path)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=21520)
    print(prepare(**vars(p.parse_args())))
