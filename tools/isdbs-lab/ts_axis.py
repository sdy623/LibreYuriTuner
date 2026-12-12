"""Packet-committed TS byte stream to same-clock 32-bit AXI4-Stream.

Only complete 188-byte packets become visible. gap cancels the assembling
fragment, never an already committed/partly transmitted packet. Coordinated
global reset is required when abandoning an AXIS transaction. TUSER stays
constant for all 47 beats: TSID[15:0], bad[16], corrected[20:17], new-epoch[21],
superframe-end[22]. Byte zero occupies TDATA[7:0].
"""
from amaranth import Array, Cat, Const, Elaboratable, Module, Mux, Signal
from amaranth.lib.memory import Memory


class TsAxis(Elaboratable):
    def __init__(self, packets=4):
        if packets<2 or packets & (packets-1):
            raise ValueError('packets must be a power of two >= 2')
        self.capacity=packets
        self.iv,self.ir,self.i=Signal(),Signal(),Signal(8)
        self.sop,self.last,self.gap=Signal(),Signal(),Signal()
        self.tsid,self.bad,self.corrected=Signal(16),Signal(),Signal(4)
        self.tvalid,self.tready,self.tlast=Signal(),Signal(),Signal()
        self.tdata,self.tkeep,self.tuser=Signal(32),Signal(4),Signal(23)
        self.level=Signal(range(packets+1))
        self.partial=Signal(range(188))
        self.accepted_bytes,self.packets_in,self.packets_out=Signal(32),Signal(32),Signal(32)
        self.dropped_bytes,self.dropped_packets=Signal(32),Signal(32)
        self.protocol_errors,self.gaps=Signal(32),Signal(32)
        self.input_stalls,self.output_stalls=Signal(32),Signal(32)

    def elaborate(self,platform):
        m=Module()
        wbank,rbank=Signal(range(self.capacity)),Signal(range(self.capacity))
        tags=Array(Signal(23,name=f'tag{k}') for k in range(self.capacity))
        m.submodules.memory=ram=Memory(shape=32,depth=self.capacity*64,init=[])
        wr,rd=ram.write_port(),ram.read_port()
        pack=Signal(32)
        tag=Signal(21)
        pending=Signal(init=1)
        gap_before=Signal()
        commit,release,store=Signal(),Signal(),Signal()
        active=Signal()
        beat=Signal(range(47))
        take=self.iv & self.ir
        incoming=Cat(self.tsid,self.bad,self.corrected)
        word=Cat(pack[8:],self.i)
        m.d.comb += [self.ir.eq((self.level<self.capacity)&~self.gap),
                     wr.en.eq(store & (self.partial[:2]==3)),
                     wr.addr.eq(Cat(self.partial[2:],wbank)),
                     wr.data.eq(word),
                     self.tvalid.eq(active),self.tdata.eq(rd.data),self.tkeep.eq(15),
                     self.tlast.eq(beat==46),release.eq(active & self.tready & (beat==46)),
                     rd.en.eq((~active & (self.level!=0)) |
                              (active & self.tready & (beat!=46))),
                     rd.addr.eq(Cat(Mux(active,beat+1,0)[:6],rbank))]
        # At 188 bytes / 47 words per bank, reserve 64 words. partial[2:]
        # is six bits; bank bits follow it directly.
        with m.If(self.gap & ~gap_before):
            m.d.sync += self.gaps.eq(self.gaps+1)
        m.d.sync += gap_before.eq(self.gap)
        with m.If(self.iv & ~self.ir & ~self.gap):
            m.d.sync += self.input_stalls.eq(self.input_stalls+1)
        with m.If(self.tvalid & ~self.tready):
            m.d.sync += self.output_stalls.eq(self.output_stalls+1)

        with m.If(self.gap):
            m.d.sync += [self.partial.eq(0),pending.eq(1)]
            with m.If(self.partial!=0):
                m.d.sync += [self.dropped_bytes.eq(self.dropped_bytes+self.partial),
                             self.dropped_packets.eq(self.dropped_packets+1)]
        with m.Elif(take):
            m.d.sync += self.accepted_bytes.eq(self.accepted_bytes+1)
            with m.If(self.sop):
                # An early SOP drops the old fragment but can start the new
                # packet on this very edge. No first-byte loss on recovery.
                with m.If(self.partial!=0):
                    m.d.sync += [self.dropped_bytes.eq(self.dropped_bytes+self.partial),
                                 self.dropped_packets.eq(self.dropped_packets+1),
                                 self.protocol_errors.eq(self.protocol_errors+1),pending.eq(1)]
                with m.If((self.i==0x47) & ~self.last):
                    m.d.sync += [self.partial.eq(1),tag.eq(incoming),pack.eq(Cat(Const(0,24),self.i))]
                with m.Else():
                    m.d.sync += [self.partial.eq(0),pending.eq(1),
                                 self.dropped_bytes.eq(self.dropped_bytes+self.partial+1),
                                 self.dropped_packets.eq(self.dropped_packets+1),
                                 self.protocol_errors.eq(self.protocol_errors+1)]
            with m.Elif((self.partial==0) | (incoming!=tag) | (self.last & (self.partial!=187))):
                m.d.sync += [self.partial.eq(0),pending.eq(1),
                             self.dropped_bytes.eq(self.dropped_bytes+self.partial+1),
                             self.protocol_errors.eq(self.protocol_errors+1)]
                with m.If(self.partial!=0):
                    m.d.sync += self.dropped_packets.eq(self.dropped_packets+1)
            with m.Else():
                m.d.comb += store.eq(1)
                m.d.sync += pack.eq(word)
                with m.If(self.partial==187):
                    m.d.comb += commit.eq(1)
                    m.d.sync += [tags[wbank].eq(Cat(tag,pending,self.last)),pending.eq(0),
                                 self.partial.eq(0),wbank.eq(wbank+1),
                                 self.packets_in.eq(self.packets_in+1)]
                with m.Else():
                    m.d.sync += self.partial.eq(self.partial+1)

        with m.If(~active & (self.level!=0)):
            m.d.sync += [active.eq(1),beat.eq(0),self.tuser.eq(tags[rbank])]
        with m.Elif(active & self.tready):
            with m.If(beat==46):
                m.d.sync += [active.eq(0),rbank.eq(rbank+1),
                             self.packets_out.eq(self.packets_out+1)]
            with m.Else():
                m.d.sync += beat.eq(beat+1)
        with m.If(commit & ~release):
            m.d.sync += self.level.eq(self.level+1)
        with m.Elif(release & ~commit):
            m.d.sync += self.level.eq(self.level-1)
        return m
