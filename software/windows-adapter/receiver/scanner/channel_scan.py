"""Windows BS carrier discovery over the authenticated local Yuri tunnel."""

import argparse
from collections import Counter
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import sys
from tempfile import mkdtemp
from threading import Event, Thread
from time import monotonic
from unicodedata import normalize

HERE = Path(__file__).resolve().parent
SERVICE = HERE.parent / "sdk"
sys.path.insert(0, str(SERVICE))
sys.path.insert(0, str(SERVICE / "windows"))

from yurituner.client import Tuner, write_channels
from channels import prepare


BS15_IF = 1_318_000_000
PORT = 21531
POLL_INTERVAL_MS = 250


def check_plan(values):
    plan = list(dict.fromkeys(values))
    if not 1 <= len(plan) <= 64 or any(not is_if(hz) for hz in plan):
        raise ValueError("输入 1–64 个已知接收 IF，每个 70–6000 MHz。")
    return plan


def is_if(value):
    return type(value) is int and 70_000_000 <= value <= 6_000_000_000


def from_mhz(text):
    try:
        hz = [Decimal(item) * 1_000_000 for item in text.replace(",", " ").split()]
        if any(not x.is_finite() or x != x.to_integral_value() or not 70_000_000 <= x <= 6_000_000_000 for x in hz):
            raise ValueError
    except (ValueError, InvalidOperation) as exc:
        raise ValueError("请输入接收端 IF MHz，例如 1318.000。") from exc
    return check_plan(map(int, hz))


def is_nhk(service):
    if service.get("tsid") == 0x40F1 and service.get("sid") in (101, 102, 103):
        return True
    name = normalize("NFKC", service.get("name") or "").strip().upper()
    return name == "NHK" or name.startswith(("NHK ", "NHKBS", "NHK総合", "NHK教育", "NHKEテレ"))


def list_services(port, backend, *, allow_nhk=False):
    """Read the receiver's last published catalog, including unknown networks."""
    with Tuner(port) as tv:
        status = tv.status()
        if (status.get("project"), status.get("version"), status.get("backend")) != (
                "LibreYuriTuner", 1, backend):
            raise RuntimeError(f"需要 Yuri API v1 / {backend} 的频道缓存。")
        catalog = tv.request("LIST").get("channels")
    if not isinstance(catalog, list):
        raise ValueError("Yuri 频道缓存缺少频道列表。")
    channels = []
    seen = set()
    excluded_nhk = 0
    for row in catalog:
        if not isinstance(row, dict):
            raise ValueError("Yuri 频道缓存包含无法识别的条目。")
        hz, tsid, sid, onid, name = (row.get(key) for key in ("if_hz", "tsid", "sid", "onid", "name"))
        if (not is_if(hz)
                or any(type(value) is not int or not 1 <= value <= 65535 for value in (tsid, sid))
                or (onid is not None and (type(onid) is not int or not 1 <= onid <= 65535))
                or not isinstance(name, str) or not name.strip()
                or any(ord(c) < 32 or ord(c) == 127 for c in name)):
            raise ValueError("Yuri 频道缓存包含无效的频道身份或名称。")
        key = hz, tsid, sid
        if key in seen:
            raise ValueError("Yuri 频道缓存包含重复的 IF / TSID / SID。")
        seen.add(key)
        channel = dict(if_hz=hz, tsid=tsid, sid=sid, onid=onid, name=name)
        if not allow_nhk and is_nhk(channel):
            excluded_nhk += 1
        else:
            channels.append(channel)
    return {"version": 1, "backend": backend, "source": "yuri_list",
            "meaning": "last_nonempty_catalog_not_current_scan",
            "allow_nhk": allow_nhk, "excluded_nhk_services": excluded_nhk, "channels": channels}


def visible_response(response, allow_nhk):
    if allow_nhk or not response:
        return response, 0
    visible, excluded = [], Counter()
    selections = set()
    for channel in response.get("channels", []):
        if is_nhk(channel):
            excluded[channel.get("if_hz")] += 1
            selections.add((channel.get("tsid"), channel.get("sid")))
        else:
            visible.append(channel)

    def permit_event(section):
        try:
            header = bytes.fromhex(section[:20])
        except ValueError:
            return False
        if len(header) < 10:
            return False
        sid, tsid = int.from_bytes(header[3:5], "big"), int.from_bytes(header[8:10], "big")
        return (tsid, sid) not in selections and not is_nhk({"tsid": tsid, "sid": sid})

    attempts = []
    for source in response.get("attempts", []):
        attempt = dict(source)
        n = excluded[source.get("if_hz")]
        if n and type(source.get("services")) is int:
            attempt["services_detected"] = source["services"]
            attempt["services"] = max(0, source["services"] - n)
        if "other_services" in source:
            attempt["other_services"] = [s for s in source["other_services"] if not is_nhk(s)]
        if "eit_pf" in source:
            attempt["eit_pf"] = [s for s in source["eit_pf"] if permit_event(s)]
        attempts.append(attempt)
    return {**response, "channels": visible, "attempts": attempts}, sum(excluded.values())


