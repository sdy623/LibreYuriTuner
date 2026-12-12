"""First-generation BS reception: plan -> B2 lock -> verified TS -> service."""
from dataclasses import dataclass, asdict
from pathlib import Path
import math
import struct
import time
from collections import deque
from contextlib import contextmanager
from types import SimpleNamespace
from psi import Tables

@dataclass(frozen=True)
class Carrier:
    source: str
    if_hz: int
    label: str = ''
    rf_hz: int = None
    lo_hz: int = None
    offset_hz: int = 0

    def __post_init__(self):
        if self.source not in ('wall','lnb','custom'):
            raise ValueError('B2 仅解调 ISDB-S；CATV 转调/QAM、地面波和 S3 不适用')
        if type(self.if_hz) is not int or not 70_000_000 <= self.if_hz <= 6_000_000_000:
            raise ValueError('IF 应为接收机可调的整数 Hz')
        if self.source=='lnb' and not (type(self.lo_hz) is int and self.lo_hz>0 and
                type(self.rf_hz) is int and self.rf_hz>self.lo_hz and
                self.rf_hz-self.lo_hz+self.offset_hz==self.if_hz):
            raise ValueError('仅支持低侧本振：IF = RF − LO + 修正量')

def plan(source='wall', *, lo_hz=10_678_000_000, frequencies=None, offset_hz=0):
    """Wall/custom numbers are IF; LNB numbers are RF, before downconversion."""
    if source not in ('wall','lnb','custom'):
        raise ValueError('先确认墙口是否直通 BS-IF。CATV 转调不是 B2 可解调的 ISDB-S。')
    if type(offset_hz) is not int:
        raise ValueError('频偏修正单位为整数 Hz')
    preset = frequencies is None
    if preset:
        if source=='custom':
            raise ValueError('请提供实际 IF 列表或 range')
        frequencies = [(11_727_480_000 if source=='lnb' else 1_049_480_000)+38_360_000*i for i in range(12)]
    result, seen = [],set()
    for i,hz in enumerate(frequencies):
        if i>=512 or type(hz) is not int:
            raise ValueError('一次最多 512 个整数 Hz 频点')
        if hz in seen:
            continue
        seen.add(hz)
        label = 'BS-{:02d}'.format(2*i+1) if preset else '自定义'
        if source=='lnb':
            result.append(Carrier(source,hz-lo_hz+offset_hz,label,hz,lo_hz,offset_hz))
        else:
            result.append(Carrier(source,hz+offset_hz,label,offset_hz=offset_hz))
    if not result:
        raise ValueError('扫描列表为空')
    return result

def _duration(n):
    if not math.isfinite(n) or not 0.05<=n<=600:
        raise ValueError('时间范围 0.05–600 秒')
    return n

class _Discovery:
    """Keep the beginning of a short capture until its first valid PAT."""
    def __init__(self, mode):
        self.tables = Tables(mode)
        self.early = deque(maxlen=4096)
        self.early_pids = []

    def feed(self, packet):
        t = self.tables
        if t.tsid is not None:
            t.feed(packet)
            return
        pid = ((packet[1] & 31) << 8) | packet[2]
        if pid not in (0, 1):
            self.early.append((pid, packet))
            return
        t.feed(packet)
        if t.tsid is not None:
            wanted = set(t.programs.values()) | {17}
            self.early_pids = sorted({pid for pid,_ in self.early if pid in wanted})
            for pid, data in self.early:
                if pid in wanted:
                    t.feed(data)
            self.early.clear()


