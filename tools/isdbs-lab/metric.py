"""TC8PSK branch correlations in isdbs-phy order, one register of latency."""
import argparse
import csv
import random
import struct
from pathlib import Path

from amaranth import Elaboratable, Module, Signal, signed
from amaranth.back import rtlil
from amaranth.sim import Simulator


class Metric(Elaboratable):
    def __init__(self):
        self.i = Signal(signed(12))
        self.q = Signal(signed(12))
        self.valid = Signal()
        self.out_valid = Signal()
        self.mag = [Signal(12, name=f"m{k}") for k in range(4)]
        self.c2 = Signal(4)

    def elaborate(self, platform):
        m = Module()
        # XY = C0,C1: +I, 135 degrees, 45 degrees, +Q. No shared SNR divisor.
        for k, v in enumerate((self.i, self.q-self.i, self.i+self.q, self.q)):
            # Extend before abs: abs(-4096) must not wrap.
            a = Signal(signed(14))
            m.d.comb += a.eq(v)
            mag = abs(a)
            if k in (1, 2):
                mag = (mag * 23170 + 16384) >> 15
            m.d.sync += [self.mag[k].eq(mag), self.c2[k].eq(a < 0)]
        m.d.sync += self.out_valid.eq(self.valid)
        return m


def vectors(folder):
    rng = random.Random(804)
    for i in (-2048,-1,0,1,2047):
        for q in (-2048,-1,0,1,2047):
            yield i,q,None
    for _ in range(4096):
        yield rng.randrange(-2048,2048), rng.randrange(-2048,2048), None
    with (folder/"tc8psk-branches.csv").open() as fp:
        rows = list(csv.DictReader(fp))
    branch = {(int(r["state"]),int(r["b1"]),int(r["b0"])):r for r in rows}
    assert len(branch)==256
    for r in rows:
        yield round(float(r["i"])*1024),round(float(r["q"])*1024),r
    for w,word in (("w2",0xA340),("w3",0x5CBF)):
        state=int(f"{word&63:06b}"[::-1],2)
        data=(folder/f"tc8psk-{w}-input.bin").read_bytes()
        pts=(folder/f"tc8psk-{w}-symbols.cf64le").read_bytes()
        assert len(pts)==38976*16 and len(data)==9744
        for k,(i,q) in enumerate(struct.iter_unpack("<dd",pts)):
            pair=(data[k//4]>>(6-2*(k%4)))&3
            r=branch[state,pair>>1,pair&1]
            state=int(r["next_state"])
            yield round(i*1024),round(q*1024),r


def simulate(top, folder):
    sim=Simulator(top)
    sim.add_clock(1e-8)

    async def bench(ctx):
        maximum=0
        selected=0
        for n,(i,q,r) in enumerate(vectors(folder),1):
            if n%113==0:
                ctx.set(top.valid,0)
                await ctx.tick()
                assert not ctx.get(top.out_valid)
            ctx.set(top.i,i)
            ctx.set(top.q,q)
            ctx.set(top.valid,1)
            await ctx.tick()
            assert ctx.get(top.out_valid)
            m=[ctx.get(v) for v in top.mag]
            signs=ctx.get(top.c2)
            for k,v in enumerate((i,q-i,i+q,q)):
                scale = 23170 if k in (1,2) else 32768
                assert m[k]==(abs(v)*scale+16384)//32768
                assert (signs>>k)&1 == int(v<0)
                maximum=max(maximum,abs(m[k]-abs(v)/(2**0.5 if k in (1,2) else 1)))
            if r:
                j=2*int(r["c0"])+int(r["c1"])
                assert m.index(max(m))==j and (signs>>j)&1==int(r["b1"]), (n,r,m,signs)
                selected+=1
        print(f"PASS input={n} oracle_symbols={selected} max_abs_error_lsb={maximum:.6f}")

    sim.add_testbench(bench)
    sim.run()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("--emit",action="store_true")
    args=parser.parse_args()
    top=Metric()
    if args.emit:
        ports=[top.i,top.q,top.valid,top.out_valid,*top.mag,top.c2]
        (args.folder/"metric.il").write_text(rtlil.convert(top,name="metric",ports=ports),newline="\n")
    else:
        simulate(top,args.folder)