class ScanMonitor:
    """Observe only; the single SCAN command retains daemon ownership."""

    def __init__(self, plan, backend, started):
        self.order = {hz: index for index, hz in enumerate(plan)}
        self.backend, self.started = backend, started
        self.last_hz = self.last_sent = self.since = None
        self.carriers = {}
        self.error = None

    def sample(self, status, sent, received):
        hz, phase = status.get("requested_if_hz"), status.get("state")
        if (status.get("backend") != self.backend or status.get("version") != 1
                or status.get("scanning") is not True or phase not in ("starting", "acquiring")
                or hz not in self.order):
            return
        if self.last_hz != hz:
            if self.last_hz is not None and self.order[self.last_hz] >= self.order[hz]:
                return
            # The daemon had not begun this IF while processing the last
            # STATUS for an earlier IF. The send time is a conservative
            # lower bound for dispatch (including any SSH/network delay).
            self.since = self.last_sent if self.last_sent is not None else self.started
        self.last_hz, self.last_sent = hz, sent
        m = self.carriers.setdefault(hz, {"first_lock_ms": None, "rssi_db": None, "status_samples": 0})
        m["status_samples"] += 1
        if phase != "acquiring":
            return
        actual = status.get("actual_if_hz")
        if is_if(actual):
            m["status_actual_if_hz"] = actual
        if status.get("locked") is not True:
            return
        if status.get("fpga", {}).get("valid") is not True:
            return
        if m["first_lock_ms"] is None:
            m["first_lock_ms"] = math.ceil(1000 * (received - self.since))
        rssi = status.get("rf", {}).get("rssi_db")
        if (self.backend == "b2" and status.get("signal_kind") == "iio_rssi_db"
                and type(rssi) in (int, float)
                and math.isfinite(rssi)):
            m["rssi_db"] = rssi

    def poll(self, port, done):
        try:
            with Tuner(port) as observer:
                while not done.is_set():
                    sent = monotonic()
                    state = observer.request("STATUS", timeout=2)
                    if not done.is_set():
                        self.sample(state, sent, monotonic())
                    done.wait(POLL_INTERVAL_MS / 1000)
        except (RuntimeError, OSError, ValueError, KeyError) as exc:
            self.error = str(exc)


def performance(plan, rows, before, after, monitor, duration_ms, failure):
    completed = sum(row.get("observation") != "not_reported" for row in rows)
    locked = sum(row.get("locked") is True for row in rows)
    after = after or {}
    drained = (after.get("drained") if after.get("state") == "idle" else
               False if after else None)
    clean_boundary = (failure is None and completed == len(plan) and drained is True
                      and after.get("requested_if_hz") == plan[-1])
    before_fpga, after_fpga = before.get("fpga", {}), after.get("fpga", {})
    unambiguous = (after_fpga.get("valid") is True and
                   type(before_fpga.get("ambiguous_gaps")) is int and
                   before_fpga.get("ambiguous_gaps") == after_fpga.get("ambiguous_gaps"))

    def delta(group_before, group_after, key, usable):
        a, b = group_before.get(key), group_after.get(key)
        return b - a if usable and type(a) is int and type(b) is int and 0 <= a <= b else None

    counters = {key: delta(before.get("transport_total", {}), after.get("transport_total", {}),
                           key, clean_boundary) for key in ("cc", "tei")}
    for output, source in (
        ("fifo_drops", "fifo_drops"), ("ts_drops", "ts_drops"),
        ("ddr_written", "head"), ("ddr_read", "tail"),
        ("adc_losses", "adc_losses"), ("tmcc_errors", "tmcc_errors"), ("rs_bad", "rs_bad"),
    ):
        counters[output] = delta(before_fpga.get("total", {}), after_fpga.get("total", {}),
                                 source, clean_boundary and unambiguous)
    return {"elapsed_ms": duration_ms, "completed": completed, "locked": locked,
            "drained": drained, "poll_interval_ms": POLL_INTERVAL_MS,
            "monitor_error": monitor.error, "counters": counters}


