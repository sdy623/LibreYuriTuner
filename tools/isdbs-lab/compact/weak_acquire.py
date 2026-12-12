"""Pipelined, rotation-invariant ISDB-S two-tail acquisition.

Each tail requires normalized coherent energy >= 0.4, except the first
W1 windows during history fill (>= 0.375, still paired with a full W2).
Initial polarity has a +/-82.87 degree confidence cone; locked classification
tracks the complex tail-to-tail phase. Four valid-symbol detector stages plus
252-symbol replay RAM preserve the original 256-symbol external delay.
"""
from amaranth import Elaboratable, Module, Signal, Cat, Mux, signed
from amaranth.lib.memory import Memory
from acquire import tree, absolute

FRAME, DELAY = 39936, 256


class WeakAcquire(Elaboratable):
    def __init__(self):
        self.iv, self.abort = Signal(), Signal()
        self.i, self.q = Signal(signed(16)), Signal(signed(16))
        self.ov = Signal()
        self.oi, self.oq = Signal(signed(16)), Signal(signed(16))
        self.pos, self.frame = Signal(range(FRAME)), Signal(3)
        self.locked, self.lost = Signal(), Signal()
        self.acquisitions, self.losses = Signal(32), Signal(32)
        self.hit, self.w2 = Signal(), Signal()

    def elaborate(self, platform):
        m = Module()
        ii, qq = self.i[4:].as_signed(), self.q[4:].as_signed()
        hi = [Signal(signed(12), name=f'hi{j}') for j in range(20)]
        hq = [Signal(signed(12), name=f'hq{j}') for j in range(20)]
        xi, xq = list(reversed(hi[:19]))+[ii], list(reversed(hq[:19]))+[qq]
        energy, power = Signal(28), Signal(28)
        warm, fill = Signal(range(21)), Signal(range(5))
        history = Signal(range(182))
        # Delay each already computed power; no repeated squares of old IQ.
        # warm gates uninitialised SRLs until all twenty entries are replaced.
        instantaneous = Signal(24)
        past = [Signal(24,reset_less=True,name=f"power{j}") for j in range(20)]
        m.d.comb += [instantaneous.eq(ii*ii+qq*qq),
                     power.eq(energy+instantaneous-Mux(warm>=20,past[19],0))]
        with m.If(self.iv):
            for j in range(20):
                m.d.sync += past[j].eq(instantaneous if j==0 else past[j-1])
        corr = [(Signal(signed(17), name=f'ci{k}'),Signal(signed(17), name=f'cq{k}')) for k in range(2)]
        p1, valid1 = Signal(28), Signal()
        iq = [Signal(32, name=f'iq{k}') for k in range(4)]
        # Stage A: balanced correlator trees and energy.
        with m.If(self.iv):
            m.d.sync += [p1.eq(power),valid1.eq(warm>=19),energy.eq(power),iq[0].eq(Cat(self.i,self.q))]
            for j in range(1,4):m.d.sync += iq[j].eq(iq[j-1])
            for j in range(20):
                m.d.sync += [hi[j].eq(ii if j==0 else hi[j-1]),hq[j].eq(qq if j==0 else hq[j-1])]
            for (a,b), word in zip(corr,(0xecd28,0x0b677)):
                signs = [1-2*((word>>(19-j))&1) for j in range(20)]
                m.d.sync += [a.eq(tree([x if s==1 else -x for x,s in zip(xi,signs)])),
                             b.eq(tree([x if s==1 else -x for x,s in zip(xq,signs)]))]
            with m.If(warm<20):m.d.sync += warm.eq(warm+1)
            with m.If(fill<4):m.d.sync += fill.eq(fill+1)
            with m.If(history<181):m.d.sync += history.eq(history+1)
        quality = [Signal(name=f'quality{k}') for k in range(2)]
        for index, ((a,b),ok) in enumerate(zip(corr,quality)):
            # During front-end settling only W1 may use 15/40. Its partner
            # and every subsequent tail still need 16/40. History saturates
            # before a pair can be accepted; a loss alone never reopens it.
            threshold = Mux(history < 181, p1*15, p1*16) if index==0 else p1*16
            m.d.comb += ok.eq(valid1 & (p1>4096) & ((a*a+b*b)<<1 >= threshold))
        # Stage B: squared-magnitude decision and W1 correlation delay.
        pptr = Signal(8)
        phase = Memory(shape=35,depth=256,init=[])
        m.submodules.phase = phase
        pw,pr = phase.write_port(),phase.read_port()
        a,b = corr[0]
        ca,cb = Signal(signed(17)),Signal(signed(17))
        cq = Signal()
        m.d.comb += [pw.addr.eq(pptr),pw.data.eq(Cat(a,b,quality[0])),pw.en.eq(self.iv&~self.abort),
                     pr.addr.eq(pptr-160),pr.en.eq(self.iv&~self.abort)]
        with m.If(self.iv):
            m.d.sync += [pptr.eq(pptr+1),ca.eq(corr[1][0]),cb.eq(corr[1][1]),cq.eq(quality[1])]
        # Stage C: complex relative phase. No second multiplication here.
        re,im = Signal(signed(35)),Signal(signed(35))
        hit3 = Signal()
        ar,ai = pr.data[:17].as_signed(),pr.data[17:34].as_signed()
        ac,bd,cross = ar*ca,ai*cb,(ar-ai)*(ca+cb)
        with m.If(self.iv):
            m.d.sync += [re.eq(ac+bd),
                         im.eq(cross-ac+bd),
                         hit3.eq(pr.data[34]&cq&(history==181))]
        # Stage D: compare with the acquired relative phase, with extra initial
        # margin around +/-90 degrees where W2 and W3 are ambiguous.
        ref_re,ref_im = Signal(signed(16)),Signal(signed(16))
        short_re,short_im = re[18:34].as_signed(),im[18:34].as_signed()
        out_re,out_im = Signal(signed(16)),Signal(signed(16))
        with m.If(self.iv):
            m.d.sync += [self.hit.eq(hit3),self.w2.eq(Mux(self.locked,
                short_re*ref_re+short_im*ref_im>=0,(re>0)&(8*re>absolute(im)))),
                out_re.eq(short_re),out_im.eq(short_im)]
        accept = self.iv & (fill==4) & ~self.abort
        ram = Memory(shape=32,depth=512,init=[])
        m.submodules.samples = ram
        wr,rd = ram.write_port(),ram.read_port()
        ptr = Signal(9)
        m.d.comb += [wr.addr.eq(ptr),wr.data.eq(iq[3]),wr.en.eq(accept),
                     rd.addr.eq(ptr-(DELAY-4)),rd.en.eq(accept),
                     self.oi.eq(rd.data[:16]),self.oq.eq(rd.data[16:])]
        wait = Signal(range(62)); remaining = Signal(range(FRAME+1))
        expect = Signal(3);opos = Signal(range(FRAME));oframe = Signal(3)
        # Search every symbol only during acquisition. A payload correlation
        # must not reset the frame clock or replace the W2 phase reference.
        # A missing or inverted word at the predicted boundary still aborts.
        boundary = remaining == 1
        drop = self.locked & boundary & (~self.hit | (self.w2 != (expect == 0)))
        m.d.sync += [self.ov.eq(0),self.lost.eq(0)]
        with m.If(self.abort):
            m.d.sync += [self.locked.eq(0),wait.eq(0),warm.eq(0),fill.eq(0),history.eq(0),valid1.eq(0),cq.eq(0),hit3.eq(0),
                         self.hit.eq(0),self.w2.eq(0),ptr.eq(0),pptr.eq(0),energy.eq(0),p1.eq(0),
                         ref_re.eq(0),ref_im.eq(0),opos.eq(0),oframe.eq(0),remaining.eq(0),expect.eq(0)]
            for h in hi+hq:m.d.sync += h.eq(0)
        with m.Elif(accept):
            m.d.sync += ptr.eq(ptr+1)
            with m.If(drop):
                m.d.sync += [self.locked.eq(0),self.lost.eq(1),self.losses.eq(self.losses+1),wait.eq(0)]
            with m.If((~self.locked|drop)&self.hit&self.w2):
                m.d.sync += [self.locked.eq(1),wait.eq(61),remaining.eq(FRAME),expect.eq(1),opos.eq(0),oframe.eq(0),
                             self.acquisitions.eq(self.acquisitions+1),ref_re.eq(out_re),ref_im.eq(out_im)]
            with m.Elif(self.locked & ~drop):
                with m.If(boundary):
                    m.d.sync += [remaining.eq(FRAME),expect.eq(expect+1),
                        ref_re.eq((3*ref_re+Mux(self.w2,out_re,-out_re))>>2),
                        ref_im.eq((3*ref_im+Mux(self.w2,out_im,-out_im))>>2)]
                with m.Else():m.d.sync += remaining.eq(remaining-1)
                with m.If(wait>1):m.d.sync += wait.eq(wait-1)
                with m.Else():
                    m.d.sync += [wait.eq(0),self.ov.eq(1),self.pos.eq(opos),self.frame.eq(oframe)]
                    with m.If(opos==FRAME-1):m.d.sync += [opos.eq(0),oframe.eq(oframe+1)]
                    with m.Else():m.d.sync += opos.eq(opos+1)
        return m
