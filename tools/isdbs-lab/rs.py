"""ISDB-S RS(204,188): syndromes, serial BM, parallel Chien, Forney, verify.

GF(256)/0x11d, alpha=2, first root 0, high-degree byte first. The 51
shortening bytes are zero and absent. Correct up to 8 erroneous bytes.
Input/output ready-valid are byte streams; every input word is 204 bytes.
"""
import argparse
from functools import reduce
from operator import xor
from pathlib import Path
from amaranth import Array, Cat, Const, Elaboratable, Module, Mux, Signal, unsigned
from amaranth.lib.memory import Memory
from amaranth.back import rtlil

def multiply(a,b):
    v=0
    for _ in range(8):
        if b&1:v^=a
        a=((a<<1)^(0x11D if a&128 else 0))&255
        b>>=1
    return v

def power(e):
    r=1
    for _ in range(e%255):r=multiply(r,2)
    return r

def constmul(x,c):
    """Linear field multiplier: an XOR matrix, not an integer multiplier."""
    basis=[multiply(1<<i,c) for i in range(8)]
    return Cat(*(reduce(xor,[x[i] for i in range(8) if (basis[i]>>b)&1],Const(0,1)) for b in range(8)))

def variablemul(m,a,b,name):
    """Eight combinational AND/XOR slices with bounded expression size."""
    x=[Signal(8,name=f"{name}_x{k}") for k in range(8)]
    m.d.comb += x[0].eq(a)
    for k in range(1,8):
        m.d.comb += x[k].eq(Cat(Const(0,1),x[k-1][:7]) ^ Mux(x[k-1][7],0x1D,0))
    return reduce(xor,[Mux(b[k],x[k],0) for k in range(8)],Const(0,8))

INVERSE=[0]+[power(255-next(e for e in range(255) if power(e)==v)) for v in range(1,256)]

