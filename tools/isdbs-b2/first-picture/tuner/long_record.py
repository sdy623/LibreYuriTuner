"""Record a single ISDB-S mux, drain DDR, then select and audit a service."""
import argparse
from collections import Counter, deque
import importlib
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import time

APP = "/home/xilinx/jupyter_notebooks/LibreYuriDTV/ISDB-S"
DRIVER = "/opt/libreyuridtv/b2"
HWH = Path(DRIVER) / "system.hwh"
ROW = struct.Struct("<188sII")  # native on the PS: packet, tuser, sequence
TSR2 = 0x54535232
CAPACITY = 32768
WORDS = 49
BATCH = 2048
MASK = (1 << 32) - 1


def need(ok, why):
    if not ok:
        raise RuntimeError(why)


def load_board():
    sys.path[:0] = [DRIVER, APP]
    from board import Board
    from receiver import Carrier
    return Board, Carrier


class MuxWriter:
    """Commit the consumer pointer only after checked raw bytes reach the sink."""
    def __init__(self, rx, tsid, sink):
        import numpy as np
        self.np = np
        self.rx, self.tsid, self.sink = rx, tsid, sink
        self.count = 0
        self.high_water = 0
        self.previous = None
        self.first = None
        self.omitted_by_id = 0
        self.bad = 0
        self.records = np.dtype([("packet", "u1", 188), ("tag", "<u4"), ("sequence", "<u4")])
        need(rx._read(0x40) == TSR2 and rx._read(0x44) == CAPACITY, "wrong native DDR layout")

    def step(self):
        rx, np = self.rx, self.np
        with rx._guard:
            rx._bound()
            epoch, tail, head = (rx._read(x) for x in (0x60, 0x4c, 0x48))
            rx._check_consumer(epoch, tail)  # also checks live buffer identity
            need(rx._epoch == epoch and rx._tail == tail, "DDR epoch or consumer changed")
            need(not rx._read(0x204) & 4, "DDR write fault")
            available = (head - tail) & MASK
            need(available <= CAPACITY, "invalid DDR occupancy")
            self.high_water = max(available, self.high_water)
            count = min(BATCH, available)
            if not count:
                return 0
            offset = tail % CAPACITY
            chunks = ((offset, min(count, CAPACITY - offset)), (0, max(0, count - CAPACITY + offset)))
            for pos, n in chunks:
                if not n:
                    continue
                view = rx._buffer[pos*WORDS:(pos+n)*WORDS]
                view.invalidate()
                raw = memoryview(view).cast("B").tobytes()
                a = np.frombuffer(raw, dtype=self.records)
                tags, seq = a["tag"], a["sequence"]
                need(len(a) == n and np.all(a["packet"][:, 0] == 0x47)
                     and np.all((tags & 0xffff) == self.tsid)
                     and not np.any(tags & 0xff800000), "invalid record or wrong TS_ID; tail not advanced")
                first, last = int(seq[0]), int(seq[-1])
                internal = np.diff(seq)
                need(not np.any(internal == 0) and int(internal.max(initial=0)) < 100000,
                     "invalid sequence jump")
                gap = ((first - self.previous - 1) & MASK) if self.previous is not None else 0
                need(gap < 100000, "invalid sequence jump between DDR batches")
                # Source sequence spans all three muxes even with the hardware filter on.
                missing = int(internal.sum(dtype=np.uint64)) - (n - 1) + gap
                need(self.sink.write(raw) == len(raw), "short host write; tail not advanced")
                next_tail = (tail + n) & MASK
                rx._check_consumer(epoch, tail)
                rx._mmio.write(0x4c, next_tail)
                rx._check_consumer(epoch, next_tail)
                rx._tail = tail = next_tail
                self.omitted_by_id += missing
                self.bad += int(np.count_nonzero(tags & 0x10000))
                self.count += n
                if self.first is None:
                    self.first = first
                self.previous = last
            return count


