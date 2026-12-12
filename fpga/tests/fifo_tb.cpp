#include "Vts_fifo.h"
#include "Vts_fifo___024root.h"
#include "verilated.h"
#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

using namespace std;
struct Bench {
    Vts_fifo d;
    mt19937 random{0x53444232};
    deque<array<uint32_t,49>> queue;
    vector<uint32_t> input;
    uint32_t sequence=0, accepted=0, filtered=0, dropped=0, malformed=0, peak=0;
    uint32_t first_tag=0, saved_data=0;
    bool chosen=false, full=false, corrupt=false, stalled=false;
    unsigned out_pos=0;
    uint64_t cycles=0, checked_words=0, packets=0, aborts=0;

    void require(bool value,const char *what) {
        if(!value) throw runtime_error(string(what)+" cycle="+to_string(cycles));
    }
    void tick() {
        d.clk=0;d.eval();
        bool pop = false;
        size_t old_level=queue.size();
        if(d.reset) {
            queue.clear();input.clear();out_pos=0;sequence=0;
            accepted=filtered=dropped=malformed=peak=0;
            stalled=false;
        } else {
            if(stalled) require(d.m_valid && d.m_data==saved_data,"output changed under stall");
            if(d.m_valid) {
                require(!queue.empty(),"uncommitted output");
                require(d.m_data==queue.front()[out_pos],"payload/metadata mismatch");
                ++checked_words;
                if(d.m_ready) {
                    if(++out_pos==49) {out_pos=0;pop=true;}
                }
            }
            stalled=d.m_valid && !d.m_ready;saved_data=d.m_data;
            if(d.abort_packet) {input.clear();++aborts;}
            else if(d.valid) {
                if(input.empty()) {
                    chosen=!(d.filter_cfg & 0x10000) || (d.filter_cfg & 0xffff)==(d.tag & 0xffff);
                    full=old_level==128;
                    corrupt=(d.data & 255)!=0x47;
                    first_tag=d.tag;
                } else corrupt|=first_tag!=d.tag;
                input.push_back(d.data);
                if(d.last) {
                    ++packets;
                    if(input.size()!=47 || corrupt) ++malformed;
                    else if(!chosen) ++filtered;
                    else if(full) ++dropped;
                    else {
                        array<uint32_t,49> record{};
                        for(unsigned i=0;i<47;i++) record[i]=input[i];
                        record[47]=d.tag;record[48]=sequence;
                        queue.push_back(record);++accepted;
                    }
                    ++sequence;input.clear();
                }
            }
            if(pop) queue.pop_front();
            if(queue.size()>peak) peak=queue.size();
        }
        d.clk=1;d.eval();d.clk=0;d.eval();++cycles;
        require(d.level==queue.size(),"level");require(d.accepted==accepted,"accepted");
        require(d.filtered==filtered,"filtered");require(d.dropped==dropped,"dropped");
        require(d.malformed==malformed,"malformed");require(d.peak==peak,"peak");
        if(d.reset) require(!d.m_valid,"valid while reset");
    }
    void reset() {d.valid=0;d.abort_packet=0;d.reset=1;tick();d.reset=0;tick();}
    void idle(unsigned n, bool ready) {
        d.valid=0;d.last=0;d.m_ready=ready;
        while(n--) tick();
    }
    void packet(unsigned length=47, uint32_t tag=0x4010, int kind=0, bool random_flow=false) {
        uint32_t start_cfg=d.filter_cfg;
        for(unsigned i=0;i<length;i++) {
            if(random_flow) idle(random()%4,random()%3!=0);
            d.valid=1;d.last=i+1==length;
            d.tag=tag ^ (kind==2 && i==25 ? 1:0);
            d.data=random();if(!i) d.data=(d.data & 0xffffff00)|(kind==1 ? 0x46:0x47);
            if(kind==3 && i==20) d.filter_cfg=start_cfg ^ 0x10001;
            if(random_flow) d.m_ready=random()%4!=0;
            tick();
        }
        d.valid=0;d.last=0;
    }
    void drain() {
        for(unsigned i=0;i<20000 && !queue.empty();i++) idle(1,true);
        require(queue.empty(),"drain timeout");idle(3,true);
    }
};

