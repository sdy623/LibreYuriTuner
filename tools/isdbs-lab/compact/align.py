"""Bounded pilot-aided +/-3 frame realignment; streaming symbol input.

A nonzero realignment pulses lost before resuming a corrected frame. The
caller must invalidate its existing carrier/TMCC/payload epoch on lost.
"""
from amaranth import Array, Cat, Const, Elaboratable, Module, Mux, Signal, signed
from amaranth.lib.memory import Memory
from acquire import tree, absolute
from tracking import burst_bits

FRAME=39936
DELAY=2560
TAIL_END=196  # frame start to pre-edge TailPair decision, in valid symbols

class TailPair(Elaboratable):
    def __init__(self):
        self.iv,self.abort,self.tracking=Signal(),Signal(),Signal()
        self.i,self.q=Signal(signed(16)),Signal(signed(16))
        self.ref_re,self.ref_im=Signal(signed(16)),Signal(signed(16))
        self.hit,self.w2=Signal(),Signal()
        self.re,self.im=Signal(signed(16)),Signal(signed(16))
    def elaborate(self,platform):
        m=Module()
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
        p0, valid0 = Signal(28), Signal()
        p1, valid1 = Signal(28), Signal()
        partial_i = [[Signal(signed(15)) for _ in range(4)] for _ in range(2)]
        partial_q = [[Signal(signed(15)) for _ in range(4)] for _ in range(2)]
        iq = [Signal(32, name=f'iq{k}') for k in range(4)]
        # Stages A0/A1: 4 x 5 registered partial sums and final four-way sum.
        with m.If(self.iv):
            m.d.sync += [p0.eq(power),valid0.eq(warm>=19),p1.eq(p0),valid1.eq(valid0),energy.eq(power),iq[0].eq(Cat(self.i,self.q))]
            for j in range(1,4):m.d.sync += iq[j].eq(iq[j-1])
            for j in range(20):
                m.d.sync += [hi[j].eq(ii if j==0 else hi[j-1]),hq[j].eq(qq if j==0 else hq[j-1])]
            for k, ((a,b), word) in enumerate(zip(corr,(0xecd28,0x0b677))):
                signs = [1-2*((word>>(19-j))&1) for j in range(20)]
                for group in range(4):
                    part=range(group*5,group*5+5)
                    m.d.sync += [partial_i[k][group].eq(tree([xi[j] if signs[j]==1 else -xi[j] for j in part])),
                                 partial_q[k][group].eq(tree([xq[j] if signs[j]==1 else -xq[j] for j in part]))]
                m.d.sync += [a.eq(tree(partial_i[k])),b.eq(tree(partial_q[k]))]
            with m.If(warm<20):m.d.sync += warm.eq(warm+1)
            with m.If(fill<4):m.d.sync += fill.eq(fill+1)
            with m.If(history<181):m.d.sync += history.eq(history+1)
        quality = [Signal(name=f'quality{k}') for k in range(2)]
        for index, ((a,b),ok) in enumerate(zip(corr,quality)):
            # A tail is a provisional seed, not a final lock decision. Both
            # tails need rho >= 0.30; eight independent PRBS bursts confirm
            # rho >= 0.55 before any sample is committed downstream.
            threshold = p1*12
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
        ref_re,ref_im = self.ref_re,self.ref_im
        short_re,short_im = re[18:34].as_signed(),im[18:34].as_signed()
        out_re,out_im = self.re,self.im
        with m.If(self.iv):
            m.d.sync += [self.hit.eq(hit3),self.w2.eq(Mux(self.tracking,
                short_re*ref_re+short_im*ref_im>=0,(re>0)&(8*re>absolute(im)))),
                out_re.eq(short_re),out_im.eq(short_im)]
        with m.If(self.abort):
            m.d.sync += [warm.eq(0),fill.eq(0),history.eq(0),valid0.eq(0),valid1.eq(0),cq.eq(0),hit3.eq(0),
                         self.hit.eq(0),self.w2.eq(0),pptr.eq(0),energy.eq(0),p0.eq(0),p1.eq(0)]
            for h in hi+hq:m.d.sync += h.eq(0)
        return m