def summarize(plan, response, monitor):
    by_if = {a.get("if_hz"): a for a in response.get("attempts", [])}
    rows = []
    for hz in plan:
        attempt = by_if.get(hz)
        if attempt is None:
            rows.append({"if_hz": hz, "observation": "not_reported"})
        else:
            row = {k: attempt.get(k) for k in (
                "if_hz", "actual_if_hz", "locked", "services", "read_packets", "rs_bad", "error",
            )}
            if "services_detected" in attempt:
                row["services_detected"] = attempt["services_detected"]
            observation = monitor.carriers.get(hz, {})
            for field, default in (("first_lock_ms", None), ("rssi_db", None), ("status_samples", 0)):
                row[field] = observation.get(field, default)
            if is_if(row["actual_if_hz"]):
                row["actual_if_source"] = "scan"
            elif row["actual_if_hz"] is None and "status_actual_if_hz" in observation:
                row["actual_if_hz"] = observation["status_actual_if_hz"]
                row["actual_if_source"] = "status"
            rows.append(row)
    # If an older daemon omits per-IF diagnostics, keep its current response
    # inspectable but do not export services without an explicit lock result.
    channels = [ch for ch in response.get("channels", [])
                if ch.get("if_hz") in plan
                and by_if.get(ch.get("if_hz"), {}).get("locked") is True]
    return rows, channels


