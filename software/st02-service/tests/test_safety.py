"""ST-02 offline invariants: ABI gate, pending journal and scratch pin lifecycle."""
from contextlib import nullcontext
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
PS=HERE.parent
sys.path[:0]=[str(PS/"board"),str(HERE),
              str(PS.parents[1]/"tools/isdbs-b2/first-picture/ps")]
import stworker as worker
from fixture_worker import FixtureDma
from fixture import mux
from transaction import Switch, Stop
from t_stream import MediaError,TsRing
from dma_st import BUFFER_BYTES,TOTAL_WORDS,DmaReceiver,HardwareMismatch


def blocked(fn, cls, msg):
    try:
        fn()
    except cls as error:
        assert msg in str(error),(msg,error)
    else:
        raise AssertionError("expected rejection "+msg)


class Bus:
    def __init__(self, *, shell=0x54534632, mode=1, scratch=0x1000000):
        self.r={0x408:0x44465831,0x420:shell,0:0x49534442,4:0x10000,0x400:mode,
                0x404:4|mode,8:mode,12:40_000_000 if mode==1 else 8_126_983,
                0x40:0x54535232 if mode==1 else 0x54535432,0x44:32768,
                0x300:0x53594d31 if mode==1 else 0,0x424:scratch if mode==2 else 0}
        self.writes=[]
        self.busy=False
        self.drain_when_tail_released=False
    def read(self,a):
        return (int(self.busy)*2 if a==0x204 else 0)|self.r.get(a,0)
    def write(self,a,data):
        self.writes.append((a,data))
        if a==0x204 and data==2:
            for pos in (0x200,0x204,0x48,0x4c,0x5c,0x428):
                self.r[pos]=0
        else:
            self.r[a]=data
        if a==0x4c and self.drain_when_tail_released:
            assert not self.r.get(0x10,0),"producer must already be stopped"
            assert self.r.get(0x204)==1,"DMA must stay enabled for last FIFO write"
            self.busy=False
            self.r[0x5c]=0


class Manager:
    def require_session(self,id): assert id=="fixture"
    def state(self):return "operating"
    def flags(self):return 0


def compatible():
    old=Bus(shell=0x54534631)
    wrong=Bus(mode=2,scratch=0)
    good=Bus(mode=2)
    image=SimpleNamespace(full_id="fixture")
    blocked(lambda:Switch(old,Manager(),image,resume="s"),Stop,"TSF2")
    blocked(lambda:Switch(wrong,Manager(),image,resume="t"),Stop,"resume")
    blocked(lambda:DmaReceiver(wrong),HardwareMismatch,"TSF2/TST2")
    assert not old.writes and not wrong.writes
    assert Switch(good,Manager(),image,resume="t").mode=="t" and not good.writes
    print("PASS old TSF1 and wrong scratch size fail closed before any write")


def failed_partial():
    ctrl=object.__new__(worker.Controller)
    ctrl.mode="s";ctrl.iiod_stopped=False;ctrl.poisoned=False;ctrl.boot="here"
    ctrl.tree=object();ctrl.images=SimpleNamespace(full_id="fixture")
    ctrl.board=SimpleNamespace(require_idle=lambda:None)
    ctrl.exclusive=lambda:None
    records=[]; system=[]
    def run(*cmd):
        assert cmd[:2]==("systemctl","stop"),cmd
        system.append(cmd)
    def put(tree,path,raw,**meta):
        records.append(json.loads(raw))
    def program(mode):
        assert mode=="t"
        raise Stop("manager failed")
    ctrl.ready=lambda *args:(SimpleNamespace(switch=program),None)
    ctrl.iiod=lambda:"inactive" if system else "active"
    with patch.object(worker,"lock",lambda *a:nullcontext(42)),\
         patch.object(worker,"MMIO",lambda:nullcontext(None)),\
         patch.object(worker,"put",put),patch.object(worker,"run",run):
        blocked(lambda:ctrl.switch("t"),Stop,"manager failed")
        assert len(records)==len(system)==1 and records[0]["state"]=="pending"
        assert ctrl.poisoned and ctrl.iiod_stopped
        blocked(lambda:ctrl.switch("s"),Stop,"blocked")
        assert len(records)==len(system)==1
    print("PASS failed partial stays pending without another firmware write or iiod restart")


