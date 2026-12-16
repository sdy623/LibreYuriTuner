"""Synthetic BS and terrestrial streams through the production TST2 consumer."""
from io import BytesIO
import os
from pathlib import Path
import struct
import sys
import time
from threading import RLock

HERE=Path(__file__).resolve().parent
PS=HERE.parent
ROOT=PS.parents[1]
sys.path[:0]=[str(HERE),str(PS/"board"),str(ROOT/"tools/isdbs-b2/service/board")]
from stloop import main
from t_stream import MediaError, TsRing, RECORD, PACKET, CAPACITY
sys.path.insert(0,str(ROOT/"tools/isdbs-b2/service/board"))
from demo_worker import Demo
from fixture import RF, mux

META=struct.Struct("<II")
RATE=20_000


class BufferRange(bytes):
    def invalidate(self):
        pass


class FixtureDma:
    """Simulated published ring head; TS input is unmodified, metadata is synthetic."""
    def __init__(self,source,*,pace=True,fault_at=None):
        self.data=BytesIO(source)
        n=len(source)
        assert n and n%PACKET==0
        self.count=n//PACKET
        self.buffer=bytearray(CAPACITY*RECORD)
        self._buffer=self._mmio=self
        self._guard=RLock()
        self.offset=self._tail=0
        self._epoch=1
        self.now=time.monotonic()
        self.pace=pace
        self.running=True
        self.dma=1
        self.scratch_busy=False
        self.fault_at=fault_at
        self.advances=[]

    def publish(self):
        if not self.running:
            return
        due=int((time.monotonic()-self.now)*RATE) if self.pace else self._tail+512
        n=min(self.count,due,self._tail+4096)-self.offset
        if n>0:
            start=self.offset%CAPACITY
            n=min(n,CAPACITY-start)
            raw=self.data.read(n*PACKET)
            assert len(raw)==n*PACKET
            for i in range(n):
                p=(start+i)*RECORD
                self.buffer[p:p+PACKET]=raw[i*PACKET:(i+1)*PACKET]
                META.pack_into(self.buffer,p+PACKET,0,(self.offset+i)&0xffffffff)
            self.offset+=n

    def _read(self,a):
        table={0x10:int(self.running),0x48:self.offset,0x4c:self._tail,0x64:self.offset,
               0x204:self.dma|int(self.scratch_busy)*2,
               0x428:int(self.fault_at is not None and self.offset>=self.fault_at)}
        return table.get(a,0)

    def __getitem__(self,index):
        assert index.stop<=CAPACITY*49,"scratch must not be read"
        return BufferRange(self.buffer[index.start*4:index.stop*4])

    def _check_consumer(self,epoch,tail):
        assert epoch==self._epoch and 0<=tail<=self.offset

    def write(self,a,v):
        if a==0x4c:
            self.advances.append(v)
        elif a==0x10 and not v:
            self.running=False
        else:
            raise AssertionError((a,v))

    def stop(self,timeout):
        if self.scratch_busy:
            raise AssertionError("test unexpectedly stopped busy writer")
        self.dma=0

    def close(self):
        self.data.close()


class Worker:
    def __init__(self,emit):
        self.emit=emit
        self.s=Demo(emit)
        self.dma=self.ring=None
        self.active=self.emitted=self.failed_t=False
        self.mode="s"

    @property
    def running(self):
        return self.active or self.s.running

    def failed(self):
        pass

    def switch(self,hz,tsid,epoch):
        return self.s.switch(hz,tsid,epoch) if self.mode=="s" else None

    def tune(self,hz,tsid):
        self.close()
        return self.s.tune(hz,tsid)

    def tune_t(self,hz,tsid):
        if hz!=RF:
            raise ValueError("the mock has one virtual terrestrial RF value")
        self.close()
        self.mode="t"
        inject=os.getenv("YURI_T_FAULT_AFTER")
        self.dma=FixtureDma(mux(),fault_at=int(inject) if inject is not None else None)
        self.ring=TsRing(self.dma)
        self.active=True
        return hz

    def _fifo(self):
        q=self.dma
        return (q.offset,q._tail,0,0,0,0,q.offset,0)

    def status(self):
        if not self.active:
            return self.s.status()
        vals=(1,3 if self.emitted else 1,0,0,0,0,self.dma.offset,*self._fifo(),0,0,0,0,0)
        self.emit(b"S",(" ".join(map(str,vals))+" nan nan").encode())
        return self.emitted

    def step(self):
        if not self.active:
            return self.s.step()
        if self.failed_t:
            return False
        self.dma.publish()
        try:
            progress=self.ring.step(lambda data:self.emit(b"T",data))
        except MediaError:
            self.failed_t=True
            self.emit(b"Z")
            return False
        self.emitted |= progress
        return progress

    def stop(self):
        if not self.active:
            return self.s.stop()
        self.status()
        fifo=self.ring.drain()
        self.emit(b"F"," ".join(map(str,fifo)).encode())
        self.active=False

    def close(self):
        self.s.close()
        if self.dma:
            self.dma.close()
        self.dma=self.ring=None
        self.mode="s"
        self.active=self.emitted=self.failed_t=False


if __name__=="__main__":
    if sys.argv[1:]:
        raise SystemExit("fixture worker is mock only")
    sys.exit(main(Worker))
