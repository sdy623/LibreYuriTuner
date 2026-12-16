#include "mux.hpp"
#include "symbols.hpp"
#include <chrono>
#include <csignal>
#include <cerrno>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <fcntl.h>
#include <arpa/inet.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <poll.h>
#include <unistd.h>

using namespace yuri;
namespace {
volatile sig_atomic_t quit=0;
void interrupted(int) { quit=1; }
u64 ms() {
    using namespace std::chrono;
    return duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count();
}
int check(int n,const char* err) {
    if(n<0) throw std::runtime_error(string(err)+": "+strerror(errno));
    return n;
}
struct Options {
    string python="/usr/bin/python3", worker, stations;
    bool hardware=false, nhk=false, fast=false, symbols=false, terrestrial=false;
    int port=21520, dwell=1800;
    Options(int argc,char**argv) {
        for(int i=1;i<argc;i++) {
            string flag=argv[i];
            if(flag=="--nhk-opt-in") {nhk=true;continue;}
            if(flag=="--fast-switch") {fast=true;continue;}
            if(flag=="--symbols") {symbols=true;continue;}
            if(flag=="--dfx-st") {terrestrial=true;continue;}
            if(++i==argc) throw std::invalid_argument("missing argument");
            string v=argv[i];
            if(flag=="--port") port=number(v,65535);
            else if(flag=="--stations") stations=v;
            else if(flag=="--dwell-ms") dwell=number(v,10000,300);
            else if(flag=="--mock" || flag=="--hardware") {
                if(!worker.empty()) throw std::invalid_argument("choose one worker");
                hardware=flag=="--hardware";
                worker=v;
                if(hardware) python="/usr/local/share/pynq-venv/bin/python3";
            } else throw std::invalid_argument("unknown option "+flag);
        }
        if(worker.empty() || worker.front()!='/')
            throw std::invalid_argument("use --mock /absolute/mock_worker.py or --hardware /absolute/worker.py");
    }
};

struct Child {
    int cmd=-1, input=-1;
    pid_t pid=-1;
    explicit Child(const Options& opt) {
        int to[2],from[2];
        check(pipe2(to,O_CLOEXEC),"pipe");check(pipe2(from,O_CLOEXEC),"pipe");
        pid=check(fork(),"fork");
        if(!pid) {
            if(dup2(to[0],0)<0 || dup2(from[1],1)<0) _exit(126);
            execl(opt.python.c_str(),opt.python.c_str(),"-I","-B",opt.worker.c_str(),
                  opt.hardware?"--hardware":nullptr,opt.symbols?"--symbols":nullptr,(char*)nullptr);
            _exit(127);
        }
        close(to[0]); close(from[1]); cmd=to[1]; input=from[0];
    }
    void send_cmd(const string& s) {
        if(write(cmd,s.data(),s.size())!=ssize_t(s.size()))
            throw std::runtime_error("worker control pipe closed");
    }
    ~Child() {
        // EOF requests a safe stop. Drain the worker while it releases DMA;
        // a wedged DMA owner is not a process that may be killed on timeout.
        close(cmd);
        char buf[65536];
        for(;;) {
            ssize_t n=read(input,buf,sizeof(buf));
            if(!n || (n<0 && errno!=EINTR)) break;
        }
        close(input);
        while(waitpid(pid,nullptr,0)<0 && errno==EINTR) {}
    }
};

struct Client {
    string in,out;
    size_t pos=0, header_left=0;
    bool binary=false,retired=false;
    size_t queued() const { return out.size()-pos; }
    void append(std::string_view data) {
        if(pos && (pos==out.size() || pos>65536)) {out.erase(0,pos);pos=0;}
        out.append(data);
    }
};
string error(const string& text) {return "{\"ok\":false,\"error\":"+quote(text)+"}";}
const string ok="{\"ok\":true}";
constexpr size_t backlog=4*1024*1024;
enum Phase {Idle, Starting, Discover, Playing, Stopping};
const char *phases[]={"idle","starting","acquiring","playing","stopping"};

// Times are offsets on the daemon's monotonic clock. They say nothing
// about Windows presentation or A/V decode. Keep the last attempt on STOP.
struct SwitchTrace {
    u64 begin=0, ack=0, locked=0, packet=0, pat=0, ready=0, sent=0, skipped=0;
    unsigned old_ts=0, epoch=0;
    bool requested=false, hot=false;
    string json(unsigned target) const {
        auto elapsed=[&](u64 t){return t ? to_string(t-begin) : "null";};
        string path=hot ? (old_ts==target ? "sid" : "tsid") :
                    requested && ack ? "reacquire" : "tune";
        return "{\"path\":"+quote(path)+",\"worker_ack_ms\":"+elapsed(ack)+
               ",\"lock_observed_ms\":"+elapsed(locked)+",\"first_ts_ms\":"+elapsed(packet)+
               ",\"pat_ms\":"+elapsed(pat)+",\"pmt_ready_ms\":"+elapsed(ready)+
               ",\"first_send_ms\":"+elapsed(sent)+",\"old_prefix_packets\":"+to_string(skipped)+"}";
    }
};

struct Receiver {
    const Options opt;
    Stations stations;
    int listener,owner=-1,sink=-1;
    std::map<int,Client> clients;
    Child child;
    Phase phase=Idle;
    bool scanning=false,started=false,seen_lock=false,terrestrial=false,terrestrial_active=false;
    string wire,early,closing,reason,channels,attempts,catalog;
    bool drained=false, tuning=false, publishing=false;
    u64 seq_skip=0,seq_dup=0;
    u32 last_seq=0;
    bool has_seq=false;
    std::vector<u64> plan;
    size_t index=0;
    unsigned sid=0,tsid=0;
    u32 session=0;
    SwitchTrace sw;
    u64 actual=0,deadline=0,last_packet=0,queued_peak=0;
    u64 bytes_out=0,slow=0;
    u64 bytes_total=0, slow_total=0, drained_records=0;
    u64 discarded_stop=0, discarded_peer=0, discarded_slow=0, expired_preroll=0;
    TransportCounts previous;
    Bank bank;
    Symbols symbols;
    std::map<unsigned,Mux> mux;
    Network net;
    std::map<std::pair<u64,int>,int> known;