def fix_hwh():
    class AtSwitch(Exception):
        pass

    xml=('<SYSTEM><MODULE MODTYPE="isdb_pynq" INSTANCE="isdb_pynq_0"><PARAMETERS>'
         '<PARAMETER NAME="IS_S" VALUE="1"/><PARAMETER NAME="STREAM_VERSION" VALUE="2"/>'
         '</PARAMETERS></MODULE><MEMRANGE INSTANCE="isdb_pynq_0" MEMTYPE="REGISTER" '
         'BASEVALUE="0x43c00000" HIGHVALUE="0x43c00fff"/></SYSTEM>')
    with TemporaryDirectory() as folder:
        root=Path(folder).resolve()
        hwh=root/worker.HWH
        hwh.parent.mkdir(parents=True)
        hwh.write_text(xml,encoding="ascii")
        events=[]
        def check(tree, entries):
            assert tree.root==root and entries=={worker.HWH:"fixture"}
            events.append("checked")
        def switch(mode):
            assert mode=="t" and events==["checked","close_sat","close_t"]
            raise AtSwitch("inside mocked switch")
        h=object.__new__(worker.Hardware)
        h.terminal=False
        h.sat=SimpleNamespace(close=lambda:events.append("close_sat"))
        h.close_t=lambda:events.append("close_t")
        h.ctl=SimpleNamespace(tree=SimpleNamespace(root=root),hwh_digest="fixture",switch=switch)
        with patch.object(worker,"check_files",check):
            blocked(lambda:h.tune_t(100000000,1),AtSwitch,"mocked switch")
            events.clear()
            hwh.write_text(xml.replace("0x43c00000","0x43c01000").replace("0x43c00fff","0x43c01fff"),encoding="ascii")
            blocked(lambda:h.tune_t(100000000,1),Stop,"aperture")
            assert events==["checked"],events
    print("PASS Fix-01 reads an absolute HWH before touching either mode; wrong MMIO aperture never switches")


class Buffer:
    def __init__(self,base,words):
        self.physical_address=base
        self.shape=(words,)
        self.nbytes=4*words
        self.dtype=SimpleNamespace(kind="u",itemsize=4,isnative=True)
        self.flags=SimpleNamespace(c_contiguous=True)
        self.flushed=0
        self.freed=0
    def flush(self):self.flushed+=1
    def invalidate(self):pass
    def freebuffer(self):self.freed+=1


def scratch():
    assert BUFFER_BYTES==0x1620000 and TOTAL_WORDS==0x588000
    bus=Bus(mode=2)
    d=DmaReceiver(bus)
    high=Buffer(0x3e9e1000,TOTAL_WORDS)
    short=Buffer(0x3e9e0000,32768*49)
    blocked(lambda:d.attach_buffer(high),ValueError,"aligned")
    blocked(lambda:d.attach_buffer(short),ValueError,"contiguous")
    assert not bus.writes
    chosen=Buffer(0x3e9e0000,TOTAL_WORDS)
    def alloc(*,shape,dtype):
        assert shape==(TOTAL_WORDS,) and dtype=="u4"
        return chosen
    d.allocate_buffer(allocator=alloc)
    assert bus.read(0x200)==chosen.physical_address and chosen.flushed==1
    bus.r[0x10]=1
    bus.r[0x204]=1
    bus.r[0x5c]=4
    bus.busy=True
    pos=len(bus.writes)
    blocked(lambda:d.stop(timeout=0),TimeoutError,"remains pinned")
    assert bus.writes[pos:]==[(0x10,0)]
    blocked(lambda:d.close(timeout=0),TimeoutError,"remains pinned")
    assert chosen.freed==0 and bus.read(0x200)==chosen.physical_address
    assert not any(w==(0x204,2) for w in bus.writes[2:]),bus.writes
    bus.r[0x428]=1
    bus.r[0x48]=32768
    bus.drain_when_tail_released=True
    pos=len(bus.writes)
    d.close()
    assert bus.writes[pos:pos+5]==[(0x10,0),(0x4c,32768),(0x204,0),(0x18,2),(0x204,2)]
    assert chosen.freed==1 and not bus.read(0x200) and not bus.read(0x428)
    print("PASS contiguous ring and max base; direct stop RUN-first; explicit close discards only full ring, then AXI idle, disable, clear, free")


def records():
    original=mux()
    f=FixtureDma(original,pace=False)
    try:
        f.publish()
        got=[]
        ring=TsRing(f)
        f.buffer[188]=1  # nonzero T tag
        blocked(lambda:ring.step(got.append),MediaError,"sequence")
        assert f._tail==0 and not got and not f.advances
        f.buffer[188]=0
        def send_fail(data):raise RuntimeError("blocked pipe")
        blocked(lambda:ring.step(send_fail),RuntimeError,"blocked pipe")
        assert f._tail==0 and not f.advances
        assert ring.step(got.append) and f._tail==512
        assert b"".join(got)==original[:512*188]
        f.publish()
        f.fault_at=f.offset
        blocked(lambda:ring.step(got.append),MediaError,"media error")
        assert f._tail==512
        f.scratch_busy=True
        blocked(lambda:ring.drain(timeout=0),TimeoutError,"scratch")
        assert f.dma==1
        f.scratch_busy=False
        assert ring.drain()[0]==f.offset==f._tail and not f.dma
    finally:
        f.close()
    print("PASS malformed TST2 and pipe failure retain tail; media abort discards only during drain")


compatible()
failed_partial()
fix_hwh()
scratch()
records()
