"""Causal burst-pilot carrier loop with bounded interpolation, zk -> Q10.

The circular phase innovation and second-order frequency state follow the
isdb-rs carrier loop. This implementation does not use its backward pass or
whole-run frequency initializer. W1/W2 initialize frequency; subsequent
nonuniform pilot intervals are explicitly normalized to 207 symbols.

Input and output are compatible with WeakTracking. A 512-symbol sample delay
makes both interpolation endpoints available. abort discards the entire epoch.
"""
import math
from amaranth import Array, Cat, Const, Elaboratable, Module, Mux, Signal, signed
from amaranth.lib.memory import Memory


def burst_bits():
    r = sum((c == "1") << j for j, c in enumerate("111101101"))
    b = []
    for _ in range(768):
        f = ((r >> 3) ^ (r >> 8)) & 1
        b.append(f)
        r = ((r << 1) | f) & 511
    return b



class PilotLoop(Elaboratable):
    """Q18-turn, Q10-frequency causal second-order pilot observer.

    Coefficients are Q16, round-half-up throughout. Phase differences wrap to
    signed 18 bits. Frequency is signed Q10 phase counts / 207 symbols. The
    first two known-word pilots initialize phase and frequency; following
    pilot updates finish in seven clocks, within the 24-symbol minimum spacing.
    """
    BANDWIDTH = 0.02
    _zeta = 1 / math.sqrt(2)
    _theta = BANDWIDTH / (_zeta + 1 / (4 * _zeta))
    _den = 1 + 2 * _zeta * _theta + _theta * _theta
    KP = round(4 * _zeta * _theta / _den * 65536)
    KI = round(4 * _theta * _theta / _den * 65536)
    INIT_GAIN = round(207 * 1024 / 160)

    def __init__(self):
        self.abort, self.iv, self.ov = Signal(), Signal(), Signal()
        self.angle, self.oangle = Signal(18), Signal(18)
        self.addr, self.oaddr = Signal(9), Signal(9)

    def elaborate(self, platform):
        m = Module()
        count, stage = Signal(range(3)), Signal(range(8))
        phase = Signal(18)
        frequency = Signal(signed(29))
        measurement, address = Signal(18), Signal(9)
        ratio = Signal(17)  # unsigned Q16; max round(215/207*65536)
        product = Signal(signed(48))
        prediction = Signal(18)
        error = Signal(signed(18))
        proportional = Signal(signed(30))
        # One shared 18 x 12 multiply handles initialization, kp, and ki.
        # The update needs seven clocks; no additional symbol buffering.
        gain_operand = Signal(signed(18))
        gain_coefficient = Signal(12)
        gain_product = Signal(signed(31))
        gain_enable = Signal()
        m.d.sync += self.ov.eq(0)
        with m.If(self.iv & (count == 1)):
            m.d.comb += [gain_operand.eq(self.angle - phase),
                         gain_coefficient.eq(self.INIT_GAIN), gain_enable.eq(1)]
        with m.Elif(stage == 4):
            m.d.comb += [gain_operand.eq(error), gain_coefficient.eq(self.KP), gain_enable.eq(1)]
        with m.Elif(stage == 5):
            m.d.comb += [gain_operand.eq(error), gain_coefficient.eq(self.KI), gain_enable.eq(1)]
        with m.If(gain_enable):
            m.d.sync += gain_product.eq(gain_operand * gain_coefficient)
        with m.If(self.iv):
            with m.If(count == 0):
                m.d.sync += [phase.eq(self.angle), count.eq(1), self.ov.eq(1),
                             self.oangle.eq(self.angle), self.oaddr.eq(self.addr)]
            with m.Elif(count == 1):
                m.d.sync += [measurement.eq(self.angle), address.eq(self.addr), stage.eq(7), count.eq(2)]
            with m.Else():
                # W1 follows the final burst after 24 symbols, W2/W3 after
                # 160, first burst after 215, remaining bursts after 207.
                m.d.sync += [measurement.eq(self.angle), address.eq(self.addr), stage.eq(1),
                             ratio.eq(Mux((self.addr == 0) | (self.addr == 194), round(24/207*65536),
                                      Mux((self.addr == 1) | (self.addr == 195), round(160/207*65536),
                                      Mux((self.addr == 2) | (self.addr == 196), round(215/207*65536), 65536))))]
        with m.Switch(stage):
            with m.Case(1):
                m.d.sync += [product.eq(frequency * ratio), stage.eq(2)]
            with m.Case(2):
                m.d.sync += [prediction.eq(phase + ((product + (1 << 25)) >> 26)), stage.eq(3)]
            with m.Case(3):
                m.d.sync += [error.eq(measurement - prediction), stage.eq(4)]
            with m.Case(4):
                m.d.sync += stage.eq(5)
            with m.Case(5):
                m.d.sync += [proportional.eq(gain_product), stage.eq(6)]
            with m.Case(6):
                m.d.sync += [phase.eq(prediction + ((proportional + 32768) >> 16)),
                             frequency.eq(frequency + ((gain_product + 32) >> 6)), stage.eq(0),
                             self.ov.eq(1), self.oaddr.eq(address),
                             self.oangle.eq(prediction + ((proportional + 32768) >> 16))]
            with m.Case(7):
                m.d.sync += [phase.eq(measurement), frequency.eq(gain_product), stage.eq(0),
                             self.ov.eq(1), self.oaddr.eq(address), self.oangle.eq(measurement)]
        with m.If(self.abort):
            m.d.sync += [count.eq(0), stage.eq(0), phase.eq(0), frequency.eq(0), self.ov.eq(0)]
        return m