class Rs204(Elaboratable):
    def __init__(self):
        self.i,self.o=Signal(8),Signal(8)
        self.iv,self.ir,self.ov,self.ready,self.abort=(Signal() for _ in range(5))
        self.sop,self.eop,self.bad=Signal(),Signal(),Signal()
        self.corrected=Signal(4)
        self.tag,self.otag=Signal(9),Signal(9)
        self.syndrome=[Signal(8,name=f"syndrome{k}") for k in range(16)]

    def ports(self):
        return {n:(getattr(self,n),None) for n in ("i","o","iv","ir","ov","ready","abort","sop","eop","bad","corrected","tag","otag")}

    def elaborate(self,platform):
        m=Module()
        LOAD,CHECK,BM_INIT,BM_START,BM_D,BM_DECIDE,BM_UPDATE,BM_NEXT,BM_FINISH,OM_START,OM_ACC,CH_INIT,CH_SCAN,CH_VALUE,CH_NEXT,CH_DONE,VERIFY_INIT,VERIFY,VERIFY_DONE,OUTPUT=range(20)
        state=Signal(range(20),init=LOAD)
        pos=Signal(range(204))
        m.submodules.mem=mem=Memory(shape=unsigned(8),depth=204,init=[])
        wr=mem.write_port();rd=mem.read_port(domain="comb")
        syn=Array(self.syndrome)
        lam=Array(Signal(8,name=f"lambda{k}") for k in range(17))
        prev=Array(Signal(8,name=f"prev{k}") for k in range(17))
        temp=Array(Signal(8,name=f"temp{k}") for k in range(17))
        omega=Array(Signal(8,name=f"omega{k}") for k in range(16))
        n,j=Signal(range(16)),Signal(range(18))
        degree,shift=Signal(range(17)),Signal(range(18),init=1)
        b,d,coef=Signal(8,init=1),Signal(8),Signal(8)
        grows=Signal()
        errors=Signal(range(10))
        locations=Array(Signal(8,name=f"error_pos{k}") for k in range(8))
        values=Array(Signal(8,name=f"error_value{k}") for k in range(8))
        ch=[Signal(8,name=f"chien{k}") for k in range(9)]
        om=[Signal(8,name=f"omeval{k}") for k in range(16)]
        deriv=[Signal(8,name=f"derivative{k}") for k in range(4)]
        xp,ratio=Signal(8),Signal(8)
        verify=[Signal(8,name=f"verify{k}") for k in range(16)]
        inverse=Array(Const(v,8) for v in INVERSE)
        # One shared general product for the sequential BM/omega work.
        ma,mb=Signal(8),Signal(8)
        prod=variablemul(m,ma,mb,"shared")
        den=reduce(xor,deriv,Const(0,8))
        numerator=reduce(xor,om,Const(0,8))
        quotient=variablemul(m,numerator,inverse[den],"forney_div")
        magnitude=variablemul(m,xp,ratio,"forney_mul")
        # Syndrome and Chien multiplications by constants are separate XOR matrices.
        rawfix=rd.data ^ reduce(xor,[Mux((k<errors)&(locations[k]==pos),values[k],0) for k in range(8)],Const(0,8))
        badbyte=rd.data | Mux(pos==1,128,0)
        m.d.comb += [
            self.ir.eq((state==LOAD)&~self.abort),
            self.ov.eq((state==OUTPUT)&~self.abort),
            self.o.eq(Mux(self.bad,badbyte,rawfix)),
            self.sop.eq(pos==0),self.eop.eq(pos==187),
            wr.en.eq(self.iv&self.ir),wr.addr.eq(pos),wr.data.eq(self.i),rd.addr.eq(pos),
            ma.eq(0),mb.eq(0),
        ]
        with m.Switch(state):
            with m.Case(BM_D):
                m.d.comb += [ma.eq(lam[j]),mb.eq(syn[n-j])]
            with m.Case(BM_DECIDE):
                m.d.comb += [ma.eq(d),mb.eq(inverse[b])]
            with m.Case(BM_UPDATE):
                m.d.comb += [ma.eq(coef),mb.eq(Mux(j>=shift,prev[j-shift],0))]
            with m.Case(OM_ACC):
                m.d.comb += [ma.eq(lam[j]),mb.eq(syn[n-j])]
        with m.If(self.abort):
            m.d.sync += [state.eq(LOAD),pos.eq(0),self.bad.eq(0),self.corrected.eq(0),errors.eq(0)]
            for s in syn:m.d.sync += s.eq(0)
        with m.Else():
            with m.Switch(state):
                with m.Case(LOAD):
                    with m.If(wr.en):
                        with m.If(pos==0):
                            m.d.sync += [self.otag.eq(self.tag),errors.eq(0)]
                        for k,s in enumerate(syn):
                            m.d.sync += s.eq(Mux(pos==0,0,constmul(s,power(k)))^self.i)
                        with m.If(pos==203):
                            m.d.sync += [state.eq(CHECK),pos.eq(0)]
                        with m.Else():m.d.sync += pos.eq(pos+1)
                with m.Case(CHECK):
                    m.d.sync += [self.bad.eq(0),self.corrected.eq(0)]
                    with m.If(Cat(*syn)==0):m.d.sync += state.eq(OUTPUT)
                    with m.Else():m.d.sync += state.eq(BM_INIT)
                with m.Case(BM_INIT):
                    for k in range(17):m.d.sync += [lam[k].eq(k==0),prev[k].eq(k==0)]
                    m.d.sync += [degree.eq(0),shift.eq(1),b.eq(1),n.eq(0),state.eq(BM_START)]
                with m.Case(BM_START):
                    m.d.sync += [d.eq(syn[n]),j.eq(1),state.eq(BM_D)]
                with m.Case(BM_D):
                    with m.If(j<=degree):
                        m.d.sync += [d.eq(d^prod),j.eq(j+1)]
                    with m.Else():m.d.sync += state.eq(BM_DECIDE)
                with m.Case(BM_DECIDE):
                    with m.If(d==0):
                        m.d.sync += [shift.eq(shift+1),state.eq(BM_NEXT)]
                    with m.Else():
                        m.d.sync += [coef.eq(prod),grows.eq(2*degree<=n),j.eq(0),state.eq(BM_UPDATE)]
                        for k in range(17):m.d.sync += temp[k].eq(lam[k])
                with m.Case(BM_UPDATE):
                    m.d.sync += lam[j].eq(temp[j]^prod)
                    with m.If(j==16):
                        with m.If(grows):
                            for k in range(17):m.d.sync += prev[k].eq(temp[k])
                            m.d.sync += [degree.eq(n+1-degree),b.eq(d),shift.eq(1)]
                        with m.Else():m.d.sync += shift.eq(shift+1)
                        m.d.sync += state.eq(BM_NEXT)
                    with m.Else():m.d.sync += j.eq(j+1)
                with m.Case(BM_NEXT):
                    with m.If(n==15):m.d.sync += state.eq(BM_FINISH)
                    with m.Else():m.d.sync += [n.eq(n+1),state.eq(BM_START)]
                with m.Case(BM_FINISH):
                    invalid=reduce(xor,[],Const(0,1))
                    for k in range(17):invalid=invalid|((k>degree)&(lam[k]!=0))
                    with m.If((degree==0)|(degree>8)|invalid):
                        m.d.sync += [self.bad.eq(1),state.eq(OUTPUT)]
                    with m.Else():m.d.sync += [n.eq(0),state.eq(OM_START)]
                with m.Case(OM_START):
                    m.d.sync += [j.eq(0),d.eq(0),state.eq(OM_ACC)]
                with m.Case(OM_ACC):
                    with m.If((j<=degree)&(j<=n)):
                        m.d.sync += [d.eq(d^prod),j.eq(j+1)]
                    with m.Else():
                        m.d.sync += omega[n].eq(d)
                        with m.If(n==15):m.d.sync += state.eq(CH_INIT)
                        with m.Else():m.d.sync += [n.eq(n+1),state.eq(OM_START)]
                with m.Case(CH_INIT):
                    for k in range(9):m.d.sync += ch[k].eq(constmul(lam[k],power(-203*k)))
                    for k in range(16):m.d.sync += om[k].eq(constmul(omega[k],power(-203*k)))
                    for k in range(4):m.d.sync += deriv[k].eq(constmul(lam[2*k+1],power(-203*2*k)))
                    m.d.sync += [pos.eq(0),xp.eq(power(203)),errors.eq(0),state.eq(CH_SCAN)]
                with m.Case(CH_SCAN):
                    with m.If(reduce(xor,ch,Const(0,8))==0):
                        with m.If((errors==8)|(den==0)):
                            m.d.sync += [self.bad.eq(1),pos.eq(0),state.eq(OUTPUT)]
                        with m.Else():m.d.sync += [ratio.eq(quotient),state.eq(CH_VALUE)]
                    with m.Else():m.d.sync += state.eq(CH_NEXT)
                with m.Case(CH_VALUE):
                    m.d.sync += [locations[errors].eq(pos),values[errors].eq(magnitude),errors.eq(errors+1),state.eq(CH_NEXT)]
                with m.Case(CH_NEXT):
                    with m.If(pos==203):m.d.sync += state.eq(CH_DONE)
                    with m.Else():
                        m.d.sync += [pos.eq(pos+1),xp.eq(constmul(xp,power(-1))),state.eq(CH_SCAN)]
                        for k in range(9):m.d.sync += ch[k].eq(constmul(ch[k],power(k)))
                        for k in range(16):m.d.sync += om[k].eq(constmul(om[k],power(k)))
                        for k in range(4):m.d.sync += deriv[k].eq(constmul(deriv[k],power(2*k)))
                with m.Case(CH_DONE):
                    m.d.sync += pos.eq(0)
                    with m.If(errors!=degree):
                        m.d.sync += [self.bad.eq(1),state.eq(OUTPUT)]
                    with m.Else():m.d.sync += state.eq(VERIFY_INIT)
                with m.Case(VERIFY_INIT):
                    for s in verify:m.d.sync += s.eq(0)
                    m.d.sync += state.eq(VERIFY)
                with m.Case(VERIFY):
                    for k,s in enumerate(verify):m.d.sync += s.eq(constmul(s,power(k))^rawfix)
                    with m.If(pos==203):m.d.sync += [pos.eq(0),state.eq(VERIFY_DONE)]
                    with m.Else():m.d.sync += pos.eq(pos+1)
                with m.Case(VERIFY_DONE):
                    with m.If(Cat(*verify)==0):
                        m.d.sync += self.corrected.eq(errors)
                    with m.Else():m.d.sync += self.bad.eq(1)
                    m.d.sync += state.eq(OUTPUT)
                with m.Case(OUTPUT):
                    with m.If(self.ready):
                        with m.If(pos==187):m.d.sync += [pos.eq(0),state.eq(LOAD)]
                        with m.Else():m.d.sync += pos.eq(pos+1)
        return m

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    dut=Rs204()
    (args.output/"rs204.il").write_text(rtlil.convert(dut,name="rs204",ports=dut.ports()),newline="\n")
