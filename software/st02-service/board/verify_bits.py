"""Verify only the uncompressed 7-series ST-02 per-frame-CRC format."""
from array import array
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys

SHELL = "xc7z020clg400-2/dfx-st-02-tsf2"
MODES = {"s": 1, "t": 2, "loop": 3}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def shift(value, count):
    for _ in range(count):
        value = (value >> 1) ^ (0x82f63b78 if value & 1 else 0)
    return value


# Xilinx 7-series configuration CRC: LSB first, data then five register bits.
BYTE = [shift(i, 8) for i in range(256)]
ADDR = [shift(i, 5) for i in range(32)]


def update(crc, reg, word):
    x = crc ^ word
    for _ in range(4):
        x = (x >> 8) ^ BYTE[x & 255]
    return (x >> 5) ^ ADDR[(x ^ reg) & 31]


def decode(data, partial):
    offset = data.index(b"\xaa\x99\x55\x66") - 48
    fields = data[:offset]
    require(fields[-5:-4] == b"e" and int.from_bytes(fields[-4:], "big") == len(data)-offset,
            "BIT length or preamble")
    require(b"7z020clg400\0" in fields and b"COMPRESS=FALSE" in fields and
            (b"PARTIAL=TRUE" in fields) == partial, "part or full/partial mismatch")
    payload = data[offset:]
    require(payload[:48] == b"\xff"*32 + bytes.fromhex("000000bb11220044") + b"\xff"*8,
            "configuration header")
    words = struct.unpack(f">{len(payload)//4}I", payload)
    frames, commands, ids = [], [], []
    index, crc, checks = 13, 0, 0
    while index < len(words):
        header = words[index]
        index += 1
        if header == 0x20000000:
            continue
        require(header >> 27 == 6 and not header & 0x1800, "expected type-1 write")
        count, reg = header & 2047, (header >> 13) & 16383
        require(reg < 32 and index+count <= len(words), "invalid packet")
        values = words[index:index+count]
        index += count
        if reg == 2:
            require(count == 101 and words[index] == 0x30002001 and
                    words[index+2] == 0x30000001, "missing per-frame FAR/CRC")
            frames.append((words[index+1], struct.pack(">101I", *values)))
        else:
            require(count == 1, "unexpected register length")
        if reg == 4:
            commands.extend(values)
        if reg == 12:
            ids.extend(values)
        if reg == 0:
            require(crc == values[0], f"bad CRC at word {index}: {crc:08x} vs {values[0]:08x}")
            checks += 1
            crc = 0
        elif reg == 4 and values[0] == 7:
            crc = 0
        else:
            for word in values:
                crc = update(crc, reg, word)
    require(ids == [0x03727093] and commands[-1:] == [13] and
            checks >= len(frames) and len(frames) == (9049 if partial else 10002),
            "unexpected device, frame count or DESYNC")
    return payload, frames, checks


def unique(frames):
    result = {}
    for addr, data in frames:
        if addr in result:
            require(data == bytes(404), "unexpected repeated frame")
        else:
            result[addr] = data
    return result


def match_bin(payload, fw):
    swapped = array("I", payload)
    require(swapped.itemsize == 4, "32-bit words required")
    swapped.byteswap()
    expected = swapped.tobytes() + bytes.fromhex("00000020") * ((-len(swapped)) % 8)
    require(fw == expected, "Bootgen data differs from BIT or NOP alignment")


def verify(job):
    require((job/"vivado.ok").is_file(), "incomplete bitgen")
    require("DFX ST-02 TSF2" in (job/"vivado.ok").read_text(), "wrong build family")
    require("12'h420: s_axi_rdata<=32'h54534632;" in
            (job/"source/static/isdb_pynq.v").read_text(), "missing TSF2 ABI")
    log = (job/"bits.log").read_text()
    require(log.count("Bitgen Completed Successfully") == 6 and
            not any(s.startswith(("ERROR:", "CRITICAL WARNING:")) for s in log.splitlines()),
            "bitgen errors")
    for pair in ("s_loop", "s_t", "loop_t"):
        a, b = pair.split("_")
        report = (job/f"{pair}_verify.rpt").read_text()
        require(f"PR_VERIFY: check points {a}_route.dcp and {b}_route.dcp are compatible" in report,
                f"missing compatibility: {pair}")
    result = dict(shell=SHELL, images={}, checks={}, hardware=False)
    parent, trace = None, None
    for mode in MODES:
        for role in ("full", "partial"):
            stem = f"{mode}_{role}.bit"
            payload, frames, checks = decode((job/stem).read_bytes(), role == "partial")
            result["checks"][stem] = dict(crcs=checks, frames=len(frames))
            if role == "full":
                full = unique(frames)
                if mode != "s":
                    continue  # control data only
            else:
                # ST-02 RAR includes a mask sequence then two sweeps. Compare
                # the final payload of every non-padding frame with its full image.
                require(all(a >> 23 == 2 for a, _ in frames[:225]), "mask group")
                first, final = frames[225:4637], frames[4637:]
                require([a for a, _ in first] == [a for a, _ in final], "frame sequence")
                region = unique(final)
                require(len(region) == 4402 and all(full.get(a) == d for a, d in region.items()),
                        "partial payload not matched to its own full configuration")
                addresses = [a for a, _ in frames]
                if parent is None:
                    parent, trace = full, addresses
                require(trace == addresses and full.keys() == parent.keys(), "different region or device")
                changed = {a for a in full if full[a] != parent[a]}
                require(changed <= region.keys() and bool(changed) == (mode != "s"),
                        "static frame changed or RM substitution missing")
                result["checks"][stem].update(matched=len(region), changed_vs_s=len(changed))
            fw = (job/(stem+".bin")).read_bytes()
            match_bin(payload, fw)
            result["images"][stem+".bin"] = dict(bytes=len(fw), sha256=sha256(fw).hexdigest())
    return result


if __name__ == "__main__":
    job = Path(sys.argv[1])
    report = verify(job)
    with (job/"verified.json").open("x", encoding="utf8") as f:
        json.dump(report, f, indent=2)
    print(json.dumps(report["checks"], indent=2))