class Tuner:
    """Borrow one Radio and one allocated DmaReceiver. No overlay reload."""
    def __init__(self,radio,rx,*,text_mode='arib'):
        self.radio,self.rx,self.text_mode=radio,rx,text_mode
        self.last={}

    @contextmanager
    def _run(self,c,tsid):
        rx=self.rx
        if rx.status()['run']:
            raise RuntimeError('请先停止现有接收，不抢占其他会话')
        self.last=dict(carrier=asdict(c),selected_tsid=tsid)
        rx.clear_queue()
        actual=self.radio.tune(c.if_hz)
        if actual['sample_rate_hz']!=40_000_000 or actual['requested_if_hz']!=c.if_hz:
            raise RuntimeError('射频回读与 B2 配置不一致')
        rx.select_tsid(tsid)
        self.last.update(radio=actual,read_packets=0,bad_packets=0,corrected=0,
                         sequence_omissions=0,superframe_ends=0)
        rx.start()
        started=time.monotonic()
        try:
            yield
        finally:
            try:
                self.last['elapsed_s']=time.monotonic()-started
                self.last['debug']=rx.debug_snapshot()
                self.last['status']=rx.status()
            finally:
                rx.stop()

    def _batches(self,seconds,*,poll_idle=False):
        deadline=time.monotonic()+seconds
        offline=getattr(self.radio,'mode',None)=='offline'
        while offline or time.monotonic()<deadline:
            batch=self.rx.read(512)
            if batch.packets:
                stats=self.last
                stats['read_packets']+=len(batch.packets)
                stats['bad_packets']+=sum(p.bad for p in batch.packets)
                stats['corrected']+=sum(p.corrected for p in batch.packets if not p.bad)
                stats['superframe_ends']+=sum(p.superframe_end for p in batch.packets)
                stats['sequence_omissions']+=batch.sequence_omissions
                yield batch.packets
            if getattr(self.rx,'replay_end',False):
                break
            if not batch.packets and not offline:
                if poll_idle:
                    yield ()
                time.sleep(0.002)

    def scan(self,carriers,dwell=1.5,progress=None):
        _duration(dwell)
        found,attempts=[],[]
        for c in carriers:
            tables,counts={},{}
            with self._run(c,None):
                for batch in self._batches(dwell):
                    for p in batch:
                        if p.bad:
                            continue
                        if p.tsid not in tables:
                            if len(tables)>=48:
                                raise RuntimeError('TS_ID 数异常，请检查输入或失锁')
                            tables[p.tsid]=_Discovery(self.text_mode)
                            counts[p.tsid]=0
                        counts[p.tsid]+=1
                        tables[p.tsid].feed(p.data)
            row=self.last
            row['locked']=bool(row['debug']['flags']&2)
            row['streams']=[]
            for tag,discovery in sorted(tables.items()):
                t=discovery.tables
                valid=t.tsid==tag
                services=t.services() if valid and row['locked'] else []
                row['streams'].append(dict(tsid=tag,pat_tsid=t.tsid,packets=counts[tag],psi=dict(t.stats),
                    early_pids=discovery.early_pids,missing_pmts=sorted(set(t.programs)-set(t.pmts)),
                    services=len(services),state='ok' if services else 'no_pat' if t.tsid is None
                    else 'tag_mismatch' if not valid else 'no_lock' if not row['locked'] else 'incomplete_pmt'))
                for item in services:
                    found.append(dict(carrier=asdict(c),actual_if_hz=row['radio']['if_hz'],**item))
            attempts.append(row)
            if progress:
                progress(row)
        return dict(schema=1,mode=self.radio.mode if hasattr(self.radio,'mode') else 'hardware',
                    attempts=attempts,channels=found)

    def receive(self,channel,write,*,seconds=2.0,acquire=2.0):
        """Reacquire the chosen service, never write a different TS or stale queue."""
        _duration(seconds)
        _duration(acquire)
        c=Carrier(**channel['carrier'])
        tag,sid=channel['tsid'],channel['service_id']
        discovery=_Discovery(self.text_mode)
        t=discovery.tables
        n=0
        with self._run(c,tag):
            selector=None
            end=None
            # Keep a bounded pre-roll for a PMT/SDT arriving after the first video GOP.
            preroll=deque(maxlen=4096)
            start=time.monotonic()
            for batch in self._batches(acquire+seconds,poll_idle=True):
                live=getattr(self.radio,'mode',None)!='offline'
                if live and end is None and time.monotonic()>=start+acquire:
                    break
                if live and end is not None and time.monotonic()>=end:
                    break
                if not batch and selector is None:
                    continue
                buf=bytearray()
                locked=self.rx.status()['locked']
                if selector is not None and not locked:
                    raise RuntimeError('录制中失锁；已停止，请检查诊断后重扫')
                for p in batch:
                    if p.tsid!=tag:
                        raise RuntimeError('FPGA 输出了其他 TS_ID，已停止')
                    if p.bad:
                        continue
                    if selector is None:
                        preroll.append(p.data)
                        discovery.feed(p.data)
                        if t.tsid is not None and t.tsid!=tag:
                            raise RuntimeError('PAT 与硬件 TS_ID 不符')
                        if sid not in t.pmts or not locked:
                            continue
                        if channel.get('original_network_id') is not None and t.onid!=channel['original_network_id']:
                            continue
                        selector=t.select(sid)
                        end=time.monotonic()+seconds
                        for packet in preroll:
                            buf.extend(selector.feed(packet))
                        preroll.clear()
                        continue
                    buf.extend(selector.feed(p.data))
                    if (channel.get('original_network_id') is not None and
                            selector.tables.onid != channel['original_network_id']):
                        raise RuntimeError('录制中网络标识改变；已停止，请重新搜台')
                if buf:
                    write(bytes(buf))
                    n+=len(buf)//188
            if selector is None or not n:
                raise RuntimeError('未重新锁定目标节目或表不完整，请延长驻留并重扫')
        self.last.update(service_id=sid,output_packets=n)
        return self.last

    def capture(self, carrier, write, *, seconds=1.0, tsid=None):
        """Save tagged records in the RTL fixture format, not native DDR order."""
        _duration(seconds)
        n=0
        with self._run(carrier,tsid):
            for batch in self._batches(seconds):
                if tsid is not None and any(p.tsid!=tsid for p in batch):
                    raise RuntimeError('抓取中 TS_ID 不符')
                write(b''.join(struct.pack('<II188s',p.sequence,p.tuser,p.data) for p in batch))
                n+=len(batch)
        # A completed zero-packet window is a useful RF diagnostic. Preserve
        # its status with the empty file; never interpret a bare empty file.
        self.last.update(records=n,capture_state='records' if n else 'empty_window')
        return self.last

    def record(self,channel,path,**timing):
        with Path(path).open('xb') as f:
            return self.receive(channel,f.write,**timing)

