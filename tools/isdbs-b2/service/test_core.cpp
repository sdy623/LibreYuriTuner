#include "mux.hpp"
#include <cassert>
#include <iostream>
using namespace yuri;

void test_snapshot() {
    Bank bank;
    Sample s{};
    s[Epoch]=UINT32_MAX;s[Flags]=3;s[Head]=s[Accepted]=UINT32_MAX-5;
    s[Cycles]=UINT32_MAX-1;s[Drops]=2;s[TsDrops]=3;s[Malformed]=4;s[TsErrors]=7;
    bank.push(s,1000);
    s[Head]=s[Accepted]=20;s[Cycles]=7;
    bank.push(s,2000);
    assert(bank.run[Cycles]==(1ULL<<32)+7 && bank.wraps==1);
    assert(bank.total[Head]==(1ULL<<32)+20);
    auto json=bank.json(2010);
    assert(json.find("\"d\":5,\"e\":11,")!=string::npos);
    s[Epoch]=0;s[Cycles]=2;s[Head]=s[Accepted]=50;
    bank.push(s,3000);
    assert(bank.total[Cycles]==(1ULL<<32)+9 && bank.changes==1);
    assert(bank.total[Accepted]==(1ULL<<32)+50);
    bank.drained("52 52 2 4 2 0 52 16");
    assert(bank.total[Head]==(1ULL<<32)+52);
    bank.begin();
    bank.update("2 3 1 0 0 0 141 47 45 0 0 1 0 47 94 0 0 0 1 200 28.50 -1",4000);
    assert(bank.locked() && bank.rssi=="28.500000" && bank.gain=="-1.000000");
    assert(bank.total[Head]==(1ULL<<32)+99 && bank.run[Head]==47);
    bank.push(bank.raw,70000);
    assert(bank.stale_gaps==1);
}

void test_transport() {
    Network net;
    Mux m(16400);
    byte p[188]={0x47,1,64,0x10};
    m.packet(p,1u<<17,net);
    m.packet(p,0,net);
    p[3]=0x13;
    m.packet(p,1u<<16,net);
    p[1]|=128;
    m.packet(p,0,net);
    p[1]=1;p[3]=0xf7;p[4]=9;p[5]=128;
    m.packet(p,0,net);
    assert(m.packets==5 && m.tei==1 && m.duplicates==1 && m.cc==1 && m.discontinuities==1);
    assert(m.corrected_packets==1 && m.corrected==1 && m.rs_bad==1 && m.scrambled==1);
    TransportCounts historical;
    historical.packets=UINT32_MAX;
    historical.add(m);
    assert(historical.packets==(1ULL<<32)+4 && historical.cc==1 && historical.rs_bad==1);
    // A damaged table must not authorize tuning, even with valid TS framing.
    p[1]=0x40;p[2]=0;p[3]=0x10;p[4]=0;
    byte bad[]={0,0xb0,13,0x40,0x10,0xc1,0,0,0,151,0xe1,1,0,0,0,0};
    std::copy(std::begin(bad),std::end(bad),p+5);
    m.packet(p,0,net);
    assert(m.crc_errors && m.services.empty() && m.pat.empty());
}

int main() {
    test_snapshot();test_transport();
    Bank b;
    string line;
    u64 n=0, initial=0;
    while(std::getline(std::cin,line)) {
        b.update(line,n++*10000);
        if(n==1) initial=b.total[Cycles];
    }
    if(n) {
        assert(n==62 && b.wraps==11 && b.total[Cycles]-initial==48000078792ULL);
        assert(b.total[Accepted]==6937600 && b.total[Filtered]==13875200);
        assert(b.total[Bad]==0 && b.total[Cycles]>UINT32_MAX);
        std::cout<<b.json(n*10000)<<"\n";
    }
}
