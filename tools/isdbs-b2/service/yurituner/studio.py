"""Single-carrier ReceiverLab. A notebook cell never retains a tune or socket."""
from html import escape
from time import monotonic, sleep

from . import lab, training, transport, broadcast
from .client import Tuner


def _fmt(n, fmt=","):
    return "—" if n is None else format(n, fmt)


def _mhz(hz):
    return "—" if not hz else format(hz / 1e6, ".6f" if hz % 1000 else ".3f") + " MHz"


def _ident(c):
    return f"{_mhz(c['if_hz'])}   /   TS_ID {c['tsid']:#06x}   /   SID {c['sid']}   /   ONID {_fmt(c.get('onid'),'d')}"


def _card(label, title, subtitle, content=""):
    return lab._View(
        '<section style="font:14px/1.55 system-ui,sans-serif;max-width:940px;'
        'color:#14354a;background:#f0f6f8;overflow-wrap:anywhere">'
        '<div style="padding:14px 19px;background:#102e45;color:white">'
        f'<div style="color:#8fe3d5;letter-spacing:1px">{escape(label)}</div>'
        f'<div style="font-size:23px;font-weight:600;margin:3px 0">{escape(title)}</div>'
        f'<div style="color:#d5e6ef">{escape(subtitle)}</div></div>{content}</section>')


def _note(text, warn=False):
    color = "#974419" if warn else "#215464"
    return f'<div style="padding:10px 18px;color:{color}">{escape(text)}</div>'


def _strip(items):
    cells = "".join(
        '<div style="flex:1 1 132px;padding:10px 14px;background:#f6fafb">'
        f'<div style="color:#375669">{escape(label)}</div>'
        f'<strong style="font:600 17px/1.55 monospace;color:{"#a14319" if alert else "#07665a"}">'
        f'{escape(value)}</strong></div>' for label, value, alert in items)
    return '<div style="display:flex;flex-wrap:wrap;gap:2px;background:#dce9ec">' + cells + '</div>'


class _Output:
    """Replace one Jupyter output in place; no renderer or widget extension needed."""
    def __init__(self):
        self.handle = None

    def __call__(self, item):
        from IPython.display import display
        if self.handle is None:
            self.handle = display(item, display_id=True)
        else:
            self.handle.update(item)


