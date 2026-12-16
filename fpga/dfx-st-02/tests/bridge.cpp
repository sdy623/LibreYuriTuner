// Actual AXI-Lite host access, independent 40 MHz IQ / 80 MHz receive clock,
// and a byte-accurate AXI DDR slave with independent AW/W and randomized stalls.
#include "Visdb_pynq.h"
#include "verilated.h"
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
using namespace std;
static void check(bool ok,const char *why){if(!ok)throw runtime_error(why);}
struct Bench {
    Visdb_pynq d;
    ifstream iq;
    vector<uint32_t> mem=vector<uint32_t>(32768*49+(1<<22),0xdeadbeef);
    vector<uint32_t> beats;
    vector<bool> lasts;
    uint64_t cycles=0,samples=0,sample_count=0,bursts=0,writes=0,aw_stalls=0,w_stalls=0;
    uint32_t rng=0x293a8174,addr=0,len=0,previous_aw=0,previous_len=0,previous_data=0;
    bool feed=false,have_aw=false,bvalid=false,aw_held=false,w_held=false,previous_last=false;
    bool inject=false,fault_sent=false;
    unsigned pending=0,raddr=0,ar_hold=0,len_hold=0,rd_delay=0;
    uint64_t reads=0,scratch_words=0,ar_stalls=0;
    bool wait_ar=false,inject_read=false,freeze=false;
    unsigned delay=0,mode=0;
    Bench(const char *file):iq(file,ios::binary){
        check(bool(iq),"IQ open");
        iq.seekg(0,ios::end);
        auto bytes=iq.tellg();
        check(bytes>0 && uint64_t(bytes)%4==0,"expected complete ci16_le samples");
        sample_count=uint64_t(bytes)/4;
        iq.seekg(0,ios::beg);
        d.s_axi_aclk=d.adc_clk=0;
        d.s_axi_aresetn=0; d.adc_rst=1; d.sample_valid=0;
        d.s_axi_arvalid=d.s_axi_awvalid=d.s_axi_wvalid=d.s_axi_rready=d.s_axi_bready=0;
        step(64);d.s_axi_aresetn=1;d.adc_rst=0;step(16);
    }
    uint32_t random(){rng^=rng<<13;rng^=rng>>17;rng^=rng<<5;return rng;}
    void step(unsigned n=1){while(n--){
        if((cycles+1)*32/315 != cycles*32/315){
            d.sample_valid=feed && samples<sample_count;
            if(d.sample_valid){int16_t z[2];check(bool(iq.read((char*)z,4)),"IQ EOF");d.sample_i=z[0];d.sample_q=z[1];++samples;}
            d.adc_clk=1;d.eval();d.adc_clk=0;d.eval();
        }
        bool stall=mode==1 && cycles%160000<24000;
        if(mode==2 && samples>900000 && samples<1020000)stall=true;
        stall=stall || freeze;
        d.m_axi_arready=!pending && !stall && random()%5;
        d.m_axi_rvalid=pending && !rd_delay && !stall && random()%6;
        d.m_axi_rlast=pending==1;
        d.m_axi_rresp=inject_read ? 2 : 0;
        d.m_axi_rdata=pending ? mem[raddr] : 0;
        d.m_axi_awready=!have_aw && !bvalid && !stall && random()%4!=0;
        d.m_axi_wready=!bvalid && beats.size()<16 && !stall && random()%5!=0;
        d.m_axi_bvalid=bvalid;d.m_axi_bresp=bvalid && fault_sent?2:0;
        d.eval();
        if(wait_ar)check(d.m_axi_arvalid && d.m_axi_araddr==ar_hold && d.m_axi_arlen==len_hold,"AR unstable");
        wait_ar=d.m_axi_arvalid && !d.m_axi_arready;
        if(wait_ar){ ar_hold=d.m_axi_araddr;len_hold=d.m_axi_arlen;++ar_stalls; }
        if(rd_delay)--rd_delay;
        if(d.m_axi_rvalid){
            check(pending && d.m_axi_rready,"R not drained");
            --pending;++raddr;++reads;
        }
        if(d.m_axi_arvalid && d.m_axi_arready){
            uint32_t a=d.m_axi_araddr,l=d.m_axi_arlen+1;
            check(!pending && l<=16 && !(a&3) && (a&4095)+4*l<=4096 &&
                  a>=0x10620000 && uint64_t(a)+4*l<=0x11620000 &&
                  d.m_axi_arburst==1 && d.m_axi_arsize==2,"bad scratch read");
            pending=l;raddr=(a-0x10000000)/4;rd_delay=4+random()%14;
        }
        if(aw_held)check(d.m_axi_awvalid && d.m_axi_awaddr==previous_aw && d.m_axi_awlen==previous_len,"AW unstable under stall");
        if(w_held)check(d.m_axi_wvalid && d.m_axi_wdata==previous_data && bool(d.m_axi_wlast)==previous_last,"W unstable under stall");
        aw_held=d.m_axi_awvalid&&!d.m_axi_awready;
        w_held=d.m_axi_wvalid&&!d.m_axi_wready;
        if(aw_held){previous_aw=d.m_axi_awaddr;previous_len=d.m_axi_awlen;++aw_stalls;}
        if(w_held){previous_data=d.m_axi_wdata;previous_last=d.m_axi_wlast;++w_stalls;}
        bool ah=d.m_axi_awvalid&&d.m_axi_awready,wh=d.m_axi_wvalid&&d.m_axi_wready,bh=bvalid&&d.m_axi_bready;
        uint32_t aa=d.m_axi_awaddr,al=d.m_axi_awlen,wd=d.m_axi_wdata;
        bool wl=d.m_axi_wlast;
        if(ah){
            check(d.m_axi_awsize==2 && d.m_axi_awburst==1,"AXI write attributes");
            check(al<16 && !(aa&3) && (aa&4095)+4*(al+1)<=4096,"burst alignment/4KiB");
            check(aa>=0x10000000 && uint64_t(aa)+4*(al+1)<=0x10000000+mem.size()*4,"DDR bounds");
        }
        if(wh)check(d.m_axi_wstrb==15,"partial word write");
        d.s_axi_aclk=1;d.eval();d.s_axi_aclk=0;d.eval();++cycles;
        if(bh){bvalid=false;have_aw=false;beats.clear();lasts.clear();delay=0;}
        if(ah){have_aw=true;addr=aa;len=al+1;}
        if(wh){beats.push_back(wd);lasts.push_back(wl);}
        if(have_aw && beats.size()==len && !bvalid){
            if(delay==0){
                for(unsigned i=0;i<len;i++){
                    check(lasts[i]==(i==len-1),"WLAST at wrong beat");
                    mem[(addr-0x10000000)/4+i]=beats[i];
                }
                if(addr>=0x10620000)scratch_words+=len;else writes+=len;++bursts;delay=1+random()%13;
                if(inject){fault_sent=true;inject=false;}
            }else if(--delay==0)bvalid=true;
        }
    }}
    unsigned read(unsigned a){
        d.s_axi_araddr=a;d.s_axi_arvalid=1;d.eval();check(d.s_axi_arready,"ARREADY");step();d.s_axi_arvalid=0;d.s_axi_araddr=0;
        for(unsigned i=0;!d.s_axi_rvalid&&i<5;i++)step();
        check(d.s_axi_rvalid&&d.s_axi_rresp==0,"RRESP");unsigned v=d.s_axi_rdata;
        step(3);check(d.s_axi_rvalid&&d.s_axi_rdata==v,"R held");d.s_axi_rready=1;step();d.s_axi_rready=0;return v;
    }
    void write(unsigned a,unsigned v,unsigned resp=0){
        d.s_axi_awaddr=a;d.s_axi_wdata=v;d.s_axi_wstrb=15;
        auto aw=[&](){d.s_axi_awvalid=1;d.eval();check(d.s_axi_awready,"AWREADY");step();d.s_axi_awvalid=0;};
        auto w=[&](){d.s_axi_wvalid=1;d.eval();check(d.s_axi_wready,"WREADY");step();d.s_axi_wvalid=0;};
        if(cycles&1){aw();step(2);w();}else{w();step(2);aw();}
        step(3);check(d.s_axi_bvalid&&d.s_axi_bresp==resp,"BRESP");d.s_axi_bready=1;step();d.s_axi_bready=0;
    }
};
int main(int argc,char **argv)try{
    if(argc!=2)return 2;Verilated::threadContextp()->threads(1);Bench b(argv[1]);
    char op;unsigned a,v;
    while(cin>>op>>a){
        uint64_t result=0;
        if(op=='e'){cin>>v;b.write(a,v,2);}else if(op=='r')result=b.read(a);
        else if(op=='w'){cin>>v;b.write(a,v);}
        else if(op=='s'){b.feed=true;b.step(a);}
        else if(op=='n')result=b.samples;
        else if(op=='c')result=b.cycles;
        else if(op=='p')b.mode=a;
        else if(op=='f')b.inject=true;
        else if(op=='m'){
            cin>>v;check(uint64_t(a)+v<=b.mem.size(),"memory read bounds");
            for(unsigned i=0;i<v;i++)cout<<b.mem[a+i]<<" ";cout<<endl;continue;
        }else if(op=='z'){
            cout<<b.bursts<<" "<<b.writes<<" "<<b.aw_stalls<<" "<<b.w_stalls<<endl;continue;
        }else return 3;
        cout<<result<<endl;
    }
    cerr<<"PASS AXI DDR cycles="<<b.cycles<<" IQ="<<b.samples<<" bursts="<<b.bursts<<" words="<<b.writes<<" AW/W stalls="<<b.aw_stalls<<"/"<<b.w_stalls<<endl;
    b.d.final();return 0;
}catch(const exception& e){cerr<<"FAIL "<<e.what()<<endl;return 1;}
