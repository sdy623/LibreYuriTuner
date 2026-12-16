"""LibreYuriTuner client. Connects to the PS loopback API or a local SSH forward."""
import argparse
import json
from pathlib import Path
import socket


class Tuner:
    def __init__(self, port=21520):
        self.endpoint = ("127.0.0.1", port)
        self.sock = socket.create_connection(self.endpoint, timeout=5)
        self.reader = self.sock.makefile("rb")
        self.stream = None
        self.session = None

    def __enter__(self):
        return self

    def __exit__(self, kind, exc, tb):
        try:
            if self.session is not None:
                self.stop()
        except Exception:
            if kind is None:
                raise  # Preserve any original stream failure or notebook interruption.
        finally:
            self.close_stream()
            self.reader.close()
            self.sock.close()

    def request(self, line, timeout=30):
        self.sock.settimeout(timeout)
        self.sock.sendall((line + "\n").encode("ascii"))
        result = json.loads(self.reader.readline(2**21))
        if not result["ok"]:
            raise RuntimeError(result["error"])
        return result

    def status(self):
        return self.request("STATUS")

    def channels(self):
        return self.request("LIST")["channels"]

    def scan(self, if_hz):
        frequencies = list(dict.fromkeys(map(int, if_hz)))
        if not 1 <= len(frequencies) <= 64:
            raise ValueError("Specify 1 to 64 IF frequencies in Hz")
        if self.session is not None:
            self.stop()
        return self.request("SCAN " + " ".join(map(str, frequencies)), 35 * len(frequencies) + 30)

    def close_stream(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None

    def select(self, sid, *, if_hz=None, tsid=None, onid=None):
        """Resolve a service in the last successful scan. Never guess between carriers."""
        key = dict(sid=sid, if_hz=if_hz, tsid=tsid, onid=onid)
        matches = [c for c in self.channels() if all(
            c[k] == int(v) for k, v in key.items() if v is not None)]
        if len(matches) != 1:
            raise ValueError("No matching service; scan first" if not matches
                             else "Ambiguous channel; specify IF, TS_ID or ONID")
        c = matches[0]
        return self.tune(c["if_hz"], c["tsid"], c["sid"])

    def tune(self, if_hz, tsid, sid):
        command = f"TUNE {int(if_hz)} {int(tsid)} {int(sid)}"
        self.close_stream()
        result = self.request(command)
        self.session = result["session"]
        return result

    def read_packets(self, count):
        if self.session is None or not 1 <= count <= 65536:
            raise ValueError("Tune first; read 1 to 65536 packets at a time")
        if self.stream is None:
            with socket.create_connection(self.endpoint, timeout=6) as s:
                s.sendall(f"STREAM {self.session}\n".encode("ascii"))
                stream = s.makefile("rb")
                try:
                    result = json.loads(stream.readline(1024))
                    if not result["ok"]:
                        raise RuntimeError(result["error"])
                except BaseException:
                    stream.close()
                    raise
                self.stream = stream
        data = self.stream.read(188*count)
        if len(data) != 188*count:
            raise EOFError("TS stream ended; inspect status and tune again")
        return data

    def batches(self, packets, *, batch_size=2048):
        """Yield exactly packets × 188 bytes in bounded blocks, including a short tail."""
        if not isinstance(packets, int) or packets < 1:
            raise ValueError("positive packet budget required")
        if not isinstance(batch_size, int) or not 1 <= batch_size <= 65536:
            raise ValueError("batch_size must be 1..65536")
        session = self.session
        while packets:
            if session != self.session:
                raise RuntimeError("Channel changed during capture")
            count = min(packets, batch_size)
            yield self.read_packets(count)
            packets -= count

    def stop(self):
        self.close_stream()
        self.request("STOP", 35)
        self.session = None


def write_channels(path, channels):
    """Create a new BonDriver input. Never silently assign an unknown network."""
    rows = [r for r in channels if r.get("onid")]
    if not rows:
        raise ValueError("No confirmed network; previous channel lists remain intact")
    with path.open("x", encoding="utf-8", newline="\n") as f:
        f.write("if_hz\ttsid\tsid\tname\tonid\n")
        for row in rows:
            f.write("{if_hz}\t{tsid}\t{sid}\t{name}\t{onid}\n".format(**row))
    return len(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=21520)
    cmd = p.add_subparsers(dest="cmd", required=True)
    cmd.add_parser("status")
    cmd.add_parser("list")
    scan = cmd.add_parser("scan")
    sources = scan.add_mutually_exclusive_group(required=True)
    sources.add_argument("--if-hz", type=int, nargs="+")
    sources.add_argument("--plan", type=Path)
    scan.add_argument("--export", type=Path)
    args = p.parse_args()
    with Tuner(args.port) as tv:
        if args.cmd == "scan":
            if args.export and args.export.exists():
                p.error("choose a new output filename")
            hz = args.if_hz
            if args.plan:
                lines = args.plan.read_text(encoding="utf-8").splitlines()
                if not lines or lines[0] != "if_hz\tname":
                    p.error("invalid IF plan")
                hz = [int(line.split("\t")[0]) for line in lines[1:]]
            result = tv.scan(hz)
            if args.export:
                result["exported"] = write_channels(args.export, result["channels"])
        elif args.cmd == "list":
            result = tv.channels()
        else:
            result = tv.status()
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
