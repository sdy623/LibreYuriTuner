#define main interactive_bridge
#include "bridge.cpp"
#undef main
int main(int argc,char **argv)try{
    Verilated::threadContextp()->threads(1);
    Bench b(argv[1]);
    b.write(0x400,2);
    auto begin=[&](int code){
        b.d.sample_i=code;
        b.write(0x200,0x10000000);
        b.write(0x204,1);b.write(16,1);
    };
    auto finish=[&](){
        b.write(0x204,0);b.write(0x400,0,2);b.write(0x204,2);b.step(64);
        check(!b.read(0x428) && !b.read(0x204) && !b.read(0x48) && !b.read(0x200) && b.read(0x404)==6,"clear or ready");
        b.write(0x400,0);check(!b.read(0x424),"leak");
        b.write(0x400,2);
    };
    for(auto p:vector<pair<int,int>>{{1,16},{2,1},{3,2},{5,4},{6,16},{8,64}}){
        begin(p.first);b.step(50);
        check(b.read(0x428)==p.second && !b.read(0x48),"wrong media status");
        b.write(16,0);b.step(128);
        check(b.read(0x428)==p.second,"stop must retain fault");
        b.write(16,1,2);finish();
    }
    for(int code:{4,7}){
        b.freeze=true;begin(code);
        b.step(code==4?5800:500);
        check(b.d.m_axi_awvalid && b.d.m_axi_wvalid && b.read(0x204)==3,"not in flight");
        b.write(16,0);b.step(100);
        b.write(0x204,2,2);b.write(0x400,0,2);
        check(b.d.m_axi_awvalid && b.d.m_axi_wvalid && b.read(0x204)==3,"stop withdrew burst");
        b.freeze=false;b.step(2000);
        check(!b.read(0x428) && b.read(0x204)==1 && !b.read(0x5c),"drain");
        check(b.read(0x48)==(code==7) && b.scratch_words==16,"partial publication");
        b.write(0x4c,b.read(0x48));finish();
    }
    b.inject=true;begin(4);b.step(7000);
    check(b.fault_sent && b.read(0x204)==5 && !b.read(0x48),"missing B fault");
    b.write(16,0);b.write(16,1,2);b.write(0x400,0,2);
    cout<<"PASS static shell: profile, corrupt sync, FEC, k gap, marker, IQ loss, sticky/clear, stop during scratch & ring, AXI error blocks RUN/isolation"<<endl;
}catch(const exception& e){cerr<<"FAIL "<<e.what()<<endl;return 1;}