def scan(plan, port, backend, report_root, dll=None, *, allow_nhk=False):
    with Tuner(port) as tv:
        before = tv.status()
        if before.get("version") != 1 or before.get("backend") != backend:
            raise RuntimeError(f"需要 Yuri API v1 / {backend}，实际后端为 {before.get('backend', '未知')}。")
        if before.get("state") != "idle" or before.get("stream", {}).get("connected") is True:
            raise RuntimeError("板上调谐器不空闲。先关闭电视或停止其他接收任务，不抢占。")
        started = monotonic()
        monitor = ScanMonitor(plan, backend, started)
        done = Event()
        observer = Thread(target=monitor.poll, args=(port, done), daemon=True)
        observer.start()
        try:
            response = tv.scan(plan)
            failure = None
        except (RuntimeError, OSError, ValueError) as exc:
            response, failure = {}, str(exc)
        finally:
            elapsed_ms = math.ceil((monotonic() - started) * 1000)
            done.set()
        # Do not retry the RF command after a disconnect or failure.
        try:
            after = tv.status()
        except (RuntimeError, OSError, ValueError):
            after = None
        finally:
            observer.join()
    response, excluded_nhk = visible_response(response, allow_nhk)
    rows, channels = summarize(plan, response, monitor)
    eligible = [ch for ch in channels if ch.get("onid")]
    report_root.mkdir(parents=True, exist_ok=True)
    run = Path(mkdtemp(prefix=f"{backend}-scan-", dir=report_root))
    report = {"backend": backend, "requested_if_hz": plan, "before": before,
              "after": after, "attempts": rows, "scan_response": response,
              "channels": channels, "allow_nhk": allow_nhk,
              "excluded_nhk_services": excluded_nhk, "failure": failure,
              "eligible_services": len(eligible),
              "performance": performance(plan, rows, before, after, monitor, elapsed_ms, failure)}
    (run / "scan.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if failure is None and eligible and after and after.get("state") == "idle" and after.get("drained") is True:
        write_channels(run / "channels.tsv", eligible)
        if dll is not None:
            prepare(run / "channels.tsv", dll, run / "TVTest-profile", port=port)
    return run, report, channels


def text(value):
    if value is None:
        return "?"
    return str(value)


def show(run, report, channels):
    if report["backend"] == "mock":
        print("离线回放 · 不是实板搜台；生成的配置仅用于本次演示。")
    for row in report["attempts"]:
        state = {True: "锁定", False: "未锁定"}.get(row.get("locked"), "无频点回执")
        upper_ms, rssi = row.get("first_lock_ms"), row.get("rssi_db")
        lock_time = "?" if upper_ms is None else f"≤{upper_ms} ms"
        signal = "?" if rssi is None else f"{rssi:.2f} dB"
        print(f"{row['if_hz'] / 1e6:10.3f} MHz  {state}  实际 Hz={row.get('actual_if_hz') or '?'}"
              f"  节目={text(row.get('services'))}  TS包={text(row.get('read_packets'))}"
              f"  RS坏包={text(row.get('rs_bad'))}  首次锁定={lock_time}  IIO RSSI={signal}")
        if row.get("error"):
            print(f"  服务错误：{row['error']}")
    for channel in channels:
        print(f"  {channel['name']}  TS {channel['tsid']:04X}  SID {channel['sid']}"
              f"  ONID {text(channel.get('onid'))}")
    if report["failure"]:
        print(f"扫描失败：{report['failure']}（未重试调频）")
    p = report["performance"]
    print(f"扫描 {p['completed']}/{len(report['requested_if_hz'])} 个频点，锁定 {p['locked']} 个；"
          f"命令用时 {p['elapsed_ms'] / 1000:.2f} 秒，排空={text(p['drained'])}。")
    if report["excluded_nhk_services"]:
        print(f"按本次选项排除 NHK 节目 {report['excluded_nhk_services']} 个。")
    if (run / "TVTest-profile").exists():
        print(f"独立 TVTest 候选：{run / 'TVTest-profile'}")
    elif (run / "channels.tsv").exists():
        print(f"实收频道表：{run / 'channels.tsv'}")
    else:
        print("没有可安全导出的新频道；原频道表保留。")
    print(f"完整回执：{run / 'scan.json'}")


def interactive(default_dll):
    print("LibreYuriTuner · BS 搜台")
    print("1  仅试 BS-15  1318.000 MHz")
    print("2  输入已确认的接收 IF（MHz，可多项）")
    choice = input("选 1 或 2；回车退出：").strip()
    if not choice:
        return None, None
    if choice not in ("1", "2"):
        raise ValueError("请选择 1 或 2。")
    plan = [BS15_IF] if choice == "1" else from_mhz(input("IF MHz："))
    print("准备扫接收 IF：" + " / ".join(f"{hz / 1e6:.6f}" for hz in plan) + " MHz")
    if input("先关闭 TVTest 和其他接收工具。输入 YES 开始；回车取消：").strip() != "YES":
        return None, None
    dll = default_dll if default_dll.is_file() and input("另存独立 TVTest 配置？输入 YES 生成：").strip() == "YES" else None
    return plan, dll


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=PORT, help="本机 SSH 转发端口")
    p.add_argument("--backend", choices=("b2", "mock"), default="b2")
    p.add_argument("--report-root", type=Path, default=HERE / "scans")
    sub = p.add_subparsers(dest="action", required=True)
    choose = sub.add_parser("choose", help="交互式；默认不扫描")
    sub.add_parser("status", help="只读状态")
    cached = sub.add_parser("list", help="只读最近一次非空扫描缓存，不能当作本次实收")
    cached.add_argument("--output", type=Path, help="写入新 JSON 文件；不覆盖已有文件")
    s = sub.add_parser("scan")
    s.add_argument("--if-hz", type=int, nargs="+", required=True)
    s.add_argument("--confirm-rf", action="store_true", help="显式同意对此 IF 列表调谐")
    s.add_argument("--profile-dll", type=Path, help="以该 DLL 配套生成新隔离目录")
    for command in (choose, cached, s):
        command.add_argument("--allow-nhk", action="store_true", help="明确选择加入 NHK 节目；默认关闭")
    a = p.parse_args()
    if not 1 <= a.port <= 65535:
        p.error("端口超出范围")
    try:
        if a.action == "status":
            with Tuner(a.port) as tv:
                print(json.dumps(tv.status(), ensure_ascii=False, indent=2))
            return 0
        if a.action == "list":
            data = json.dumps(list_services(a.port, a.backend, allow_nhk=a.allow_nhk),
                              ensure_ascii=False, indent=2) + "\n"
            if a.output is None:
                sys.stdout.write(data)
            else:
                with a.output.open("x", encoding="utf-8", newline="\n") as output:
                    output.write(data)
            return 0
        if a.action == "choose":
            plan, dll = interactive(HERE.parent / "TVTest/BonDriver_YuriTuner.dll")
            if plan is None:
                return 0
        else:
            if a.backend == "b2" and not a.confirm_rf:
                p.error("实板扫描必须指定 --confirm-rf；STATUS/LIST 不会调谐。")
            plan, dll = check_plan(a.if_hz), a.profile_dll
        if dll is not None and not dll.is_file():
            raise ValueError(f"DLL 不存在：{dll}")
        run, report, channels = scan(plan, a.port, a.backend, a.report_root, dll,
                                     allow_nhk=a.allow_nhk)
        show(run, report, channels)
        if report["failure"] or report["performance"]["drained"] is not True:
            return 1
        return 0
    except KeyboardInterrupt:
        print("\n已取消；已释放 Windows 控制连接。请 STATUS 确认板端排空。", file=sys.stderr)
        return 130
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"未完成：{exc}\n请检查本地 SSH 转发和 Yuri 服务。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
