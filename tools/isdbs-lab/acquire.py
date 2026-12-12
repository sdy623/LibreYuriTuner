"""Streaming first-generation ISDB-S header acquisition.

The two 20-symbol coded tails, 160 symbols apart, jointly qualify a header.
W1 determines phase quadrant; W2/W3 polarity determines superframe position.
A 256-symbol delay retains the entire header, with unchanged IQ and cadence.
This bounded, strong-signal detector is not the Rust 808-pilot weak-signal search.
"""
from amaranth import Elaboratable, Module, Signal, Cat, Mux, signed
from amaranth.lib.memory import Memory

FRAME = 39936
DELAY = 256

def tree(xs):
    while len(xs)>1:
        xs=[xs[j]+xs[j+1] if j+1<len(xs) else xs[j] for j in range(0,len(xs),2)]
    return xs[0]

def absolute(x):
    return Mux(x<0,-x,x)

class Acquire(Elaboratable):
    def __init__(self):
        self.iv,self.abort=Signal(),Signal()
        self.i,self.q=Signal(signed(16)),Signal(signed(16))
        self.ov=Signal()
        self.oi,self.oq=Signal(signed(16)),Signal(signed(16))
        self.pos,self.frame=Signal(range(FRAME)),Signal(3)
        self.locked,self.lost=Signal(),Signal()
        self.acquisitions,self.losses=Signal(32),Signal(32)
        # Correlation observation, valid on iv; not configuration inputs.
        self.hit,self.w2=Signal(),Signal()

    def elaborate(self,platform):
        m=Module()
        hi=[Signal(signed(16),name=f"hi{j}") for j in range(19)]
        hq=[Signal(signed(16),name=f"hq{j}") for j in range(19)]
        xi=list(reversed(hi))+[self.i]
        xq=list(reversed(hq))+[self.q]
        power=Signal(22)
        m.d.comb += power.eq(tree([absolute(x) for x in xi+xq]))
        corr=[]
        for k,word in enumerate([0xecd28,0x0b677]):
            signs=[1-2*((word>>(19-j))&1) for j in range(20)]
            a,b=Signal(signed(22),name=f"ci{k}"),Signal(signed(22),name=f"cq{k}")
            m.d.comb += [a.eq(tree([x if s==1 else -x for x,s in zip(xi,signs)])),
                         b.eq(tree([x if s==1 else -x for x,s in zip(xq,signs)]))]
            corr.append((a,b))
        quality=[]
        for k,(a,b) in enumerate(corr):
            ok=Signal(name=f"quality{k}")
            m.d.comb += ok.eq((power>1024) & ((absolute(a)+absolute(b))*8>=power*7))
            quality.append(ok)
        warm=Signal(range(21))
        valid,sign,axis=Signal(160),Signal(160),Signal(160)
        a,b=corr[0]
        a2,b2=corr[1]
        chooseq=absolute(b)>absolute(a)
        m.d.comb += [self.hit.eq(valid[159]&quality[1]),
                     self.w2.eq(sign[159]==Mux(axis[159],b2<0,a2<0))]
        ram=Memory(shape=32,depth=512,init=[])
        m.submodules.samples=ram
        wr=ram.write_port()
        rd=ram.read_port(domain="sync")
        ptr=Signal(9)
        m.d.comb += [wr.addr.eq(ptr),wr.data.eq(Cat(self.i,self.q)),wr.en.eq(self.iv & ~self.abort),
                     rd.addr.eq(ptr-DELAY),rd.en.eq(self.iv & ~self.abort),
                     self.oi.eq(rd.data[:16]),self.oq.eq(rd.data[16:])]
        wait=Signal(range(66))
        remaining=Signal(range(FRAME+1))
        expect=Signal(3)
        opos=Signal(range(FRAME))
        oframe=Signal(3)
        wrong=(self.hit & ((remaining!=1) | (self.w2!=(expect==0))))
        missing=(remaining==1)&~self.hit
        drop=self.locked & (wrong|missing)
        m.d.sync += [self.ov.eq(0),self.lost.eq(0)]
        with m.If(self.abort):
            m.d.sync += [self.locked.eq(0),wait.eq(0),warm.eq(0),valid.eq(0),
                         ptr.eq(0),opos.eq(0),oframe.eq(0),remaining.eq(0),expect.eq(0)]
        with m.Elif(self.iv):
            m.d.sync += ptr.eq(ptr+1)
            for j in range(19):
                m.d.sync += [hi[j].eq(self.i if j==0 else hi[j-1]),hq[j].eq(self.q if j==0 else hq[j-1])]
            with m.If(warm<20):
                m.d.sync += warm.eq(warm+1)
            m.d.sync += [valid.eq(Cat(quality[0]&(warm>=19),valid[:159])),
                         sign.eq(Cat(Mux(chooseq,b<0,a<0),sign[:159])),
                         axis.eq(Cat(chooseq,axis[:159]))]
            with m.If(drop):
                m.d.sync += [self.locked.eq(0),self.lost.eq(1),self.losses.eq(self.losses+1),wait.eq(0)]
            # Reacquire on this very W2, even if it was the event that lost lock.
            with m.If((~self.locked | drop)&self.hit&self.w2):
                m.d.sync += [self.locked.eq(1),wait.eq(65),remaining.eq(FRAME),
                             expect.eq(1),opos.eq(0),oframe.eq(0),
                             self.acquisitions.eq(self.acquisitions+1)]
            with m.Elif(self.locked & ~drop):
                with m.If(remaining==1):
                    m.d.sync += [remaining.eq(FRAME),expect.eq(expect+1)]
                with m.Else():
                    m.d.sync += remaining.eq(remaining-1)
                with m.If(wait>1):
                    m.d.sync += wait.eq(wait-1)
                with m.Else():
                    m.d.sync += [wait.eq(0),self.ov.eq(1),self.pos.eq(opos),self.frame.eq(oframe)]
                    with m.If(opos==FRAME-1):
                        m.d.sync += [opos.eq(0),oframe.eq(oframe+1)]
                    with m.Else():
                        m.d.sync += opos.eq(opos+1)
        return m