class ReceiverLab:
    def __init__(self, mode="offline", *, port=21520, confirm_rf=False, lang="en"):
        if mode not in ("offline", "monitor", "mock", "b2") or lang not in ("en", "zh"):
            raise ValueError("Expected offline, monitor, mock or b2; lang=en or zh")
        if mode == "b2" and confirm_rf is not True:
            raise ValueError("b2 requires confirm_rf=True before discovery or reception")
        self.mode, self.port, self.lang = mode, port, lang
        self._confirm = confirm_rf
        self._t = lambda zh, en: zh if lang == "zh" else en
        self.channels = []
        self.attempt = {}
        self.auxiliary = []
        self.pf = broadcast.PresentFollowing([])
        self._pick = self._selector = None

    @property
    def _source(self):
        t = self._t
        return {"offline": t("合成 TS 练习", "SYNTHETIC TS"),
                "mock": t("录样回放", "TS REPLAY"),
                "monitor": t("只读监看", "MONITOR"),
                "b2": t("实板接收", "LIVE RF")}[self.mode]

    def _clear_selection(self):
        if self._selector is not None:
            self._selector.disabled = True
        self._pick = self._selector = None

    def discover(self, if_hz):
        """Use only the new scan result. LIST can contain an older successful scan."""
        self._clear_selection()
        self.channels = []
        self.attempt = {}
        self.auxiliary = []
        self.pf = broadcast.PresentFollowing([])
        t = self._t
        if type(if_hz) is not int or not 70_000_000 <= if_hz <= 6_000_000_000:
            raise ValueError("Expected one receiver IF in Hz")
        if self.mode == "monitor":
            raise ValueError("Use monitor() for read-only status")
        if self.mode == "offline":
            result = training.discover(if_hz)
        else:
            with Tuner(self.port) as tv:
                s = tv.status()
                if s["backend"] != self.mode or s["state"] != "idle":
                    raise RuntimeError(t("服务类型不符或设备忙。已有接收请用 monitor。",
                                         "Wrong backend or busy. Use monitor for an existing session."))
                result = tv.scan([if_hz])
        attempt, = result["attempts"]
        rows = result["channels"]
        if attempt["if_hz"] != if_hz or any(c["if_hz"] != if_hz for c in rows):
            raise RuntimeError("Unexpected IF in scan response")
        self.attempt = attempt
        if attempt["locked"]:
            if self.mode == "offline":
                self.channels = [dict(c) for c in rows]
            else:
                from .stations import enrich
                self.channels = enrich(rows)
            self.auxiliary = attempt.get("other_services", [])
            self.pf = broadcast.PresentFollowing(self.channels)
            for raw in attempt.get("eit_pf", []):
                self.pf.section(bytes.fromhex(raw))
        return self._table(if_hz)

    def _table(self, if_hz):
        t, a = self._t, self.attempt
        locked = a["locked"]
        all_rows = list(enumerate(self.channels)) + [(None,c) for c in self.auxiliary]
        groups = sorted({c["tsid"] for _,c in all_rows})
        n = len(self.channels)
        title = t("扫台结果","Carrier map")
        state = t("已锁定","Locked") if locked else t("未锁定","No lock")
        body = _strip([(t("锁定 / 候选","Locked / tried"),f"{int(locked)} / 1",not locked),
                       (t("传输流","Multiplexes"),str(len(groups)),False),
                       (t("可选音视频","A/V services"),str(n),False),
                       (t("其他服务","Other services"),str(len(self.auxiliary)) if "other_services" in a else "—",False)])
        def table(headers, rows):
            head = ''.join(f'<th style="text-align:left;padding:8px 9px">{escape(x)}</th>' for x in headers)
            lines = []
            for color,values in rows:
                cells = ''.join(f'<td style="padding:7px 9px;text-align:left;white-space:nowrap">{escape(str(x))}</td>' for x in values)
                lines.append(f'<tr style="background:{color}">{cells}</tr>')
            return ('<div style="overflow:auto;max-height:490px"><table style="margin:0;width:100%;table-layout:auto;white-space:nowrap;color:#14354a">'
                    f'<thead style="background:#d7e7ef;position:sticky;top:0"><tr>{head}</tr></thead><tbody>'
                    + ''.join(lines)+'</tbody></table></div>')
        mark = "● " if locked else "○ "
        body += table([t("载波","Carrier"),t("下行 RF","RF"),t("指定 IF","Requested IF"),t("回读 IF","Actual IF"),
                       t("锁定","Lock"),t("读入包","Packets"),t("RS 坏包","Bad RS")],
                      [("#fff", [t("自定义","Custom"),"—",_mhz(if_hz),_mhz(a.get("actual_if_hz")),mark+state,
                                  _fmt(a.get("read_packets")),_fmt(a.get("rs_bad"))])])
        if not all_rows:
            body += _note(t("没有可用节目，未尝试其他频点。","No services. No other IF was tried."),True)
        else:
            detail = []
            for index,ch in sorted(all_rows,key=lambda v:(v[1]["tsid"],v[1]["sid"])):
                kind = {"data":t("数据","Data"),"other":t("其他","Other")}.get(ch.get("kind"),"A/V")
                name = ch["name"] + (" *" if ch.get("name_source")=="reference" else "")
                pf = [broadcast.label(x) for x in self.pf.pair(ch)]
                detail.append(("#fff" if groups.index(ch["tsid"])%2==0 else "#e5f4f1",
                               ["—" if index is None else index, name,kind,f'0x{ch["tsid"]:04x}',ch["sid"],
                                _fmt(ch.get("pmt_pid"),"#x"),_fmt(ch.get("onid"),"d"),*pf]))
            body += _note(t("节目清单","Service list")+f" · {len(detail)}    /    "+_mhz(if_hz))
            body += table(["#",t("频道","Service"),t("类型","Type"),"TS_ID","SID","PMT PID","ONID",
                           t("正在播 · JST","Now · JST"),t("下一档 · JST","Next · JST")],detail)
            body += _note(t("按 # 在 C 选台。— 表示未报告或未收到；数据服务不参与选台。节目取自本次 EIT p/f。",
                            "Choose # in C. — means unavailable. Data services are not selectable. Listings: this scan’s EIT p/f."))
        if "other_services" not in a:
            body += _note(t("旧服务未提供扫台明细，D 可直接从 TS 解析节目。","Legacy service: no scan details. D reads listings from TS."),True)
        if a.get("eit_capped"):
            body += _note(t("本次节目表达到容量上限。","Scan EIT limit reached."),True)
        if any(c.get("name_source")=="reference" for c in self.channels):
            body += _note(t("* 台名来自参考表。","* Name from reference."))
        return _card("02 / CARRIER MAP   ·   "+self._source,title,_mhz(if_hz)+"   /   "+state,body)

    def select(self, row=0, *, dropdown=False):
        """Select locally, without connecting to the receiver."""
        self._clear_selection()
        if type(row) is not int or not 0 <= row < len(self.channels):
            raise ValueError(self._t("请先搜到频道，再输入表内行号。","Choose a row from the current discovery table."))
        self._pick = row
        if dropdown:
            try:
                from ipywidgets import Dropdown
            except ModuleNotFoundError as exc:
                if exc.name != "ipywidgets":
                    raise
            else:
                options = [(f"{i} · {c['name']}  /  0x{c['tsid']:04x} · SID {c['sid']}", i)
                           for i, c in enumerate(self.channels)]
                self._selector = Dropdown(options=options, value=row, description=self._t("节目","Service"),
                                          layout={"width":"auto", "max_width":"100%"})
                return self._selector
        ch = self.selected
        return _card(self._source + "   /   " + self._t("待接收","READY"), ch["name"], _ident(ch))

    @property
    def selected(self):
        row = self._selector.value if self._selector is not None else self._pick
        if row is None:
            raise ValueError(self._t("请先选节目。", "Select a service first."))
        return dict(self.channels[row])

    def _frame(self, ch, status, report=None, elapsed=0, *, end=None, finished=False):
        t = self._t
        s = status or {}
        f = s.get("fpga", {})
        fresh = f.get("valid") and f.get("age_ms") is not None and 0 <= f["age_ms"] <= 1000
        r = f["run"] if fresh else {}
        ts = report if report is not None else s.get("transport") or {}
        local = report is not None
        title = ch["name"]
        label = self._source
        if self.mode == "monitor":
            label += "   /   " + s["backend"].upper()
        if finished:
            label += "   /   " + t("已结束 · 末次读数", "FINISHED · LAST SAMPLE")
        if status is not None:
            label += f"   /   {elapsed:.1f} s"
        note = _ident(ch)
        if s.get("actual_if_hz") and s["actual_if_hz"] != ch["if_hz"]:
            note += t("   /   回读 ", "   /   Readback ") + _mhz(s["actual_if_hz"])
        body = ""
        if status is not None:
            # DMA head can lag the data socket by one telemetry interval. Stop
            # acknowledges the final producer/consumer positions separately.
            final = (end or {}).get("fpga", {})
            if final.get("valid") and end.get("drained"):
                r = final["run"]
            lock = t("锁定","LOCK") if s["locked"] else t("失锁","UNLOCK")
            if not fresh:
                lock = t("数据过期","STALE")
            path = t("射频 → FPGA 解调与纠错 → DDR → 客户端", "RF → FPGA demodulation & FEC → DDR → Client")
            if s["backend"] == "mock":
                path = t("实录 TS → 模拟板端计数 → 接收服务 → 客户端", "Recorded TS → Simulated counters → Receiver service → Client")
            body += _note(path)
            body += _strip([(t("解调","Demod"), lock, not fresh or not s["locked"]),
                            (t("TMCC 错误","TMCC errors"), _fmt(r.get("tmcc_errors")), r.get("tmcc_errors")),
                            (t("RS 坏包","Bad RS"), _fmt(r.get("rs_bad")), r.get("rs_bad")),
                            ("FPGA D / E", _fmt(r.get("d"))+" / "+_fmt(r.get("e")), r.get("d") or r.get("e")),
                            (t("DDR 写 / 读","DDR in / out"), _fmt(r.get("head"))+" / "+_fmt(r.get("tail")), False)])
        else:
            body += _note(t("从合成 TS 开始，未测射频、TMCC 或 DDR。", "Starts at synthetic TS. No RF, TMCC or DDR measurement."))
        if local:
            now, following = self._active_pf.pair(ch)
            body += _strip([(t("正在播 · JST","Now · JST"),broadcast.label(now),False),
                            (t("下一档 · JST","Next · JST"),broadcast.label(following),False)])
            if not now:
                seen, _ = self.pf.pair(ch)
                if seen:
                    body += _note(t("本段无当前节目，扫台时为：","No present event here. At scan time: ")+broadcast.label(seen))
                else:
                    body += _note(t("本段未收到所选服务的当前 EIT。","No present EIT for this service in this sample."))
        packet_label = t("本地收包","Client packets") if local else t("服务收包","Service packets")
        counts = [(packet_label, _fmt(ts.get("packets")), False),
                  ("CC / TEI", _fmt(ts.get("cc"))+" / "+_fmt(ts.get("tei")), ts.get("cc") or ts.get("tei")),
                  (t("加扰包","Scrambled"), _fmt(ts.get("encrypted")), False)]
        if local:
            counts += [("TS · Mb/s", _fmt(ts.get("bitrate_mbps"), ".2f"), False),
                       ("PCR · s", _fmt(ts.get("pcr_duration_s"), ".3f"), ts.get("pcr_breaks"))]
        else:
            counts += [("TCP · B", _fmt(s["stream"]["payload_bytes_sent"]), False)]
        body += _strip(counts)
        pids = ts.get("pids", [])
        def pid(role):
            return ", ".join(f"0x{x['pid']:04x}" for x in pids if x["role"] == role) or "—"
        line = f"{t('视频','Video')}  {pid('video')}    /    {t('音频','Audio')}  {pid('audio')}"
        if local:
            line += f"    /    PMT  {pid('pmt')}    /    PCR  {_fmt(ts.get('pcr_pid'), '#06x')}"
        body += _note(line)
        if end:
            body += _note(t("已停收 · DDR 已排空。写读数包括停收时排空的记录，本地只计收到的包。",
                            "Stopped · DDR drained. Ring totals include the stop drain; the client counts only received packets."))
        if status and s["backend"] == "b2" and fresh:
            level = (s.get("rf") or {}).get("rssi_db")
            gain = (s.get("rf") or {}).get("gain_db")
            if level is not None and 0 < abs(level) < 128:
                body += _note(f"IIO RSSI  {-abs(level):.1f} dB   /   {t('增益','Gain')}  {_fmt(gain,'.1f')} dB")
        if local and finished and not ts.get("av_packets"):
            body += _note(t("尚未识别所选节目的音视频。请延长采集或核对 SID。",
                            "No A/V packets for this SID yet. Check the SID or receive longer."),True)
        return _card(label, title, note, body)

    def watch(self, *, card=True, tvtest_port=None, confirm_rf=False):
        """Open one Windows preview for the selected receiver service, never for a synthetic row."""
        from .media import MediaBridge
        if self.mode not in ("mock", "b2"):
            raise ValueError(self._t("请在实收或回放服务上先完成 A–C。", "Use A–C on a B2 or mock service."))
        if self.mode == "b2" and (self._confirm is not True or confirm_rf is not True):
            raise ValueError("Confirm RF before live playback")
        ch = self.selected
        preview = MediaBridge(ch["sid"], card=card, tvtest_port=tvtest_port, lang=self.lang)
        return preview.live(if_hz=ch["if_hz"], tsid=ch["tsid"], port=self.port,
                            backend=self.mode, confirm_rf=confirm_rf)

    def monitor(self, seconds=10):
        """Only LIST and STATUS. Never tune, stop or subscribe to someone else's stream."""
        if self.mode != "monitor" or type(seconds) not in (int, float) or not 0 <= seconds <= 60:
            raise ValueError("Use monitor mode with 0..60 seconds")
        t = self._t
        show = _Output()
        key = None
        start = monotonic()
        with Tuner(self.port) as tv:
            while True:
                s = tv.status()
                elapsed = monotonic() - start
                if s["state"] != "playing":
                    msg = t("未接收，等候控制端选台。", "Waiting for a receiver session.")
                    show(_card(self._source, s["state"], s.get("reason") or msg))
                    key = None
                else:
                    identity = (s["session"], s["requested_if_hz"], s["tsid"], s["sid"])
                    if identity != key:
                        key = identity
                        current = dict(if_hz=key[1], tsid=key[2], sid=key[3])
                        matches = [c for c in tv.channels() if all(c[k]==v for k,v in current.items())]
                        from .stations import enrich
                        ch = enrich(matches)[0] if len(matches)==1 else dict(current, name=f"SID {key[3]}")
                    show(self._frame(ch, s, elapsed=elapsed, finished=elapsed>=seconds))
                if elapsed >= seconds:
                    return s
                sleep(min(0.5, seconds - elapsed))

    def receive(self, *, packets=8192, seconds=None, save_as=None):
        """Receive one multiplex; SID determines the A/V analysis, not a packet filter."""
        if self.mode == "monitor":
            raise ValueError("Monitor is read-only")
        if type(packets) is not int or not 1 <= packets <= 131072:
            raise ValueError("Expected 1..131072 packets")
        if seconds is not None and (self.mode=="offline" or type(seconds) not in (int,float)
                                    or not 1 <= seconds <= 60):
            raise ValueError("Use packets offline; timed service reads must be 1..60 seconds")
        t = self._t
        ch = self.selected
        show = _Output()
        self._active_pf = broadcast.PresentFollowing([ch])
        def consume(block):
            if out:
                out.write(block)
            self._active_pf.feed(block)
        def update(status, report, elapsed):
            show(self._frame(ch, status, report, elapsed))
        show(_card(self._source, ch["name"], _ident(ch), _note(t("等候第一批 TS…","Waiting for the first TS batch…"))))
        out = None
        try:
            if save_as is not None:
                out = open(save_as, "xb")
            if self.mode == "offline":
                start = monotonic()
                audit = transport.Transport(ch["sid"])
                for block in training.batches(ch, packets):
                    audit.feed(block)
                    consume(block)
                result = dict(channel=ch, live=None, stopped=None, ts=audit.report(), elapsed_s=monotonic()-start)
            else:
                result = lab.receive(if_hz=ch["if_hz"], tsid=ch["tsid"], sid=ch["sid"],
                                     port=self.port, backend=self.mode, confirm_rf=self._confirm,
                                     packets=packets, seconds=seconds, on_snapshot=update,
                                     on_block=consume)
                if not result["live"].get("locked") or result["live"]["state"] != "playing":
                    raise RuntimeError(result["live"].get("reason") or "Receiver stopped before final sample")
            if result["ts"]["tsid"] not in (None, ch["tsid"]):
                raise ValueError("Unexpected TS_ID in PAT")
            if out:
                out.close()
        except (Exception, KeyboardInterrupt) as exc:
            why = str(exc) or type(exc).__name__
            if out:
                why += t(" · 文件可能不完整。", " · File may be incomplete.")
            show(_card(self._source, t("接收中断","Reception interrupted"), why))
            raise
        finally:
            if out:
                out.close()
        result["now"],result["next"] = self._active_pf.pair(ch)
        show(self._frame(ch, result["live"], result["ts"], result["elapsed_s"],
                         end=result["stopped"], finished=True))
        return result