class Replay:
    """Stream tagged RTL records. The assigned IF and lock are virtual."""
    mode='offline'
    sample_if=1_049_480_000
    record=struct.Struct('<II188s')

    def __init__(self,path,*,if_hz=None,end_flags=None,expected_records=None):
        self.path=Path(path)
        size=self.path.stat().st_size
        if expected_records is not None and size!=expected_records*self.record.size:
            raise ValueError('记录文件长度与采集结果不匹配')
        if size % self.record.size or (not size and (expected_records!=0 or end_flags is None)):
            raise ValueError('需要非空 B2 records.bin，每条 196 字节，不是裸 TS 或 IQ')
        self.end_flags=end_flags
        self.total=size//self.record.size
        if if_hz is not None:
            self.sample_if=Carrier('custom',if_hz).if_hz
        self.running=False
        self.frequency=None
        self.filter=None
        self._file=None
        self.clear_queue()

    @staticmethod
    def _decode(s,u,p):
        if u & ~0x7fffff or p[0]!=0x47:
            raise ValueError('B2 标签或 TS 同步字节错误，请检查记录格式')
        return SimpleNamespace(sequence=s,tuser=u,tsid=u&65535,bad=bool(u&65536),
            corrected=(u>>17)&15,superframe_end=bool(u&(1<<22)),data=p)

    @property
    def rows(self):
        return [self._decode(*r) for r in self.record.iter_unpack(self.path.read_bytes())]

    def tune(self,if_hz):
        assert not self.running
        self.frequency=if_hz
        return dict(if_hz=if_hz,requested_if_hz=if_hz,sample_rate_hz=40000000,simulated=True)
    def select_tsid(self,value):
        self.filter=value
    def clear_queue(self):
        assert not self.running
        self.accepted=self.filtered=0
        self.previous=None
        self.replay_end=False
    def start(self):
        self.replay_end=self.frequency!=self.sample_if
        if not self.replay_end:
            self._file=self.path.open('rb')
        self.running=True
    def stop(self):
        if self._file:
            self._file.close()
            self._file=None
        self.running=False
    def status(self):
        match=self.running and self.frequency==self.sample_if
        return dict(run=self.running,locked=bool(match and
                    (self.end_flags is None or self.end_flags & 2)))
    def debug_snapshot(self):
        # At the assigned IF use the recorded end state, not packet count.
        flags=(self.end_flags if self.end_flags is not None else 3) if self.frequency==self.sample_if else 1
        return dict(flags=flags,
                    accepted=self.accepted,filtered=self.filtered)
    def read(self,limit):
        assert self.running
        items=[]
        omissions=0
        if not self.replay_end:
            data=self._file.read(limit*self.record.size)
            self.replay_end=self._file.tell()>=self.total*self.record.size
            for row in self.record.iter_unpack(data):
                p=self._decode(*row)
                if self.filter is not None and p.tsid!=self.filter:
                    self.filtered+=1
                    continue
                if self.previous is not None:
                    omissions+=(p.sequence-self.previous-1)&0xffffffff
                self.previous=p.sequence
                items.append(p)
            self.accepted+=len(items)
        return SimpleNamespace(packets=items,sequence_omissions=omissions)
