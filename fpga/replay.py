"""One continuous B2 simulation; per-batch drain of its DDR ring using the PS driver."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import sys
import time

from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools/isdbs-b2/first-picture/ps'))
from isdb_dma import DmaReceiver

class _Bus:
    def __init__(self,proc):
        self.proc = proc

    def command(self,command):
        print(command,file=self.proc.stdin,flush=True)
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError('RTL stopped at '+command)
        return line

    def read(self,address):
        return int(self.command('r %d' % address))

    def write(self,address,value):
        self.command('w %d %d' % (address,value))


class _Buffer:
    physical_address = 0x10000000
    nbytes = 32768*196
    shape = (32768*49,)
    dtype = SimpleNamespace(kind='u',itemsize=4,byteorder='=',isnative=True)
    flags = SimpleNamespace(c_contiguous=True)

    def __init__(self,bus,first=0,last=32768*49):
        self.bus,self.first,self.last = bus,first,last

    def __getitem__(self,key):
        if not isinstance(key,slice) or key.step not in (None,1):
            raise ValueError('DDR view requires a contiguous slice')
        return _Buffer(self.bus,self.first+(key.start or 0),self.first+key.stop)

    def copy(self):
        words = list(map(int,self.bus.command('m %d %d' % (self.first,self.last-self.first)).split()))
        if len(words)!=self.last-self.first:
            raise RuntimeError('Truncated simulated DDR response')
        return words

    def flush(self):
        pass

    def invalidate(self):
        pass


def run(iq,output,build):
    meta=json.loads(iq.with_suffix('.sigmf-meta').read_text(encoding='utf-8'))['global']
    size=iq.stat().st_size
    if meta['core:datatype']!='ci16_le' or meta['core:sample_rate']!=40000000 or not size or size%4:raise ValueError('40 MS/s ci16_le required')
    samples=size//4; output.mkdir(exist_ok=False)
    sim=ROOT/'fpga/top-s'
    exe=build.resolve()/'isdb_pynq/Visdb_pynq'
    t=time.monotonic(); count=0;prev=None;gaps=0
    with (output/'rtl.log').open('x') as log,(output/'records.bin').open('xb') as records,subprocess.Popen(
        [str(exe),str(iq.resolve())],cwd=sim,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,text=True) as proc:
        bus=_Bus(proc); rx=DmaReceiver(bus)
        def drain():
            nonlocal count,prev,gaps
            rows=rx.read(32768).packets
            for p in rows:
                if prev is not None and (p.sequence-prev)&0xffffffff!=1:gaps+=1
                prev=p.sequence
            records.write(b''.join(struct.pack('<II188s',p.sequence,p.tuser,p.data) for p in rows))
            count+=len(rows)
        try:
            rx.attach_buffer(_Buffer(bus))
            rx.select_tsid(None);rx.start()
            while True:
                bus.command('s 1000000'); drain()
                cycles=int(bus.command('c 0')); consumed=int(bus.command('n 0'))
                if cycles//20000000!=(cycles-1000000)//20000000 or cycles<1100000:
                    print(json.dumps(dict(samples=consumed,packets=count,elapsed_s=round(time.monotonic()-t,1))),flush=True)
                if consumed==samples and cycles>=samples*2+300000:break
                if cycles>2*samples+2000000:raise RuntimeError('IQ clock stalled')
            snapshot=rx.debug_snapshot()
            axi=dict(zip(('bursts','words','aw_stalls','w_stalls'),map(int,bus.command('z 0').split())))
            rx.stop();drain();rx.close()
        finally:
            proc.stdin.close()
            if proc.wait(timeout=15):raise RuntimeError('RTL exited unsuccessfully')
    (output/'results.json').write_text(json.dumps(dict(mode='continuous-iq-rtl',samples=consumed,
        input_duration_seconds=samples/40000000,cycles=cycles,packets=count,sequence_gap_events=gaps,
        snapshot=snapshot,axi=axi,elapsed_seconds=time.monotonic()-t,hardware_validated=False),indent=2))
if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('iq',type=Path);a.add_argument('output',type=Path)
    a.add_argument('build',type=Path)
    args=a.parse_args();run(args.iq,args.output,args.build)