class PilotTracking(Elaboratable):
    DELAY = 512

    def __init__(self):
        self.abort, self.iv = Signal(), Signal()
        self.i, self.q = Signal(signed(16)), Signal(signed(16))
        self.pos, self.frame = Signal(range(39936)), Signal(3)
        self.hv, self.hp, self.hf = Signal(), Signal(8), Signal(3)
        self.hi = Signal(signed(12))
        self.mv, self.mp, self.mf = Signal(), Signal(range(38976)), Signal(3)
        self.mi, self.mq = Signal(signed(12)), Signal(signed(12))
        self.pv, self.pa, self.pp = Signal(), Signal(18), Signal(9)
        self.clips = Signal(32)

    def elaborate(self, platform):
        m = Module()
        # Correlators. Burst PRBS is clocked only during its four symbols.
        running = Signal()
        accept = self.iv & (running | (self.pos == 0)) & ~self.abort
        bc, bi = Signal(range(207)), Signal(range(192))
        prbs = Signal(9, init=0b101101111)
        ci, cq = Signal(signed(21)), Signal(signed(21))
        pilot, end, begin, bit = Signal(), Signal(), Signal(), Signal()
        paddr = Signal(9)
        w1 = Array(Const((0xECD28 >> (19-k)) & 1) for k in range(20))
        w2 = Array(Const((0x0B677 >> (19-k)) & 1) for k in range(20))
        w3 = Array(Const((0xF4988 >> (19-k)) & 1) for k in range(20))
        m.d.comb += paddr.eq(self.frame[0] * 194)
        with m.If((self.pos >= 12) & (self.pos < 32)):
            m.d.comb += [pilot.eq(1), begin.eq(self.pos == 12), end.eq(self.pos == 31),
                         bit.eq(w1[self.pos-12])]
        with m.Elif((self.pos >= 172) & (self.pos < 192)):
            m.d.comb += [pilot.eq(1), begin.eq(self.pos == 172), end.eq(self.pos == 191),
                         bit.eq(Mux(self.frame == 0, w2[self.pos-172], w3[self.pos-172])),
                         paddr.eq(self.frame[0] * 194 + 1)]
        with m.Elif((self.pos >= 192) & (bc >= 203)):
            m.d.comb += [pilot.eq(1), begin.eq(bc == 203), end.eq(bc == 206),
                         bit.eq(prbs[3] ^ prbs[8]),paddr.eq(self.frame[0] * 194 + 2 + bi)]
        si, sq = Signal(signed(22)), Signal(signed(22))
        m.d.comb += [si.eq(Mux(begin, 0, ci) + Mux(bit, -self.i, self.i)),
                     sq.eq(Mux(begin, 0, cq) + Mux(bit, -self.q, self.q))]
        with m.If(accept):
            m.d.sync += running.eq(1)
            with m.If(self.pos == 0):
                m.d.sync += [prbs.eq(0b101101111), bc.eq(0), bi.eq(0)]
            with m.If(self.pos >= 192):
                with m.If(bc == 206):
                    m.d.sync += [bc.eq(0), bi.eq(Mux(bi == 191, 0, bi+1))]
                with m.Else():
                    m.d.sync += bc.eq(bc+1)
                with m.If(pilot):
                    m.d.sync += prbs.eq(Cat(bit,prbs[:8]))
            with m.If(pilot):
                m.d.sync += [ci.eq(si),cq.eq(sq)]

        # One time-shared vectoring CORDIC per pilot (18 clocks). Full circle
        # is 2**18; subtraction in 18 bits chooses the shortest phase arc.
        busy = Signal()
        it = Signal(range(18))
        x, y = Signal(signed(23)), Signal(signed(23))
        angle = Signal(18)
        dest = Signal(9)
        atan = Array(Const(round(math.atan(2**-k) * 2**18 / math.tau),18) for k in range(18))
        m.submodules.angles = angles = Memory(shape=18, depth=388, init=[])
        aw = angles.write_port()
        m.submodules.smoother = sm = PilotLoop()
        m.d.comb += [sm.iv.eq(busy & (it == 17)), sm.angle.eq(Mux(y >= 0,angle+atan[it],angle-atan[it])),
                     sm.addr.eq(dest),sm.abort.eq(self.abort),
                     aw.en.eq(sm.ov & ~self.abort),aw.addr.eq(sm.oaddr),aw.data.eq(sm.oangle),
                     self.pv.eq(sm.ov),self.pa.eq(sm.oangle),self.pp.eq(sm.oaddr)]
        with m.If(busy):
            with m.If(y >= 0):
                m.d.sync += [x.eq(x+(y>>it)),y.eq(y-(x>>it)),angle.eq(angle+atan[it])]
            with m.Else():
                m.d.sync += [x.eq(x-(y>>it)),y.eq(y+(x>>it)),angle.eq(angle-atan[it])]
            with m.If(it == 17):
                m.d.sync += busy.eq(0)
            with m.Else():
                m.d.sync += it.eq(it+1)
        with m.If(accept & end):
            m.d.sync += [busy.eq(1),it.eq(0),dest.eq(paddr),
                         x.eq(Mux(si < 0,-si,si)),y.eq(Mux(si < 0,-sq,sq)),
                         angle.eq(Mux(si < 0,1<<17,0))]

        # Two parity banks keep the preceding frame's final pilot available
        # while the next header is being received. 512-sample bounded delay.
        m.submodules.samples = samples = Memory(shape=32, depth=1024, init=[])
        sw, sr = samples.write_port(), samples.read_port()
        wr, fill = Signal(10), Signal(range(self.DELAY+1))
        op, of = Signal(range(39936)), Signal(3)
        oc, ob, mainidx = Signal(range(207)), Signal(range(192)), Signal(range(38976))
        emit = accept & (fill == self.DELAY)
        m.d.comb += [sw.en.eq(accept),sw.addr.eq(wr),sw.data.eq(Cat(self.i,self.q)),
                     sr.en.eq(emit),sr.addr.eq(wr-self.DELAY)]
        with m.If(accept):
            m.d.sync += wr.eq(wr+1)
            with m.If(fill < self.DELAY):
                m.d.sync += fill.eq(fill+1)
        with m.If(emit):
            with m.If(op == 39935):
                m.d.sync += [op.eq(0),of.eq(of+1),oc.eq(0),ob.eq(0),mainidx.eq(0)]
            with m.Else():
                m.d.sync += op.eq(op+1)
            with m.If(op >= 192):
                with m.If(oc < 203):
                    m.d.sync += mainidx.eq(mainidx+1)
                with m.If(oc == 206):
                    m.d.sync += [oc.eq(0),ob.eq(Mux(ob == 191,0,ob+1))]
                with m.Else():
                    m.d.sync += oc.eq(oc+1)

        a, b = angles.read_port(),angles.read_port()
        m.d.comb += [a.en.eq(emit), b.en.eq(emit),a.addr.eq(of[0]*194), b.addr.eq(of[0]*194+1)]
        with m.If(op >= 192):
            m.d.comb += [a.addr.eq(of[0]*194+1+ob),b.addr.eq(of[0]*194+2+ob)]
        weights = [0]*1024
        for k in range(192):
            weights[k] = round(max(0,min(1,(2*k-43)/320))*65536)
        for k in range(207):
            weights[256+k] = round((2*k+21)/430*65536)
            weights[512+k] = round((2*k+5)/414*65536)
        m.submodules.weights = weights_mem = Memory(shape=17,depth=1024,init=weights)
        weight = weights_mem.read_port()
        m.d.comb += [weight.en.eq(emit),weight.addr.eq(Mux(op<192,op,Mux(ob==0,256,512)+oc))]

        # Read memories -> difference -> interpolation -> trig ROM -> four
        # DSP products -> sum/round/saturate. No input backpressure required.
        n = 6
        valid = [Signal(name=f"valid{k}") for k in range(n)]
        hdr = [Signal(name=f"hdr{k}") for k in range(n)]
        position = [Signal(16,name=f"position{k}") for k in range(n)]
        frame = [Signal(3,name=f"frame{k}") for k in range(n)]
        m.d.sync += [valid[0].eq(emit & ((op<192)|(oc<203))),hdr[0].eq(op<192),
                     position[0].eq(Mux(op<192,op,mainidx)),frame[0].eq(of)]
        for k in range(1,n):
            m.d.sync += [valid[k].eq(valid[k-1]),hdr[k].eq(hdr[k-1]),
                         position[k].eq(position[k-1]),frame[k].eq(frame[k-1])]
        delta = Signal(signed(18))
        left = Signal(18)
        w = Signal(17)
        zi = [Signal(signed(16),name=f"zi{k}") for k in range(3)]
        zq = [Signal(signed(16),name=f"zq{k}") for k in range(3)]
        m.d.sync += [delta.eq(b.data-a.data),left.eq(a.data),w.eq(weight.data),
                     zi[0].eq(sr.data[:16]),zq[0].eq(sr.data[16:])]
        for k in range(1,3):
            m.d.sync += [zi[k].eq(zi[k-1]),zq[k].eq(zq[k-1])]
        phase = Signal(18)
        m.d.sync += phase.eq(left+((delta*w)>>16))
        trig_init = []
        for k in range(1024):
            cs = round(32767*math.cos(math.tau*k/1024))
            sn = round(32767*math.sin(math.tau*k/1024))
            trig_init.append((cs&65535)|((sn&65535)<<16))
        m.submodules.trig = trig_mem = Memory(shape=32,depth=1024,init=trig_init)
        trig = trig_mem.read_port()
        m.d.comb += [trig.en.eq(1),trig.addr.eq(phase[8:])]
        xi, yq, xq, yi = [Signal(signed(32),name=s) for s in ("xi","yq","xq","yi")]
        m.d.sync += [xi.eq(zi[2]*trig.data[:16].as_signed()),yq.eq(zq[2]*trig.data[16:].as_signed()),
                     xq.eq(zi[2]*trig.data[16:].as_signed()),yi.eq(zq[2]*trig.data[:16].as_signed())]
        oi, oq = Signal(signed(16)), Signal(signed(16))
        m.d.sync += [oi.eq((xi+yq+(1<<17))>>18),oq.eq((yi-xq+(1<<17))>>18)]
        clip = (oi>2047)|(oi<-2048)|(oq>2047)|(oq<-2048)
        sat = lambda v: Mux(v>2047,2047,Mux(v<-2048,-2048,v))
        m.d.comb += [self.hv.eq(valid[5]&hdr[5]&~self.abort),self.mv.eq(valid[5]&~hdr[5]&~self.abort),
                     self.hp.eq(position[5]),self.mp.eq(position[5]),self.hf.eq(frame[5]),self.mf.eq(frame[5]),
                     self.hi.eq(sat(oi)),self.mi.eq(sat(oi)),self.mq.eq(sat(oq))]
        with m.If(valid[5]&clip):
            m.d.sync += self.clips.eq(self.clips+1)
        with m.If(self.abort):
            m.d.sync += [running.eq(0),busy.eq(0),wr.eq(0),fill.eq(0),
                         op.eq(0),of.eq(0),oc.eq(0),ob.eq(0),mainidx.eq(0)]
            for v in valid:
                m.d.sync += v.eq(0)
        return m