def dump(path, value):
    with path.open("x", encoding="utf-8") as f:
        json.dump(value, f, indent=2, ensure_ascii=False)
        f.write("\n")


def sig_abort(sig, _):
    raise InterruptedError(f"signal {sig}")


def quiet():
    s = subprocess.check_output(
        ["/usr/bin/ss", "-Htn", "state", "established", "(", "sport", "=", ":30431", ")"],
        text=True, timeout=4)
    need(not s.strip(), "remote IIO client connected")


def record(out, if_hz, tsid, seconds, *, session_factory=None):
    need(0.25 <= seconds <= 600, "duration must be 0.25..600 seconds")
    need(type(tsid) is int and 0 <= tsid <= 65535, "select exactly one TS_ID")
    need(type(if_hz) is int and 70_000_000 <= if_hz <= 6_000_000_000, "enter the connector IF in Hz")
    if session_factory is None:
        quiet()
        Board, Carrier = load_board()
        board, carrier = Board(HWH, confirmed=True), Carrier("custom", if_hz)
    else:
        board, carrier = session_factory(if_hz)
    # Long captures are raw native DDR, on the chosen spool only.
    space = os.statvfs(out.parent)
    need(space.f_bavail * space.f_frsize >= int((seconds+2) * 24_000 * ROW.size) + 16*1024**2,
         "spool free space too low for the duration and one multiplex")
    out.mkdir(exist_ok=False)
    with (out/"native.tsr2").open("xb", buffering=0) as sink:
        with board as tv:
            rx = board.rx
            original = board.radio._readback()
            with tv._run(carrier, tsid):
                w = MuxWriter(rx, tsid, sink)
                begin = time.monotonic()
                deadline, first, next_mark = begin+3, None, begin
                timeline = []
                stopped_for = "no_lock"
                while time.monotonic() < deadline:
                    n = w.step()
                    now = time.monotonic()
                    if now >= next_mark or (first is None and n):
                        state = rx.status()
                        timeline.append(dict(t=round(now-begin, 3), head=state["dma"]["head"],
                                             tail=state["dma"]["tail"], locked=state["locked"]))
                        next_mark = now + 0.2
                        if first is None and state["locked"] and n:
                            first, deadline, stopped_for = now, now+seconds, "duration"
                        elif first is not None and not state["locked"]:
                            stopped_for = "lost_lock"
                            break
                    if not n:
                        time.sleep(0.001)
                end = time.monotonic()
                pre_stop_count = w.count
            after_stop = rx.status()["dma"]
            while w.step():
                pass
            drained = rx.status()["dma"]
            w_minutes = 0 if first is None else end-first
        restored = board.radio._readback()
    need((original["sample_rate_hz"], original["bandwidth_hz"], original["gain_mode"], original["rf_port"]) ==
         (restored["sample_rate_hz"], restored["bandwidth_hz"], restored["gain_mode"], restored["rf_port"])
         and abs(original["if_hz"]-restored["if_hz"]) <= 100, "RF restore readback mismatch")
    need(drained["head"] == drained["tail"] == w.count and not drained["occupancy"] and not drained["fault"],
         "DDR head/tail or readback length mismatch")
    need((out/"native.tsr2").stat().st_size == w.count * ROW.size, "raw spool length mismatch")
    report = dict(source="native-tsr2", requested_if_hz=if_hz, ts_id=tsid, requested_s=seconds,
                  locked_window_s=w_minutes, reason=stopped_for, packets=w.count, drained_after_stop=w.count-pre_stop_count,
                  after_stop=after_stop, drained=drained, high_water=w.high_water, rf_restored=True,
                  first_and_last_seq=[w.first,w.previous], filtered_source_sequence_skips=w.omitted_by_id,
                  rs_bad_tags=w.bad, counters=tv.last["debug"],
                  actual_if_hz=tv.last["radio"]["if_hz"], before_stop=tv.last["status"], timeline=timeline)
    dump(out/"capture.json", report)
    return report