    explicit Receiver(const Options& o):opt(o),stations(o.stations),
        listener(check(socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC,0),"socket")),child(opt) {
        sockaddr_in addr{};addr.sin_family=AF_INET;addr.sin_port=htons(opt.port);
        addr.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
        int yes=1;
        check(setsockopt(listener,SOL_SOCKET,SO_REUSEADDR,&yes,sizeof(yes)),"reuse");
        check(bind(listener,(sockaddr*)&addr,sizeof(addr)),"loopback bind");
        check(listen(listener,16),"listen");
        socklen_t n=sizeof(addr);
        check(getsockname(listener,(sockaddr*)&addr,&n),"getsockname");
        std::cout<<"READY "<<ntohs(addr.sin_port)<<std::endl;
    }
    ~Receiver() {for(auto& c:clients) close(c.first); close(listener);}
    u64 hz() const {return plan.empty()?0:plan[index];}
    bool subscribed() const {return phase==Playing && sink>=0;}
    void reply(int fd,const string &line) {
        if(fd<0) return;
        auto &c=clients.at(fd);
        if(c.queued()>262144) {c.retired=true;return;}
        c.append(line);c.append("\n");
    }
    void retire_stream(bool overflow=false) {
        if(sink>=0) {
            Client& stream=clients.at(sink);
            (overflow ? discarded_slow : discarded_stop)+=stream.queued()-stream.header_left;
            stream.retired=true;
            shutdown(sink,SHUT_RDWR);
            sink=-1;
        }
        early.clear();
    }
    void finish(const string& response) {
        retire_stream();
        if(phase==Stopping) return;
        phase=Stopping;
        closing=response; deadline=ms()+30000;
        child.send_cmd("STOP\n");
    }
    void idle(const string &result) {
        if(publishing && !channels.empty()) catalog=channels;
        publishing=false;
        if(!result.empty()) reply(owner,result);
        owner=-1; phase=Idle; started=false; scanning=false;
        closing.clear();
    }
    void fail(const string& msg) {
        reason=msg;
        // A successful TUNE has already received its one reply. Do not send
        // unsolicited JSON on that connection after a runtime loss of lock.
        finish(phase==Playing ? "" : error(msg));
    }
    void disconnect(int fd) {
        if(fd==sink) {
            auto& stream=clients.at(fd);
            discarded_peer+=stream.queued()-stream.header_left;
            sink=-1;
        }
        if(fd==owner) {
            owner=-1;
            if(phase!=Idle && phase!=Stopping) finish("");
        }
        close(fd); clients.erase(fd);
    }
    void start(bool reuse=false, unsigned old_ts=0) {
        retire_stream(); phase=Starting; tuning=true; deadline=ms()+20000;
        sw={}; sw.begin=ms(); sw.old_ts=old_ts; sw.epoch=bank.raw[Epoch]; sw.requested=reuse;
        string args=to_string(hz())+" "+to_string(tsid);
        child.send_cmd(reuse ? "SWITCH "+args+" "+to_string(sw.epoch)+"\n" :
                       terrestrial ? "TUNET "+args+"\n" : "TUNE "+args+"\n");
    }
    int onid(unsigned id) const {
        auto a=net.onids.find(id);
        if(a!=net.onids.end()) return a->second;
        // A fresh scan must not bless a reassigned channel with a previous ONID.
        if(scanning) return 0;
        auto b=known.find({hz(),id});
        return b==known.end()?0:b->second;
    }
    bool allowed(unsigned id,unsigned svc) const {
        return opt.nhk || !(id==16625 && svc>=101 && svc<=103);
    }
    string station(unsigned id,unsigned svc) const {
        int on=onid(id);
        return "\"if_hz\":"+to_string(hz())+",\"tsid\":"+to_string(id)+
              ",\"sid\":"+to_string(svc)+",\"onid\":"+(on?to_string(on):"null")+
              ",\"name\":"+quote(stations.lookup(on,id,svc));
    }
    void end_carrier() {
        size_t found=0;
        TransportCounts totals;
        for(const auto &entry:mux) totals.add(entry.second);
        string other,events;
        bool capped=false;
        bool lock=seen_lock && bank.locked();
        if(lock) for(auto &[id,m]:mux) {
            if(m.mismatched) continue;
            auto it=net.onids.find(id);
            if(it!=net.onids.end()) known[{hz(),id}]=it->second;
            for(auto &[svc,info]:m.services) {
                if(!allowed(id,svc)) continue;
                string row="{"+station(id,svc)+",\"pmt_pid\":"+to_string(m.pat.at(svc));
                if(info.video.empty() && info.audio.empty()) {
                    if(!other.empty()) other+=',';
                    other+=row+",\"kind\":"+quote(info.data?"data":"other")+"}";
                    continue;
                }
                if(!channels.empty()) channels+=',';
                channels+=row+"}";
                ++found;
                for(int slot=0;slot<2;++slot) {
                    const Section* chosen=nullptr;
                    for(auto &[source,stream]:mux) {
                        if(stream.mismatched) continue;
                        auto hit=stream.pf.find({onid(id),id,svc,slot});
                        if(hit==stream.pf.end()) continue;
                        chosen=&hit->second;
                        if(source==id) break;
                    }
                    if(!chosen) continue;
                    if(events.size()+chosen->size()*2+3>131072) {capped=true;continue;}
                    if(!events.empty()) events+=',';
                    events+='"';
                    const char hex[]="0123456789abcdef";
                    for(auto b:*chosen) {events+=hex[b>>4];events+=hex[b&15];}
                    events+='"';
                }
            }
        }
        if(!attempts.empty()) attempts+=',';
        attempts+="{\"if_hz\":"+to_string(hz())+",\"locked\":"+(lock?"true":"false")+
                  ",\"services\":"+to_string(found)+",\"actual_if_hz\":"+to_string(actual)+
                  ",\"read_packets\":"+to_string(totals.packets)+",\"rs_bad\":"+to_string(totals.rs_bad)+
                  ",\"other_services\":["+other+"],\"eit_pf\":["+events+"],\"eit_capped\":"+
                  (capped?"true":"false")+"}";
        if(index+1<plan.size()) {++index;start();}
        else {
            publishing=true;
            finish("{\"ok\":true,\"channels\":["+channels+"],\"attempts\":["+attempts+"]}");
        }
    }
    string status(bool observe=false) const {
        bool active=phase==Discover || phase==Playing;
        auto all=previous;
        for(const auto& entry:mux) all.add(entry.second);
        std::ostringstream out;
        out<<"{";
        if(opt.terrestrial)
            out<<"\"standards\":[\"ISDB-S\",\"ISDB-T\"],\"t_transport\":\"TS188\",";
        if(terrestrial && phase!=Idle)
            out<<"\"standard\":\"ISDB-T\",\"requested_rf_hz\":"<<hz()<<',';
        if(observe) {
            auto now=ms();
            bool fresh=phase==Playing && bank.locked() && now-bank.last_ms<500 &&
                       now-last_packet<500 && symbols.at && now-symbols.at<500 && symbols.epoch==bank.raw[Epoch];
            out<<"\"symbols\":"<<(fresh?symbols.json:"null")<<",\"symbol_age_ms\":"
               <<(fresh?to_string(now-symbols.at):"null")<<",";
        }
        out<<"\"ok\":true,\"version\":1,\"project\":\"LibreYuriTuner\",\"daemon\":\"yuritunerd\",\"backend\":\""<<(opt.hardware?"b2":"mock")
           <<"\",\"state\":\""<<phases[phase]<<"\",\"reason\":"<<quote(reason)
           <<",\"session\":"<<(phase==Playing?session:0)<<",\"scanning\":"<<(scanning?"true":"false")
           <<",\"switch\":"<<(sw.begin && !scanning && tsid ? sw.json(tsid) : "null")
           <<",\"requested_if_hz\":"<<hz()<<",\"actual_if_hz\":"<<(active?to_string(actual):"null")
           <<",\"tsid\":"<<tsid<<",\"sid\":"<<sid<<",\"locked\":"<<(active&&bank.locked()?"true":"false")
           <<",\"signal_kind\":\"iio_rssi_db\",\"signal_db\":"<<(active?bank.rssi:"null")
           <<",\"rf\":{\"rssi_db\":"<<(active?bank.rssi:"null")
           <<",\"gain_db\":"<<(active?bank.gain:"null")
           <<",\"mer_db\":null,\"cn_db\":null,\"ber\":null,\"cfo_hz\":null}"
           <<",\"fpga\":"<<bank.json(ms())<<",\"transport\":"
           <<(phase!=Starting && mux.count(tsid)?mux.at(tsid).json(sid):"null")
           <<",\"transport_total\":{";
        all.write(out);
        out<<",\"drained_without_parse\":"<<drained_records<<"}"
           <<",\"drained\":"<<(drained?"true":"false")
           <<",\"source_seq_skips\":"<<seq_skip<<",\"source_seq_duplicates\":"<<seq_dup
           <<",\"stream\":{\"connected\":"<<(subscribed()?"true":"false")
           <<",\"payload_bytes_sent\":"<<bytes_out<<",\"slow_disconnects\":"<<slow
           <<",\"queue_high_bytes\":"<<queued_peak<<"}"
           <<",\"stream_total\":{\"payload_bytes_sent\":"<<bytes_total
           <<",\"slow_disconnects\":"<<slow_total<<",\"stop_cleared_bytes\":"<<discarded_stop
           <<",\"peer_cleared_bytes\":"<<discarded_peer<<",\"slow_cleared_bytes\":"<<discarded_slow
           <<",\"preroll_expired_bytes\":"<<expired_preroll<<"}}";
        return out.str();
    }
    void command(int fd,const string& line) {
        auto w=fields(line);
        if(w.empty()) return reply(fd,error("invalid_command"));
        if(w[0]=="STATUS" && w.size()==1) return reply(fd,status());
        if(w[0]=="OBSERVE" && w.size()==1) return reply(fd,status(true));
        if(w[0]=="LIST" && w.size()==1)
            return reply(fd,"{\"ok\":true,\"channels\":["+catalog+"]}");
        if(w[0]=="SOFT") return reply(fd,error("unsupported_transport"));
        if(w[0]=="STREAM" && w.size()==2) {
            if(phase!=Playing || fd==owner || sink>=0 || number(w[1],UINT32_MAX,1)!=session)
                return reply(fd,error("invalid_stream"));
            Client &c=clients.at(fd);
            if(c.queued() || !c.in.empty()) return reply(fd,error("new_socket_required"));
            sink=fd; c.binary=true;
            reply(fd,ok); c.header_left=ok.size()+1; c.append(early); early.clear(); return;
        }
        if((owner>=0 && owner!=fd) || phase==Stopping) return reply(fd,error("busy"));
        if(w[0]=="STOP" && w.size()==1) {
            if(phase==Idle) return reply(fd,ok);
            if(phase!=Playing) reply(fd,error("cancelled"));
            return finish(ok);
        }
        if(phase!=Idle && phase!=Playing) return reply(fd,error("busy"));
        std::vector<u64> next;
        unsigned tid=0,svc=0;
        bool target_t=false;
        if(w[0]=="TUNE" && w.size()==4) {
            next.push_back(number(w[1],6000000000ULL,70000000));
            tid=number(w[2],65535,1);svc=number(w[3],65535,1);
            if(!allowed(tid,svc)) return reply(fd,error("opt_in_required"));
        } else if(w[0]=="TUNE" && (w.size()==5 || w.size()==6) && w[1]=="T") {
            if(!opt.terrestrial) return reply(fd,error("unsupported_standard"));
            if(w.size()!=6 || w[5]!="TS188")
                return reply(fd,error("unsupported_transport"));
            next.push_back(number(w[2],6000000000ULL,70000000));
            tid=number(w[3],65535,1);svc=number(w[4],65535,1);
            target_t=true;
        } else if(w[0]=="SCAN" && w.size()>1 && w.size()<=65) {
            for(size_t i=1;i<w.size();++i) {
                auto f=number(w[i],6000000000ULL,70000000);
                if(std::find(next.begin(),next.end(),f)==next.end()) next.push_back(f);
            }
        } else return reply(fd,error("invalid_command"));
        // The worker rechecks the actual RF path, lock, filter and DMA ownership.
        const bool reuse=!terrestrial && !target_t && opt.fast && phase==Playing && owner==fd && tid && tsid &&
            next.front()==hz() && bank.locked() && ms()-bank.last_ms<500 && ms()-last_packet<500;
        const unsigned old_ts=tsid;
        owner=fd; plan=std::move(next);index=0; scanning=!tid;
        terrestrial=target_t;
        tsid=tid;sid=svc; channels.clear(); attempts.clear();reason.clear();
        start(reuse,old_ts);
    }

