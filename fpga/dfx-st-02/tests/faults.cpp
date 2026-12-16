// Deliberate split-channel stalls and stop at each point of no return.
#include "Vst02_hp.h"
#include "verilated.h"
#include <stdexcept>
#include <iostream>
using namespace std;
static Vst02_hp hp;
void check(bool p,const char *why){if(!p) throw runtime_error(why);}
void step(unsigned n=1){
    while(n--){
        hp.clk=0;hp.eval();hp.clk=1;hp.eval();hp.clk=0;hp.eval();
    }
}
void clear(){
    hp.req=hp.wvalid=hp.active=0;
    hp.m_axi_rvalid=hp.m_axi_rlast=hp.m_axi_arready=hp.m_axi_rresp=0;
    hp.m_axi_awready=hp.m_axi_wready=hp.m_axi_bvalid=hp.m_axi_bresp=0;
    check(!hp.busy,"cannot clear in flight");
    hp.clear=1;step();hp.clear=0;hp.active=1;hp.base=0x3e9e0000;
    step();check(!hp.busy&&!hp.fault,"clear");
}
void cmd(bool write,uint32_t off,unsigned len){
    hp.wr=write;hp.addr=off;hp.len=len;hp.req=1;hp.eval();check(hp.grant,"grant");step();
    hp.req=0;hp.eval();
}
void fill(unsigned n){
    for(unsigned i=0;i<n;++i){
        check(hp.wready && !hp.m_axi_awvalid && !hp.m_axi_wvalid,"uncommitted write leaked");
        hp.wdata=0xaabb0000+i;hp.wvalid=1;step();hp.wvalid=0;
    }
}
int main()try{
    hp.reset=1;step(4);hp.reset=0;clear();
    for(unsigned i=0;i<3;i++){
        if(i==2)hp.base=0x3e9e1000;
        cmd(i==0,i==0 ? 1 : i==1 ? 4092 : 0,15);
        check(hp.fault && !hp.busy && !hp.m_axi_arvalid && !hp.m_axi_awvalid,"unsafe address escaped");
        clear();
    }
    cmd(true,0,15);fill(15);hp.active=0;step();
    check(!hp.busy&&!hp.m_axi_awvalid&&!hp.m_axi_wvalid,"collect cancellation");
    clear();
    cmd(true,0xffffc0,15);fill(16);hp.active=0;
    hp.ring_awvalid=hp.ring_wvalid=1;hp.ring_awaddr=0x3e9e0000;
    hp.m_axi_wready=1;
    for(unsigned i=0;i<16;i++){
        check(hp.busy && !hp.ring_awready && !hp.ring_wready,"write ownership");
        check(hp.m_axi_awvalid && hp.m_axi_awaddr==0x3fffffc0 && hp.m_axi_awlen==15,"AW changed");
        check(hp.m_axi_wvalid && hp.m_axi_wdata==0xaabb0000+i && hp.m_axi_wlast==(i==15),"W changed");
        step();
    }
    hp.m_axi_wready=0;step(12);
    check(hp.m_axi_awvalid&&!hp.m_axi_wvalid&&hp.busy,"AW late");
    hp.m_axi_awready=1;step();hp.m_axi_awready=0;step(3);
    check(hp.busy&&hp.m_axi_bready,"B wait");
    hp.m_axi_bvalid=1;hp.m_axi_bresp=2;step();
    hp.m_axi_bvalid=hp.m_axi_bresp=0;
    check(hp.fault&&!hp.busy&&hp.m_axi_awaddr==hp.ring_awaddr,"BRESP");
    hp.m_axi_wready=1;step();hp.ring_wvalid=0;
    hp.active=hp.req=hp.wr=1;hp.addr=0;hp.len=0;
    hp.m_axi_awready=1;step();hp.ring_awvalid=0;
    hp.ring_bready=1;hp.m_axi_bvalid=1;hp.eval();
    check(hp.ring_bvalid && !hp.grant,"ring response");step();
    hp.ring_bready=0;clear();
    for(unsigned fault=0;fault<4;fault++){
        cmd(false,0x2000,2);if(!fault)hp.active=0;
        step(22);check(hp.busy && hp.m_axi_arvalid && hp.m_axi_araddr==0x3f002000,"AR lost");
        hp.m_axi_arready=1;step();hp.m_axi_arready=0;step(7);
        unsigned beats=fault==2 ? 2 : fault==3 ? 4 : 3;
        for(unsigned j=0;j<beats;j++){
            hp.m_axi_rdata=j+10;hp.m_axi_rvalid=1;
            hp.m_axi_rresp=(fault==1 && j==1)?2:0;
            hp.m_axi_rlast=j==beats-1;hp.eval();
            check(hp.busy&&hp.m_axi_rready,"read drain");
            if(!fault || hp.m_axi_rresp || ((j==2)!=(j==beats-1)) || hp.fault)check(!hp.rvalid,"poison leak");
            else check(hp.rvalid && hp.rdata==j+10,"R transfer");
            step();
        }
        check(!hp.busy && hp.fault==(fault!=0),"bad RRESP/RLAST handling");clear();
    }
    hp.ring_awvalid=hp.ring_wvalid=1;hp.m_axi_wready=1;hp.wr=hp.req=1;
    hp.eval();check(!hp.grant,"competing AW");step();hp.ring_wvalid=0;
    hp.m_axi_awready=1;step();hp.ring_awvalid=0;step();
    check(!hp.grant,"preempted ring before B");
    hp.ring_bready=hp.m_axi_bvalid=1;step();hp.ring_bready=hp.m_axi_bvalid=0;
    check(hp.grant,"ring never released");
    cout<<"PASS alignment, 4KiB, DDR limit, stop before AW, late AW, W/B drain, AR stop, RRESP, early/late RLAST, arbitration"<<endl;
}catch(const exception& e){cerr<<e.what()<<endl;return 1;}