def packets(raw, tsid):
    with raw.open("rb") as f:
        while b := f.read(ROW.size):
            p, tag, _ = ROW.unpack(b)
            need(tag & 65535 == tsid, "raw spool has a different TS_ID")
            yield p, bool(tag & 65536)


def select(raw, dst, sid, tsid):
    from psi import Tables, _packet, _Assembler
    from lab import audit
    from receiver import _Discovery
    discovery = _Discovery("arib")
    tail, selected, ignored = deque(maxlen=8192), None, 0
    with dst.open("xb") as output:
        for p, bad in packets(raw, tsid):
            if bad:
                ignored += 1
                continue
            if selected is None:
                tail.append(p)
                discovery.feed(p)
                seen = discovery.tables.tsid
                need(seen is None or seen == tsid, "mux PAT mismatches hardware selection")
                if sid not in discovery.tables.pmts:
                    continue
                selected = discovery.tables.select(sid)
                for q in tail:
                    output.write(selected.feed(q))
                tail.clear()
            else:
                output.write(selected.feed(p))
    need(selected is not None and dst.stat().st_size, "no CRC-valid PAT/PMT for requested SID; raw kept")
    with dst.open("rb") as stream:
        result = audit(stream, {"tsid": tsid, "service_id": sid, "name_encoding": "arib"})
    pcrpid = selected.tables.pmts[sid]["pcr_pid"]
    span, prev, pcr_count, breaks = 0, None, 0, 0
    with dst.open("rb") as f:
        while p := f.read(188):
            pid, _, _, _, discontinuity = _packet(p)
            if pid != pcrpid or not p[3] & 0x20 or p[4] < 7 or not p[5] & 0x10:
                continue
            raw_pcr = int.from_bytes(p[6:12],"big")
            tick = ((raw_pcr >> 15)*300) + (raw_pcr & 511)
            if prev is not None:
                delta = (tick-prev) % ((1 << 33)*300)
                if discontinuity or delta >= 27_000_000:
                    breaks += 1
                else:
                    span += delta
            prev, pcr_count = tick, pcr_count+1
    result.update(sid=sid, ts_id=tsid, pcr_pid=pcrpid, pcr_observations=pcr_count,
                  pcr_duration_s=span/27_000_000 if pcr_count >= 2 else None,
                  pcr_breaks=breaks, dropped_rs_bad=ignored)
    dump(dst.with_suffix(".audit.json"), result)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    s=p.add_subparsers(dest="action",required=True)
    r=s.add_parser("record")
    r.add_argument("out",type=Path); r.add_argument("--if-hz",type=int,required=True)
    r.add_argument("--tsid",type=lambda x:int(x,0),required=True); r.add_argument("--seconds",type=float,required=True)
    a=s.add_parser("select")
    a.add_argument("raw",type=Path); a.add_argument("dst",type=Path)
    a.add_argument("--tsid",type=lambda x:int(x,0),required=True); a.add_argument("--sid",type=int,required=True)
    args=p.parse_args()
    if args.action=="select":
        print(json.dumps(select(args.raw,args.dst,args.sid,args.tsid),ensure_ascii=False),flush=True)
        return
    signal.signal(signal.SIGHUP,sig_abort)
    signal.signal(signal.SIGTERM,sig_abort)
    try:
        print("CAPTURE="+json.dumps(record(args.out,args.if_hz,args.tsid,args.seconds),ensure_ascii=False),flush=True)
    except BaseException:
        # Keep any unbound-failure buffer pinned in its owning process.
        module = sys.modules.get("board")
        board = module.Board.current() if module else None
        if board is not None and board.state == "close_failed":
            signal.signal(signal.SIGHUP,signal.SIG_IGN)
            signal.signal(signal.SIGTERM,signal.SIG_IGN)
            print("STOP: DDR still owned; do not kill this process or reload PL",flush=True)
            while module.Board.current() is board:
                time.sleep(3)
                try: board.close()
                except Exception: pass
        raise


if __name__=="__main__":
    main()