    void write_ts(std::string_view bytes) {
        if(sink>=0) {
            auto& c=clients.at(sink);
            if(c.queued()+bytes.size()>backlog) {
                ++slow; ++slow_total; discarded_slow+=bytes.size();
                retire_stream(true);
                if(terrestrial_active) return fail("isdbt_slow_reader");
                reason="slow_reader"; return;
            }
            c.append(bytes);
            queued_peak=std::max<u64>(queued_peak,c.queued());
        } else if(!early.empty() || phase==Discover || bytes_out==0) {
            if(early.size()+bytes.size()<=backlog) early.append(bytes);
            else {
                expired_preroll+=early.size()+bytes.size();
                early.clear();
                if(terrestrial_active) return fail("isdbt_preroll_overflow");
                reason="preroll_expired";
            }
        }
    }
    void data(const byte* b,size_t size) {
        if(!size || size%196) throw std::runtime_error("partial TSR2 batch");
        bool collecting=phase==Discover || phase==Playing;
        string payload;
        if(!scanning && collecting) payload.reserve(size/196*188);
        for(size_t pos=0;pos<size;pos+=196) {
            const byte* p=b+pos;
            u32 tag=le(p+188);
            unsigned id=tag&65535;
            if(!id || (tag>>23) || p[0]!=0x47) throw std::runtime_error("invalid TSR2");
            if(!collecting) {++drained_records; continue;} // old tail, never feed new PSI or CC
            if(tsid && id!=tsid) {
                if(sw.hot && !sw.packet && id==sw.old_ts) {
                    ++drained_records; ++sw.skipped; continue;
                }
                return fail("wrong_tsid");
            }
            u32 seq=le(p+192);
            if(has_seq) {
                if(last_seq==seq) ++seq_dup;
                else seq_skip+=u32(seq-last_seq-1);
            }
            has_seq=true;last_seq=seq;
            if(!mux.count(id) && mux.size()>=8) return fail("too_many_muxes");
            auto& m=mux.try_emplace(id,id).first->second;
            m.inspect_pf=scanning && plan.size()==1;
            m.packet(p,tag,net);
            if(!scanning) {
                if(m.mismatched) return fail("pat_tsid_mismatch");
                if(!sw.packet) sw.packet=ms();
                if(!sw.pat && !m.pat.empty()) sw.pat=ms();
                payload.append(reinterpret_cast<const char*>(p),188);
            }
        }
        if(collecting) last_packet=ms();
        if(!payload.empty()) write_ts(payload);
    }
    void frame(char kind,const byte* b,size_t n) {
        if(kind=='D') {
            if(terrestrial_active) throw std::runtime_error("TSR2 during ISDB-T");
            data(b,n); return;
        }
        if(kind=='T') {
            if(!terrestrial_active || !tsid || !n || n%188) throw std::runtime_error("invalid T payload");
            if(phase!=Discover && phase!=Playing) {drained_records+=n/188;return;}
            auto& m=mux.try_emplace(tsid,tsid).first->second;
            for(size_t off=0;off<n;off+=188) {
                if(b[off]!=0x47) return fail("invalid_t_sync");
                m.packet(b+off,tsid,net);
                if(m.mismatched) return fail("pat_tsid_mismatch");
            }
            last_packet=ms();
            if(!sw.packet) sw.packet=last_packet;
            if(!sw.pat && !m.pat.empty()) sw.pat=last_packet;
            write_ts(std::string_view(reinterpret_cast<const char*>(b),n));
            return;
        }
        if(kind=='Z') {
            if(!terrestrial_active || n!=0) throw std::runtime_error("invalid T error");
            if(phase!=Stopping) fail("isdbt_media_error");
            return;
        }
        if(kind=='Y') {
            if(opt.symbols && phase==Playing && bank.locked())
                symbols.ingest(b,n,ms(),bank.raw[Epoch]);
            return;
        }
        string body(reinterpret_cast<const char*>(b),n);
        if(kind=='S') {
            if(!started) return;
            if(bank.valid && bank.raw[Epoch]!=number(fields(body).at(0),UINT32_MAX)
                    && phase==Playing) {
                bank.update(body,ms());
                return fail("epoch_changed");
            }
            bank.update(body,ms());
            if(phase==Discover && sw.hot && (bank.raw[Epoch]!=sw.epoch || !bank.locked()))
                return fail("switch_lock_changed");
            if(phase==Discover && bank.locked()) {
                seen_lock=true;
                if(!sw.locked) sw.locked=ms();
            }
            if(phase==Playing && !bank.locked()) fail("lost_lock");
        } else if(kind=='F') {
            if(started) {bank.drained(body);drained=true;}
        } else if(kind=='E') {
            retire_stream(); reason="backend: "+body;
            publishing=false;
            if(tuning && phase==Stopping) {
                tuning=false;
                started=false;
                return; // STOP is still queued; its ACK closes this transaction.
            }
            tuning=false;
            idle(phase==Playing ? "" : error(reason));
        } else if((kind=='A' || kind=='H') && n) {
            tuning=false;
            if(phase!=Starting && phase!=Stopping) throw std::runtime_error("unexpected start ACK");
            sw.hot=kind=='H'; sw.ack=ms();
            if(sw.hot) {
                if(!sw.requested || !started || drained) throw std::runtime_error("unexpected hot ACK");
            } else {
                if(started && !drained) throw std::runtime_error("missing retune drain");
                bank.begin();
            }
            actual=number(body,6000000100ULL);
            terrestrial_active=terrestrial;
            started=true; seen_lock=false; drained=false;
            has_seq=false; seq_skip=seq_dup=0;
            for(const auto& entry:mux) previous.add(entry.second);
            mux.clear();net.onids.clear();bytes_out=0;queued_peak=0;slow=0;
            if(phase==Stopping) return; // cancelled while starting; still require final S/F
            if(actual>hz()+100 || hz()>actual+100) return fail("if_readback");
            phase=Discover; deadline=ms()+(scanning?opt.dwell:terrestrial?12000:3000);
        } else if(kind=='A' && phase==Stopping) {
            if(started && !drained) throw std::runtime_error("missing stop drain");
            idle(closing);
        } else throw std::runtime_error("unexpected worker response");
    }
    void read_worker() {
        char buf[65536];
        ssize_t n=read(child.input,buf,sizeof(buf));
        if(n<0 && errno==EINTR) return;
        if(n<=0) throw std::runtime_error("worker stopped");
        wire.append(buf,n);
        size_t pos=0;
        while(wire.size()-pos>=5) {
            const auto* h=reinterpret_cast<const byte*>(wire.data()+pos);
            size_t len=le(h+1);
            if(len>2048*196) throw std::runtime_error("oversize worker frame");
            if(wire.size()-pos<5+len) break;
            frame(h[0],h+5,len);
            pos+=5+len;
        }
        wire.erase(0,pos);
    }
    void tick() {
        auto now=ms();
        if(phase==Starting && now>=deadline) fail("tune_timeout");
        else if(phase==Discover) {
            if(!scanning && seen_lock && bank.locked() && now-bank.last_ms<2000 &&
                    mux.count(tsid) && mux.at(tsid).services.count(sid)) {
                phase=Playing;
                symbols.reset();
                sw.ready=now;
                if(++session==0) ++session;
                reply(owner,"{\"ok\":true,\"session\":"+to_string(session)+","+
                      (terrestrial?"\"standard\":\"ISDB-T\",\"transport\":\"TS188\",\"rf_hz\":"+to_string(hz())+",":"")+
                      station(tsid,sid)+"}");
            } else if(now>=deadline) {
                if(scanning) end_carrier();
                else fail(bank.locked()?"service_not_found":"no_lock");
            }
        } else if(phase==Playing) {
            if(now-last_packet>1600) fail("no_data");
            else if(now-bank.last_ms>2000) fail("telemetry_stale");
        } else if(phase==Stopping && now>=deadline && owner>=0) {
            // Continue draining while the driver retains a busy DMA target.
            reply(owner,error("waiting_for_hardware_release")); owner=-1;
        }
    }
    void client_io(int fd, short events) {
        Client& c=clients.at(fd);
        if(c.retired || events&(POLLHUP|POLLERR|POLLNVAL)) return disconnect(fd);
        if(events&POLLIN) {
            char buf[2048];
            ssize_t n=recv(fd,buf,sizeof(buf),0);
            if(n<0 && (errno==EINTR || errno==EAGAIN)) return;
            if(n<=0 || c.binary) return disconnect(fd);
            c.in.append(buf,n);
            if(c.in.size()>4096) return disconnect(fd);
            size_t eol;
            while(!c.retired && (eol=c.in.find('\n'))!=string::npos) {
                string line=c.in.substr(0,eol);c.in.erase(0,eol+1);
                try {command(fd,line);}
                catch(const std::invalid_argument& ex) {reply(fd,error(ex.what()));}
            }
        }
        if((events&POLLOUT) && c.queued()) {
            ssize_t n=send(fd,c.out.data()+c.pos,c.queued(),MSG_NOSIGNAL);
            if(n<0 && (errno==EAGAIN || errno==EINTR)) return;
            if(n<=0) return disconnect(fd);
            if(c.binary) {
                size_t skip=std::min<size_t>(c.header_left,n);
                if(!sw.sent && size_t(n)>skip) sw.sent=ms();
                c.header_left-=skip;
                bytes_out+=size_t(n)-skip;
                bytes_total+=size_t(n)-skip;
            }
            c.pos+=n;
        }
    }
    void run() {
        while(!quit) {
            std::vector<pollfd> fds{{listener,POLLIN,0},{child.input,POLLIN,0}};
            for(auto &[fd,c]:clients)
                fds.push_back({fd,short(POLLIN|(c.queued()?POLLOUT:0)),0});
            int r=poll(fds.data(),fds.size(),50);
            if(r<0 && errno==EINTR) continue;
            check(r,"poll");
            if(fds[1].revents) read_worker();
            for(size_t i=2;i<fds.size();++i) client_io(fds[i].fd,fds[i].revents);
            if(fds[0].revents&POLLIN) {
                int fd=accept4(listener,nullptr,nullptr,SOCK_CLOEXEC|SOCK_NONBLOCK);
                if(fd>=0) {
                    if(clients.size()<16) clients.try_emplace(fd);
                    else close(fd);
                }
            }
            tick();
        }
    }
};
} // namespace

int main(int argc,char** argv) {
    if(argc==2 && string(argv[1])=="--version") {
        std::cout<<"LibreYuriTuner Receiver Service (yuritunerd) / API v1\n";
        return 0;
    }
    signal(SIGPIPE,SIG_IGN);
    signal(SIGTERM,interrupted);signal(SIGINT,interrupted);
    try {
        Receiver daemon{Options(argc,argv)};
        daemon.run();
        return 0;
    } catch(const std::exception& e) {
        std::cerr<< "yuritunerd: "<<e.what()<<'\n';
        return 1;
    }
}
