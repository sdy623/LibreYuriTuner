#define main interactive_bridge
#include "bridge.cpp"
#undef main
#include <cstring>
int main(int argc,char **argv) try {
    check(argc==4,"IQ full.ts out.ddr");
    Verilated::threadContextp()->threads(1);
    Bench b(argv[1]);
    ifstream ref(argv[2],ios::binary);
    ofstream out(argv[3],ios::binary);
    check(bool(ref)&&bool(out),"file");
    check(b.read(0x404)==6 && b.read(0x420)==0x54534632 && b.read(0x408)==0x44465831,"isolated T");
    b.write(0x200,0x10000000,2);
    b.write(0x400,2);
    check(b.read(0x40)==0x54535432 && b.read(0x424)==0x1000000 && !b.read(0x300) && b.read(12)==8126983,"ABI");
    b.write(16,1,2);b.write(0x304,1,2);b.write(0x6c,0x10004,2);
    b.write(0x204,2);b.write(0x200,0x3e9e1000,2);b.write(0x200,0x10000001,2);
    b.write(0x200,0x10000000);b.write(0x204,1);b.write(16,1);
    b.step(256);check(b.read(20)&1,"ADC online");
    b.write(0x400,0,2);b.write(0x204,0,2);
    b.feed=true;
    uint32_t tail=0;
    auto drain=[&](){
        uint32_t head=b.read(0x48),fault=b.read(0x428);
        if(fault || b.read(0x204)&4 || b.read(0x50) || b.read(0x54)){
            cerr<<"fault="<<fault<<" dma="<<b.read(0x204)<<" front="<<b.read(0x41c)
                <<" reject="<<b.read(0x418)<<" drop="<<b.read(0x50)<<" malformed="<<b.read(0x54)
                <<" cycle="<<b.cycles<<" carrier="<<b.read(0x40c)<<" frames="<<b.read(0x430)
                <<" head="<<head<<" reads="<<b.reads<<" scratch="<<b.scratch_words<<endl;
            throw runtime_error("HW fault");
        }
        check(head-tail<=32768,"overrun");
        for(;tail!=head;tail++){
            uint32_t *w=&b.mem[(tail&32767)*49];
            check((w[0]&255)==0x47 && !w[47] && w[48]==tail,"ring tag/sync/sequence");
            if(tail<73728){
                uint8_t gold[188];
                check(bool(ref.read((char*)gold,188)),"reference short");
                if(memcmp(w,gold,188)){
                    cerr<<"packet "<<tail<<" got "<<hex<<w[0]<<dec<<endl;
                    throw runtime_error("TS differs");
                }
            }
            out.write((char*)w,196);
        }
        b.write(0x4c,head);
    };
    for(unsigned i=0;b.samples<b.sample_count;i++){
        b.step(800000);drain();
        if(!(i%20))cout<<"IQ="<<b.samples<<" TS="<<tail<<" frames="<<b.read(0x430)<<" corrected="<<b.read(0x42c)<<" peak="<<b.read(0x58)<<endl;
    }
    b.feed=false;
    for(int i=0;i<24 && tail<73728;i++){b.step(800000);drain();}
    b.step(400000);drain();
    auto carriers=b.read(0x40c),peak=b.read(0x58),frames=b.read(0x430),corrected=b.read(0x42c);
    check(carriers==24535056 && tail>=73728 && frames==20 && ref.peek()==EOF && (b.read(20)&2),"incomplete");
    b.write(16,0);b.step(20000);drain();
    check(!(b.read(0x204)&6) && !b.pending && !b.have_aw && !b.bvalid,"undrained");
    check(b.read(0x64)==tail && b.writes==tail*49ULL && !b.read(0x5c),"accounting");
    b.write(0x204,0);b.write(0x400,0,2);
    b.write(0x204,2);b.step(256);check(b.read(0x404)==6,"not safe");
    b.write(0x400,0);
    check(!b.read(0x40) && !b.read(0x48) && !b.read(0x40c) && !b.read(0x424) && !b.read(0x42c),"leak");
    out.close();check(bool(out),"output");
    cout<<"PASS T IQ="<<b.samples<<" carriers="<<carriers<<" TS="<<tail<<" exact=73728 frames="<<frames<<" corrected="<<corrected
        <<" peak="<<peak<<" ring_wraps="<<tail/32768<<" bursts="<<b.bursts<<" scratch_w="<<b.scratch_words
        <<" scratch_r="<<b.reads<<" stalls="<<b.aw_stalls<<"/"<<b.w_stalls<<"/"<<b.ar_stalls<<" isolated=yes"<<endl;
    b.d.final();return 0;
}catch(const exception& e){cerr<<"FAIL "<<e.what()<<endl;return 1;}