class AlignedAcquire(Elaboratable):
    """Tail seed + first eight PRBS bursts; at most 2560 symbols of look-ahead."""
    DELAY=DELAY
    def __init__(self):
        self.iv,self.abort=Signal(),Signal()
        self.i,self.q=Signal(signed(16)),Signal(signed(16))
        self.ov=Signal()
        self.oi,self.oq=Signal(signed(16)),Signal(signed(16))
        self.pos,self.frame=Signal(range(FRAME)),Signal(3)
        self.locked,self.lost=Signal(),Signal()
        self.acquisitions,self.losses=Signal(32),Signal(32)
        self.hit,self.w2=Signal(),Signal()
        self.shifts,self.rejected=Signal(32),Signal(32)
        self.offset=Signal(signed(4))
        self.score,self.center_score=Signal(8),Signal(8)

    def elaborate(self,platform):
        m=Module()
        m.submodules.tail=t=TailPair()
        ref_re,ref_im=Signal(signed(16)),Signal(signed(16))
        m.d.comb += [t.iv.eq(self.iv),t.abort.eq(self.abort),t.i.eq(self.i),t.q.eq(self.q),
                     t.tracking.eq(self.locked),t.ref_re.eq(ref_re),t.ref_im.eq(ref_im),
                     self.hit.eq(t.hit),self.w2.eq(t.w2)]
        count=Signal(32)
        origin_filled=Signal(name="origin_filled")
        early_candidate=Signal(name="early_candidate")
        m.submodules.samples=ram=Memory(shape=32,depth=4096,init=[])
        wr,rd,rp=ram.write_port(),ram.read_port(),ram.read_port()
        m.d.comb += [wr.en.eq(self.iv&~self.abort),wr.addr.eq(count[:12]),wr.data.eq(Cat(self.i,self.q)),
                     rd.en.eq(self.iv&~self.abort),rd.addr.eq((count-DELAY)[:12]),
                     self.oi.eq(rd.data[:16]),self.oq.eq(rd.data[16:])]
        active=Signal()
        base,next_base=Signal(32),Signal(32)
        fr,next_fr=Signal(3),Signal(3)
        was_locked=Signal()
        tre=Array(Signal(signed(16),name=f'tre{k}') for k in range(7))
        tim=Array(Signal(signed(16),name=f'tim{k}') for k in range(7))
        tailok=Array(Signal(name=f'tailok{k}') for k in range(7))
        word=Array(Signal(name=f'word{k}') for k in range(7))
        histre=[Signal(signed(16)) for _ in range(3)]
        histim=[Signal(signed(16)) for _ in range(3)]
        histh=[Signal() for _ in range(3)]
        histw=[Signal() for _ in range(3)]
        onset=~active & ~self.locked & t.hit & t.w2
        scheduled=~active & self.locked & (count==(next_base+TAIL_END-4)[:32])
        begin=self.iv & (onset|scheduled) & ~self.abort
        age=Signal(32)
        m.d.comb += age.eq(count-base)
        energies=Array(Signal(29,name=f'energy{k}') for k in range(7))
        powers=Array(Signal(31,name=f'power{k}') for k in range(7))
        scores=Array(Signal(8,name=f'score{k}') for k in range(7))
        if len(burst_bits())!=768:raise ValueError("pilot sequence")
        signs=Array(Const(x) for x in burst_bits()[:32])

        # Seven offsets, four samples, one shared pair of squared multipliers.
        state=Signal(4)
        IDLE,READ,TAKE,SQUARE,ACCUM,DIVINIT,DIVIDE,PICKINIT,PICK,SELECT,APPLY=range(11)
        burst=Signal(range(8))
        cand=Signal(range(7)); point=Signal(2)
        accum_i,accum_q=Signal(signed(14)),Signal(signed(14))
        accum_e=Signal(27)
        square=Signal(28)
        pilot_at=Signal(32)
        addr=Signal(32)
        m.d.comb += [addr.eq(pilot_at+cand-3+point),
                     rp.addr.eq(addr[:12]),rp.en.eq((state==READ)&~self.abort)]
        x=rp.data[4:16].as_signed()
        y=rp.data[20:32].as_signed()
        bit=signs[Cat(point,burst)]
        numerator=Signal(37);denominator=Signal(29)
        rem=Signal(30);quotient=Signal(37);iteration=Signal(range(37))
        trial=Signal(31);qnext=Signal(37)
        m.d.comb += [trial.eq((rem<<1)|numerator[36]),
                     qnext.eq((quotient<<1)|(trial>=denominator))]
        best=Signal(range(7))
        bestscore=Signal(8)
        bestvalid=Signal()
        # Registered centre-first maximum; no seven-way comparison cascade.
        valid=Array((scores[k]>=141)&(word[k]==(fr==0))&(tailok[k]|(scores[k]>=179)) for k in range(7))
        pick_order=Array(Const(k,3) for k in (2,4,1,5,0,6))
        pick_step=Signal(range(6))
        pick_index=pick_order[pick_step]
        chosen=Signal(range(7))
        # Preserve the predicted boundary unless an alternate is clearly better.
        m.d.comb += chosen.eq(Mux(valid[3]&(bestscore<=scores[3]+26),3,best))
        selected=Signal(range(7))
        selected_re,selected_im=Signal(signed(16)),Signal(signed(16))
        corrected_base=Signal(32)
        m.d.comb += corrected_base.eq(base+selected-3)
        pending=Signal()
        emit=Signal()
        start_at=Signal(32);output_frame=Signal(3);pending_frame=Signal(3);opos=Signal(range(FRAME))
        m.d.sync += [self.ov.eq(0),self.lost.eq(0)]
        with m.If(self.iv):
            m.d.sync += count.eq(count+1)
            with m.If(count==DELAY):m.d.sync += origin_filled.eq(1)
            for j in range(3):
                m.d.sync += [histre[j].eq(t.re if j==0 else histre[j-1]),
                             histim[j].eq(t.im if j==0 else histim[j-1]),
                             histh[j].eq(t.hit if j==0 else histh[j-1]),
                             histw[j].eq(t.w2 if j==0 else histw[j-1])]
            with m.If(active & (age>=TAIL_END-3) & (age<=TAIL_END+3)):
                index=(age-(TAIL_END-3))[:3]
                m.d.sync += [tre[index].eq(t.re),tim[index].eq(t.im),tailok[index].eq(t.hit),word[index].eq(t.w2)]
            with m.If(pending & (count==start_at)):
                m.d.sync += [pending.eq(0),emit.eq(1),opos.eq(1),
                             self.ov.eq(1),self.pos.eq(0),self.frame.eq(pending_frame),output_frame.eq(pending_frame)]
            with m.Elif(emit):
                m.d.sync += [self.ov.eq(1),self.pos.eq(opos),self.frame.eq(output_frame)]
                with m.If(opos==FRAME-1):
                    m.d.sync += emit.eq(0)
                with m.Else():
                    m.d.sync += opos.eq(opos+1)

        with m.If(begin):
            m.d.sync += [active.eq(1),was_locked.eq(self.locked),early_candidate.eq(~origin_filled),burst.eq(0),state.eq(IDLE),
                         base.eq(Mux(scheduled,next_base,count-TAIL_END)),fr.eq(Mux(scheduled,next_fr,0)),
                         pilot_at.eq(Mux(scheduled,next_base+395,count+(395-TAIL_END)))]
            for k in range(7):
                m.d.sync += [energies[k].eq(0),powers[k].eq(0),scores[k].eq(0),
                             tailok[k].eq(0),word[k].eq(0),tre[k].eq(0),tim[k].eq(0)]
            with m.If(onset):
                for k in range(3):
                    m.d.sync += [tre[k].eq(histre[2-k]),tim[k].eq(histim[2-k]),
                                 tailok[k].eq(histh[2-k]),word[k].eq(histw[2-k])]
                m.d.sync += [tre[3].eq(t.re),tim[3].eq(t.im),tailok[3].eq(t.hit),word[3].eq(t.w2)]
        with m.Elif(active):
            with m.Switch(state):
                with m.Case(IDLE):
                    with m.If(self.iv & (count==(pilot_at+7)[:32])):
                        m.d.sync += [state.eq(READ),cand.eq(0),point.eq(0),accum_i.eq(0),accum_q.eq(0),accum_e.eq(0)]
                with m.Case(READ):
                    m.d.sync += state.eq(TAKE)
                with m.Case(TAKE):
                    m.d.sync += [accum_i.eq(accum_i+Mux(bit,-x,x)),
                                 accum_q.eq(accum_q+Mux(bit,-y,y)),accum_e.eq(accum_e+x*x+y*y)]
                    with m.If(point==3):
                        m.d.sync += state.eq(SQUARE)
                    with m.Else():
                        m.d.sync += [point.eq(point+1),state.eq(READ)]
                with m.Case(SQUARE):
                    m.d.sync += [square.eq(accum_i*accum_i+accum_q*accum_q),state.eq(ACCUM)]
                with m.Case(ACCUM):
                    m.d.sync += [energies[cand].eq(energies[cand]+accum_e),powers[cand].eq(powers[cand]+square)]
                    with m.If(cand==6):
                        with m.If(burst==7):
                            m.d.sync += [state.eq(DIVINIT),cand.eq(0)]
                        with m.Else():
                            m.d.sync += [burst.eq(burst+1),pilot_at.eq(pilot_at+207),state.eq(IDLE)]
                    with m.Else():
                        m.d.sync += [cand.eq(cand+1),point.eq(0),accum_i.eq(0),accum_q.eq(0),accum_e.eq(0),state.eq(READ)]
                with m.Case(DIVINIT):
                    m.d.sync += [numerator.eq(powers[cand]<<6),denominator.eq(energies[cand]),
                                 rem.eq(0),quotient.eq(0),iteration.eq(0),state.eq(DIVIDE)]
                with m.Case(DIVIDE):
                    m.d.sync += [rem.eq(Mux(trial>=denominator,trial-denominator,trial)),
                                 numerator.eq(numerator<<1),quotient.eq(qnext),iteration.eq(iteration+1)]
                    with m.If(iteration==36):
                        m.d.sync += scores[cand].eq(Mux(denominator<4096,0,Mux(qnext>255,255,qnext)))
                        with m.If(cand==6):
                            m.d.sync += state.eq(PICKINIT)
                        with m.Else():
                            m.d.sync += [cand.eq(cand+1),state.eq(DIVINIT)]
                with m.Case(PICKINIT):
                    m.d.sync += [best.eq(3),bestscore.eq(scores[3]),bestvalid.eq(valid[3]),pick_step.eq(0),state.eq(PICK)]
                with m.Case(PICK):
                    with m.If(valid[pick_index]&(~bestvalid|(scores[pick_index]>bestscore))):
                        m.d.sync += [best.eq(pick_index),bestscore.eq(scores[pick_index]),bestvalid.eq(1)]
                    with m.If(pick_step==5):
                        m.d.sync += state.eq(SELECT)
                    with m.Else():
                        m.d.sync += pick_step.eq(pick_step+1)
                with m.Case(SELECT):
                    m.d.sync += [selected.eq(chosen),selected_re.eq(tre[chosen]),selected_im.eq(tim[chosen]),state.eq(APPLY)]
                with m.Case(APPLY):
                    m.d.sync += [active.eq(0),self.score.eq(scores[selected]),self.center_score.eq(scores[3]),
                                 self.offset.eq(Cat(selected,Const(0,1)).as_signed()-3)]
                    # A startup seed can refer to a partly missing header.
                    # Never emit its unrecorded negative-time prefix.
                    with m.If(bestvalid & ~(early_candidate & corrected_base[31])):
                        m.d.sync += [self.locked.eq(1),pending.eq(1),
                                     start_at.eq(corrected_base+DELAY),pending_frame.eq(fr),
                                     next_base.eq(corrected_base+FRAME),next_fr.eq(fr+1)]
                        with m.If(~was_locked):
                            m.d.sync += [ref_re.eq(selected_re),ref_im.eq(selected_im),self.acquisitions.eq(self.acquisitions+1)]
                        with m.Else():
                            m.d.sync += [ref_re.eq((3*ref_re+Mux(fr==0,selected_re,-selected_re))>>2),
                                         ref_im.eq((3*ref_im+Mux(fr==0,selected_im,-selected_im))>>2)]
                        with m.If(was_locked & (selected!=3)):
                            m.d.sync += [self.lost.eq(1),self.losses.eq(self.losses+1),self.shifts.eq(self.shifts+1),
                                         self.ov.eq(0),emit.eq(0)]
                    with m.Else():
                        m.d.sync += [self.locked.eq(0),pending.eq(0),emit.eq(0),self.ov.eq(0),
                                     self.rejected.eq(self.rejected+1)]
                        with m.If(was_locked):
                            m.d.sync += [self.lost.eq(1),self.losses.eq(self.losses+1)]
        with m.If(self.abort):
            m.d.sync += [active.eq(0),self.locked.eq(0),self.ov.eq(0),self.lost.eq(0),count.eq(0),state.eq(IDLE),
                         pending.eq(0),emit.eq(0),ref_re.eq(0),ref_im.eq(0),self.offset.eq(0),origin_filled.eq(0)]
        return m
