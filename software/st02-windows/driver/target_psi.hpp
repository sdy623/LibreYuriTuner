// Small bounded PSI parser for the selected T service; no remuxing or
// synthetic PAT/PMT. CAT handling belongs to the separate player boundary.
class TargetPsi {
    using Bytes=std::vector<BYTE>;
    struct Part {
        Bytes bytes;
        int cc=-1;
        void reset() { bytes.clear(); cc=-1; }
    } pat,pmt;
    unsigned tsid,sid;
    int pid=-1;
    bool ready=false;

    static unsigned u16(const BYTE* p) { return unsigned(p[0])<<8 | p[1]; }
    static bool valid(const Bytes& s) {
        if (s.size()<12 || !(s[1]&0x80) || !(s[5]&1) || s[6]>s[7]) return false;
        std::uint32_t crc=UINT32_MAX;
        for (auto b:s) {
            crc^=std::uint32_t(b)<<24;
            for (int i=0;i<8;i++) crc=(crc<<1)^((crc>>31)?0x04c11db7u:0);
        }
        return crc==0;
    }
    void section(const Bytes& s,bool ispat) {
        if (!valid(s)) return;
        const size_t end=s.size()-4;
        const auto extension=u16(s.data()+3);
        if (ispat) {
            if (s[0]!=0 || (end-8)%4) return;
            require(extension==tsid);  // Never start TVTest with a wrong valid mux.
            for (size_t i=8;i<end;i+=4) {
                if (u16(s.data()+i)!=sid) continue;
                const auto n=int(u16(s.data()+i+2)&0x1fff);
                if (n<16 || n>=8191) continue;
                if (n!=pid) pmt.reset();
                pid=n;
                break;
            }
        } else if (s[0]==2 && extension==sid && end>=12 && s[6]==0 && s[7]==0) {
            size_t i=12+(u16(s.data()+10)&0xfff);
            const auto first=i;
            while (i+5<=end) i+=5+(u16(s.data()+i+3)&0xfff);
            ready=(i==end && first<end);
        }
    }
    void append(Part& part,const BYTE* p,const BYTE* end,bool first,bool ispat) {
        while (p<end && (first || !part.bytes.empty())) {
            const size_t have=part.bytes.size();
            if (!have && *p==0xff) return;
            const size_t total=have<3 ? 3 : 3+(u16(part.bytes.data()+1)&0xfff);
            if ((total<12 && have>=3) || total>1024) { part.bytes.clear(); return; }
            const auto n=std::min(size_t(end-p),total-have);
            part.bytes.insert(part.bytes.end(),p,p+n);
            p+=n;
            if (have>=3 && part.bytes.size()==total) {
                section(part.bytes,ispat);
                part.bytes.clear();
                if (!first) return;
            }
        }
    }
public:
    TargetPsi(unsigned transport,unsigned service):tsid(transport),sid(service){}
    bool accept(const BYTE* p) {
        const auto id=int(u16(p+1)&0x1fff);
        if (id!=0 && id!=pid) return ready;
        Part& part=id==0?pat:pmt;
        const bool start=(p[1]&0x40)!=0;
        if ((p[1]&0x80) || (p[3]&0xc0)) { part.reset(); return ready; }
        if (!(p[3]&0x10)) return ready;
        const int cc=p[3]&15;
        if (part.cc==cc) return ready;
        if (part.cc!=-1 && cc!=((part.cc+1)&15)) part.bytes.clear();
        part.cc=cc;
        size_t off=p[3]&0x20 ? size_t(p[4])+5 : 4;
        if (off>=188) { part.reset(); return ready; }
        if (start) {
            auto n=p[off++];
            if (n>188-off) { part.reset(); return ready; }
            append(part,p+off,p+off+n,false,id==0);
            off+=n;
            part.bytes.clear();
        }
        append(part,p+off,p+188,start,id==0);
        return ready;
    }
};
