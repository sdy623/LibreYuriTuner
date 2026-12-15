#pragma once
#include "telemetry.hpp"
#include <algorithm>
#include <cstring>
#include <fstream>
#include <map>
#include <set>
#include <tuple>

namespace yuri {
using byte = uint8_t;
using Section = std::vector<byte>;
inline unsigned be(const byte *p) { return p[0]*256u+p[1]; }
inline u32 le(const byte* p) {
    return u32(p[0])|(u32(p[1])<<8)|(u32(p[2])<<16)|(u32(p[3])<<24);
}
inline u32 crc(const Section &s) {
    u32 r=UINT32_MAX;
    for (byte b:s) {
        r^=u32(b)<<24;
        for (int i=0;i<8;++i) r=(r<<1)^((r>>31)?0x04c11db7u:0);
    }
    return r;
}

struct Service {
    int pcr=-1;
    bool data=false;
    std::set<int> video,audio,carousel;
};
struct Pid {
    int cc=-1;
    std::array<byte,188> last{};
    Section partial;
    u64 packets=0, scrambled=0, errors=0, tei=0;
};
struct Network {
    // A frequency may carry multiple TS_IDs. Never infer the ONID from SID.
    std::map<int,int> onids;
    void note(int ts, int on) {
        auto it=onids.emplace(ts,on);
        if (!it.second && it.first->second!=on) it.first->second=0;
    }
    void nit(const Section& s) {
        const size_t end=s.size()-4;
        if(end<12) return;
        size_t i=10+(be(&s[8])&4095);
        if(i+2>end || i+2+(be(&s[i])&4095)!=end) return;
        i+=2;
        std::vector<std::pair<int,int>> rows;
        while(i+6<=end) {
            rows.emplace_back(be(&s[i]),be(&s[i+2]));
            i+=6+(be(&s[i+4])&4095);
        }
        if(i==end) for(auto [id,on]:rows) note(id,on);
    }
};

// A retune resets PSI, PID continuity and per-carrier error rates, but not
// the daemon's accounting. Fold counts once per run, never mix PID state.
struct TransportCounts {
    u64 packets=0, tei=0, cc=0, duplicates=0, malformed=0, scrambled=0;
    u64 corrected=0, corrected_packets=0, rs_bad=0, crc_errors=0, discontinuities=0;
    void add(const TransportCounts& other) {
        packets+=other.packets; tei+=other.tei; cc+=other.cc;
        duplicates+=other.duplicates; malformed+=other.malformed;
        scrambled+=other.scrambled; corrected+=other.corrected;
        corrected_packets+=other.corrected_packets; rs_bad+=other.rs_bad;
        crc_errors+=other.crc_errors; discontinuities+=other.discontinuities;
    }
    void write(std::ostream& out) const {
        out<<"\"packets\":"<<packets<<",\"cc\":"<<cc<<",\"tei\":"<<tei
           <<",\"duplicates\":"<<duplicates<<",\"malformed\":"<<malformed
           <<",\"signalled_discontinuities\":"<<discontinuities<<",\"psi_crc_errors\":"<<crc_errors
           <<",\"encrypted\":"<<scrambled<<",\"post_ca_scramble\":null,\"rs_bad_tags\":"<<rs_bad
           <<",\"rs_corrected_symbols\":"<<corrected<<",\"rs_corrected_packets\":"<<corrected_packets;
    }
};

struct Mux : TransportCounts {
    unsigned tsid;
    std::map<int,Pid> pid;
    std::map<int,int> pat;
    std::map<int,Service> services;
    // Only for the bounded one-IF discovery window. Keep raw ARIB text off LIST.
    bool inspect_pf=false;
    std::map<std::tuple<int,int,int,int>,Section> pf;
    std::map<int,Section> pat_parts;
    int pat_version=-1, last_part=-1;
    bool mismatched=false;
    explicit Mux(unsigned id):tsid(id){}
    void section(int id,const Section &s,Network &net) {
        if(s.size()<12 || !(s[1]&128) || !(s[5]&1) || s[6]>s[7]) return;
        if(crc(s)!=0) {++crc_errors; return;}
        size_t end=s.size()-4;
        unsigned ext=be(&s[3]);
        if(id==18 && inspect_pf && (s[0]==0x4e || s[0]==0x4f) && end>=14 && s[7]<=1) {
            int target=be(&s[8]);
            if((s[0]==0x4e)!=(unsigned(target)==tsid)) return;
            auto key=std::make_tuple(be(&s[10]),target,ext,s[6]);
            if(pf.size()<128 || pf.count(key)) pf[key]=s;
        } else if(id==0 && s[0]==0) {
            if(ext!=tsid) {mismatched=true;return;}
            if((end-8)%4) return;
            int v=(s[5]>>1)&31;
            if(pat_version!=v || last_part!=s[7]) {
                pat_parts.clear(); pat_version=v; last_part=s[7];
            }
            pat_parts[s[6]]=s;
            if(pat_parts.size()!=size_t(last_part+1)) return;
            std::map<int,int> next;
            for(const auto &part:pat_parts) {
                auto& data=part.second;
                for(size_t i=8;i<data.size()-4;i+=4) {
                    int sid=be(&data[i]), map_pid=be(&data[i+2])&8191;
                    if(!sid) continue;
                    if(map_pid<16 || map_pid==8191 || !next.emplace(sid,map_pid).second) return;
                }
            }
            for(auto [sid,old]:pat)
                if(!next.count(sid) || next.at(sid)!=old) services.erase(sid);
            pat.swap(next);
        } else if(id==16 && s[0]==0x40) {
            net.nit(s);
        } else if(id==17 && s[0]==0x42 && ext==tsid && end>=11) {
            net.note(tsid,be(&s[8]));
        } else if(s[0]==2 && !s[7] && pat.count(ext) && pat.at(ext)==id && end>=12) {
            Service info;
            info.pcr=be(&s[8])&8191;
            size_t i=12+(be(&s[10])&4095);
            while(i+5<=end) {
                int type=s[i], es=be(&s[i+1])&8191;
                if(type==0x0d) {info.data=true; info.carousel.insert(es);}
                if(type==1 || type==2 || type==0x1b || type==0x24) info.video.insert(es);
                if(type==3 || type==4 || type==15 || type==17) info.audio.insert(es);
                i+=5+(be(&s[i+3])&4095);
            }
            if(i==end) services[ext]=std::move(info);
        }
    }
    void append(int id,Section& buf,const byte *b,const byte *end,bool new_section,Network& net) {
        while(b<end && (!buf.empty() || new_section)) {
            if(buf.empty() && *b==0xff) return;
            if(buf.size()<3) {
                size_t n=std::min(size_t(end-b),3-buf.size());
                buf.insert(buf.end(),b,b+n); b+=n;
                if(buf.size()<3) return;
            }
            size_t len=3+(be(buf.data()+1)&4095);
            if(len<12 || len>4096) {buf.clear();return;}
            size_t n=std::min(size_t(end-b),len-buf.size());
            buf.insert(buf.end(),b,b+n); b+=n;
            if(buf.size()!=len) return;
            section(id,buf,net); buf.clear();
            if(!new_section) return;
        }
    }
    void packet(const byte *b,u32 tag,Network& net) {
        ++packets;
        if(tag&0x10000) ++rs_bad;
        else if(unsigned n=(tag>>17)&15) {corrected+=n; ++corrected_packets;}
        int id=be(b+1)&8191, af=(b[3]>>4)&3, c=b[3]&15;
        if(b[0]!=0x47) {++malformed;return;}
        Pid& p=pid[id];
        ++p.packets;
        if(b[3]&192) {++p.scrambled; ++scrambled;}
        if(b[1]&128) {++tei; ++p.tei; p.partial.clear();p.cc=-1;return;}
        if(id==8191) return;
        if(!af || (af==2 && b[4]!=183) || (af==3 && b[4]>182)) {
            ++malformed; p.cc=-1; p.partial.clear(); return;
        }
        if((af&2) && b[4] && (b[5]&128)) {
            p.cc=-1; p.partial.clear(); ++discontinuities;
        }
        if(p.cc>=0) {
            if((af&1) && c==p.cc && !std::memcmp(p.last.data(),b,188)) {++duplicates; return;}
            if(c!=((p.cc+(af&1))&15)) {++cc; ++p.errors; p.partial.clear();}
        }
        p.cc=c; std::memcpy(p.last.data(),b,188);
        if(!(af&1) || (b[3]&192) || (tag&0x10000)) {
            if(af&1) p.partial.clear();
            return;
        }
        if(id!=0 && id!=16 && id!=17 && !(id==18 && inspect_pf) &&
           std::none_of(pat.begin(),pat.end(),[id](const auto& x){return x.second==id;})) return;
        const byte* payload=b+((af&2)?5+b[4]:4);
        const byte* end=b+188;
        bool start=b[1]&64;
        if(start) {
            int pointer=*payload++;
            if(pointer>end-payload) {p.partial.clear(); return;}
            append(id,p.partial,payload,payload+pointer,false,net);
            p.partial.clear(); payload+=pointer;
        }
        append(id,p.partial,payload,end,start,net);
    }
    string json(unsigned sid) const {
        std::ostringstream out;
        out<<'{';
        write(out);
        out<<",\"rs_bad_ppm\":"<<(packets ? to_string(rs_bad*1e6/packets) : "null")
           <<",\"rs_corrected_packet_ppm\":"<<(packets ? to_string(corrected_packets*1e6/packets) : "null")
           <<",\"pmt_pid\":"<<(pat.count(sid)?to_string(pat.at(sid)):"null")
           <<",\"pids\":[";
        bool first=true;
        auto sv=services.find(sid);
        for(auto& [id,p]:pid) {
            if(!first) out<<',';
            first=false;
            const char *role="other";
            if(sv!=services.end()) {
                if(sv->second.video.count(id)) role="video";
                else if(sv->second.audio.count(id)) role="audio";
                else if(sv->second.carousel.count(id)) role="dsmcc";
                else if(id==sv->second.pcr) role="pcr";
            }
            out<<"{\"pid\":"<<id<<",\"role\":\""<<role<<"\",\"packets\":"<<p.packets
               <<",\"cc\":"<<p.errors<<",\"tei\":"<<p.tei<<",\"encrypted\":"<<p.scrambled<<'}';
        }
        return out.str()+"]}";
    }
};

using StationKey=std::tuple<int,int,int>;
struct Stations {
    std::map<StationKey,string> names;
    explicit Stations(const string &path) {
        if(path.empty()) return;
        std::ifstream f(path);
        string line;
        std::getline(f,line);
        if(!line.empty() && line.back()=='\r') line.pop_back();
        if (!f || line!="system\tonid\ttsid\tsid\tname")
            throw std::runtime_error("station table header");
        while(std::getline(f,line)) {
            if(!line.empty() && line.back()=='\r') line.pop_back();
            std::istringstream row(line);
            string system,a,b,c,name;
            std::getline(row,system,'\t');
            if(system!="ISDB-S") continue;
            std::getline(row,a,'\t'); std::getline(row,b,'\t'); std::getline(row,c,'\t');
            std::getline(row,name);
            StationKey k{number(a,65535,1),number(b,65535,1),number(c,65535,1)};
            if(name.empty() || name.find('\t')!=string::npos || !names.emplace(k,name).second)
                throw std::runtime_error("invalid or duplicate ISDB-S mapping");
        }
    }
    string lookup(int on,int ts,int sid) const {
        auto x=names.find({on,ts,sid});
        return x==names.end() ? "SID "+to_string(sid) : x->second;
    }
};
} // namespace yuri