int main() try {
    Verilated::threadContextp()->threads(1);
    Bench b;b.d.filter_cfg=0;b.d.m_ready=0;b.reset();
    // Adjacent input packets; full queue keeps first 128 and drops all newer.
    for(unsigned i=0;i<140;i++) b.packet();
    b.require(b.accepted==128 && b.dropped==12 && b.peak==128,"full case");
    b.d.filter_cfg=0x17fe0;b.packet();
    b.require(b.filtered==1 && b.dropped==12,"filtered full packet counted as drop");
    b.drain();
    // A packet rejected at its first word remains rejected even if room opens.
    b.d.filter_cfg=0;b.d.m_ready=0;
    for(unsigned i=0;i<128;i++) b.packet();
    b.d.valid=1;b.d.last=0;b.d.tag=0x4010;b.d.data=0x47;b.tick();
    b.idle(80,true);
    for(unsigned i=1;i<47;i++) {
        b.d.valid=1;b.d.last=i==46;b.d.data=b.random();b.tick();
    }
    b.d.valid=0;b.d.last=0;
    b.require(b.dropped==13,"first-word reservation changed mid packet");b.drain();
    // Sustained adjacent packets with active downstream; includes dense-RAM wrap.
    for(unsigned i=0;i<512;i++) b.packet();
    b.drain();
    // Changing enable or ID mid packet applies only to the next packet.
    b.d.filter_cfg=0x14010;b.packet(47,0x4010,3);b.packet(47,0x4010);
    b.d.filter_cfg=0x17fe0;b.packet(47,0x4010,3);b.packet(47,0x4010);
    b.packet(1);b.packet(46);b.packet(48);b.packet(100);
    b.packet(47,0x4010,1);b.packet(47,0x4010,2);b.drain();
    // Abort a partial packet while preserving queued complete records.
    b.d.filter_cfg=0;b.d.m_ready=0;b.packet();
    for(unsigned i=0;i<17;i++){b.d.valid=1;b.d.last=0;b.d.tag=0x4010;b.d.data=0x47;b.tick();}
    b.d.abort_packet=1;b.d.last=1;b.tick();b.d.abort_packet=0;b.d.valid=0;
    b.packet();b.drain();
    // Abort an empty input and an output stalled at metadata.
    b.packet();b.idle(47,true);b.d.abort_packet=1;b.idle(8,false);
    b.d.abort_packet=0;b.drain();
    for(unsigned i=0;i<3500;i++) {
        if(i%137==0) b.d.filter_cfg=(i%2?0x14010:0x17fe0);
        if(i%199==0) b.d.filter_cfg=0;
        b.packet(i%71==0 ? 52:47, (i%2 ? 0x4010:0x7fe0)|(b.random()%128<<16),i%89==0 ? 3:0,true);
        if(i%211==0) b.drain();
    }
    b.drain();
    // Sequence wrap is state seeded, not 2^32 packets of simulation.
    b.d.rootp->ts_fifo__DOT__source_seq=0xfffffffe;b.sequence=0xfffffffe;
    b.d.filter_cfg=0;b.packet();b.packet();b.packet();b.drain();
    b.d.m_ready=0;b.packet();b.d.valid=1;b.d.last=0;b.d.data=0x47;b.tick();
    b.reset();b.packet();b.drain();
    cout<<"PASS ts_fifo cycles="<<b.cycles<<" input_packets="<<b.packets
        <<" checked_words="<<b.checked_words<<" abort_cycles="<<b.aborts<<endl;
    b.d.final();return 0;
} catch(const exception& e) {cerr<<"FAIL "<<e.what()<<endl;return 1;}
