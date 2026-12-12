#include "Vts_dma.h"
#include "Vts_dma___024root.h"
#include "verilated.h"
#include <algorithm>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

struct Bench {
    Vts_dma d;
    std::mt19937 rng{0x444d4132};
    uint64_t cycles=0, bursts=0, records=0, words_checked=0, before_aw=0, splits=0;
    uint32_t expected_head=0, source_word=0, record_words=0;
    uint32_t awaddr=0, awlen=0;
    std::vector<uint32_t> wd, memory=std::vector<uint32_t>(32768*49);
    bool aw=false, wend=false, response=false, expected_fault=false;
    int response_delay=0;
    bool feed=true, random=true, aw_after_w=false;
    unsigned error_next=0;
    bool aw_stall=false,w_stall=false;
    uint32_t held_addr=0,held_len=0,held_data=0,held_last=0;

    void check(bool ok,const std::string& why) {
        if(!ok)throw std::runtime_error(why+" cycle="+std::to_string(cycles));
    }
    static uint32_t word(uint32_t n) {return n*0x9e3779b9u ^ (n>>7) ^ 0x53444232u;}
    void step() {
        d.clk=0;
        // Source remains stable until its VALID/READY handshake.
        if(!d.s_valid && feed && (!random || rng()%4)) {
            d.s_valid=1;d.s_data=word(source_word);
        }
        d.m_axi_awready=aw_after_w ? wend : (!random || rng()%3);
        d.m_axi_wready=!random || rng()%3;
        d.m_axi_bvalid=response && response_delay==0;
        d.m_axi_bresp=error_next;
        d.eval();
        if(aw_stall)check(d.m_axi_awvalid && d.m_axi_awaddr==held_addr && d.m_axi_awlen==held_len,"AW changed under stall");
        if(w_stall)check(d.m_axi_wvalid && d.m_axi_wdata==held_data && d.m_axi_wlast==held_last,"W changed under stall");
        check(d.m_axi_awsize==2 && d.m_axi_awburst==1 && d.m_axi_wstrb==15,"AXI attributes");
        bool old_idle=!d.busy;
        if(old_idle)check(!d.m_axi_awvalid && !d.m_axi_wvalid && !d.m_axi_bready && !aw && wd.empty() && !response,"idle with outstanding work");
        bool sa=d.s_valid && d.s_ready;
        bool wa=d.m_axi_wvalid && d.m_axi_wready;
        bool aa=d.m_axi_awvalid && d.m_axi_awready;
        bool ba=d.m_axi_bvalid && d.m_axi_bready;
        check(sa==wa,"stream/AXI handshake mismatch");
        aw_stall=d.m_axi_awvalid && !d.m_axi_awready;
        w_stall=d.m_axi_wvalid && !d.m_axi_wready;
        held_addr=d.m_axi_awaddr;held_len=d.m_axi_awlen;
        held_data=d.m_axi_wdata;held_last=d.m_axi_wlast;
        if(aa) {
            check(!aw && !response,"multiple addresses");
            aw=true;awaddr=d.m_axi_awaddr;awlen=d.m_axi_awlen;
            check(awlen<16 && (awaddr&3)==0,"burst shape");
            check((awaddr&4095)+(awlen+1)*4<=4096,"burst crosses 4 KiB");
            uint32_t expected_addr=d.base+(expected_head&32767)*196+record_words*4;
            check(awaddr==expected_addr,"record address");
            unsigned n=std::min({16u,49-record_words,1024-(awaddr&4095)/4});
            check(awlen+1==n,"burst split");
            if(n<16 && record_words+n<49)++splits;
        }
        if(wa) {
            check(!wend && !response,"extra data after LAST");
            if(!aw)++before_aw;
            check(d.m_axi_wdata==word(source_word),"data sequence");
            wd.push_back(d.m_axi_wdata);
            wend=d.m_axi_wlast;
            ++source_word;++words_checked;
        }
        if(aw && wend && !response) {
            check(wd.size()==awlen+1,"WLAST does not match AWLEN");
            check(record_words+wd.size()<=49,"record length");
            for(unsigned i=0;i<wd.size();++i)
                memory[(awaddr-d.base)/4+i]=wd[i];
            record_words+=wd.size();
            response=true;response_delay=random?rng()%11:2;
            ++bursts;
        } else if(response_delay>0) --response_delay;
        if(ba) {
            aw=wend=response=false;wd.clear();
            if(error_next)expected_fault=true;
            else if(record_words==49) {++expected_head;++records;record_words=0;}
        }
        if(d.clear && old_idle) {
            expected_head=0;expected_fault=false;record_words=0;
        } else if(old_idle && d.enable && d.s_valid && !expected_fault &&
                  uint32_t(expected_head-d.tail)<32768 &&
                  ((d.base&4095) || d.base>0x3f9e0000u)) expected_fault=true;
        d.clk=1;d.eval();++cycles;
        check(d.head==expected_head,"head publication");
        check(bool(d.fault)==expected_fault,"fault state");
        if(sa)d.s_valid=0;
        d.clk=0;d.eval();
    }
    void reset() {
        d.clk=0;d.enable=0;d.clear=0;d.reset=1;d.base=0x10000000;
        d.tail=0;d.s_valid=0;d.m_axi_awready=0;d.m_axi_wready=0;d.m_axi_bvalid=0;
        d.eval();d.clk=1;d.eval();d.clk=0;d.reset=0;d.eval();
        expected_head=source_word=record_words=0;
        aw=wend=response=expected_fault=aw_stall=w_stall=false;
        response_delay=0;wd.clear();feed=true;random=true;aw_after_w=false;error_next=0;
    }
    void until_head(uint32_t h, uint64_t budget=20000000) {
        uint64_t end=cycles+budget;
        while(d.head!=h && cycles<end)step();
        check(d.head==h,"head timeout");
    }
    void idle(unsigned n) {for(unsigned i=0;i<n;++i)step();}
    void stop() {
        d.enable=0;uint64_t end=cycles+10000;
        while(d.busy && cycles<end)step();
        check(!d.busy,"stop timeout");
    }
    void verify(unsigned slot,unsigned source_record) {
        for(unsigned i=0;i<49;++i)
            check(memory[slot*49+i]==word(source_record*49+i),"stored record");
    }
    void tests() {
        reset();d.enable=1;aw_after_w=true;until_head(40);stop();
        check(before_aw>0 && splits>0,"missing W-before-AW or 4K coverage");
        for(unsigned i=0;i<40;++i)verify(i,i);
        std::cout<<"PASS independent AW/W, random source/stalls, 4 KiB splits\n";

        reset();random=false;d.enable=1;uint64_t fill_start=cycles;until_head(32768);
        std::cout<<"Full-ring ideal-bus cycles="<<(cycles-fill_start)<<" records=32768\n";
        check(!d.busy,"full ring not idle");uint32_t old=source_word;
        idle(300);check(source_word==old && d.head==32768,"full ring consumed input");
        for(unsigned i:{0u,1u,32766u,32767u})verify(i,i);
        d.tail=2;until_head(32770);idle(50);
        verify(0,32768);verify(1,32769);verify(2,2);
        check(!d.busy && d.head==32770,"ring did not stop at full");
        std::cout<<"PASS 32768-record capacity, DDR slot wrap, retained records\n";

        reset();d.enable=1;random=false;
        while(source_word<9)step();
        d.enable=0;d.clear=1;
        while(d.busy)step();
        d.clear=0;check(d.head==1 && source_word==49,"stop/active clear split record");
        idle(40);check(d.head==1 && source_word==49,"stop started another record");
        verify(0,0);
        d.clear=1;step();d.clear=0;check(d.head==0,"idle clear");
        d.s_valid=0;source_word=0;d.enable=1;until_head(1);stop();verify(0,0);
        std::cout<<"PASS stop drains record, active clear ignored, idle clear restarts\n";

        for(unsigned fail_words:{16u,49u})for(unsigned code:{2u,3u}) {
            reset();d.enable=1;
            while(record_words<fail_words)step();
            error_next=code;
            while(!d.fault)step();
            check(d.head==0 && !d.busy,"failed burst published");
            uint32_t failed_words=source_word;idle(100);
            check(source_word==failed_words,"fault consumed more data");
            error_next=0;d.enable=0;d.clear=1;d.s_valid=0;feed=false;step();d.clear=0;
            source_word=0;feed=true;d.enable=1;until_head(2);stop();verify(0,0);verify(1,1);
        }
        std::cout<<"PASS BRESP failure leaves record unpublished; flush/clear recovers\n";

        for(uint32_t base:{0x10000004u,0x3fa00000u}) {
            reset();d.base=base;d.enable=1;idle(20);
            check(d.fault && !d.busy && !source_word,"invalid base issued traffic");
        }
        reset();d.base=0x3f9e0000u;d.enable=1;until_head(2);stop();
        std::cout<<"PASS DDR base alignment/range, highest valid base\n";

        reset();
        // State seeding tests the transition, without claiming 2^32 records.
        expected_head=0xfffffffeu;d.head=expected_head;d.tail=expected_head;
        d.rootp->ts_dma__DOT__head=expected_head;
        d.rootp->ts_dma__DOT__record_offset=32766*196;
        d.enable=1;until_head(2);stop();
        verify(32766,0);verify(32767,1);verify(0,2);verify(1,3);
        std::cout<<"PASS seeded 32-bit head wrap\n";
        std::cout<<"PASS ts_dma: cycles="<<cycles<<" records="<<records<<" bursts="<<bursts
                 <<" words="<<words_checked<<" W_before_AW="<<before_aw<<" page_splits="<<splits<<"\n";
    }
};
int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try {Bench b;b.tests();return 0;}
    catch(const std::exception& e){std::cerr<<"FAIL "<<e.what()<<"\n";return 1;}
}
