#pragma once
#include <array>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace yuri {
using u64 = uint64_t;
using u32 = uint32_t;
using std::string;
using std::to_string;

inline string quote(std::string_view value) {
    string out = "\"";
    for (unsigned char c : value) {
        if (c == '\\' || c == '"') out += '\\';
        out += c < 32 ? ' ' : char(c);
    }
    return out + '"';
}
inline u64 number(std::string_view s, u64 max, u64 min = 0) {
    u64 v{};
    auto r = std::from_chars(s.data(), s.data()+s.size(), v);
    if (r.ec != std::errc{} || r.ptr != s.data()+s.size() || v < min || v > max)
        throw std::invalid_argument("bad_number");
    return v;
}
inline std::vector<string> fields(const string& line) {
    std::istringstream input(line);
    std::vector<string> out;
    string x;
    while (input >> x) out.emplace_back(x);
    return out;
}

enum Field { Epoch, Flags, Adc, SyncLoss, Tmcc, Bad, Packets, Head, Tail,
             Drops, Malformed, Peak, Level, Accepted, Filtered, TsDrops,
             TsErrors, Overruns, Restarts, Cycles, FieldCount };
// Wire order is frozen as DEBUG_FIELDS in first-picture/ps/isdb_dma.py.
inline constexpr const char* keys[FieldCount] = {
    "epoch","flags","adc_losses","sync_losses","tmcc_errors","rs_bad","packets",
    "head","tail","fifo_drops","malformed","fifo_peak","fifo_level","accepted",
    "filtered","ts_drops","ts_errors","rx_overruns","adc_restarts","cycles"
};
inline bool gauge(int i) { return i==Epoch || i==Flags || i==Peak || i==Level; }
using Sample = std::array<u32,FieldCount>;
using Counts = std::array<u64,FieldCount>;

struct Bank {
    Sample raw{};
    Counts run{}, total{};
    u64 last_ms=0, wraps=0, stale_gaps=0, changes=0;
    bool valid=false;
    string rssi="null", gain="null";

    // Worker acknowledges a new run only after idle/clear/start. FIFO/DMA
    // counters reset on clear, not on the RX core's independent epoch change.
    void begin() {
        run={}; raw={}; valid=false;
        rssi=gain="null";
    }
    bool locked() const { return valid && (raw[Flags] & 3)==3; }
    void push(const Sample &s, u64 now) {
        bool epoch=valid && raw[Epoch]!=s[Epoch];
        if (epoch) ++changes;
        // Never guess how many 80 MHz wraps occurred over an unobserved gap.
        if (valid && now-last_ms>=53687) ++stale_gaps;
        for (int i=0;i<FieldCount;i++) {
            if (gauge(i)) continue;
            bool ring=i>=Head && i<=Filtered;
            bool reset=!valid || (epoch && !ring);
            u32 d=reset ? s[i] : u32(s[i]-raw[i]);
            if (!reset && i==Cycles && s[i]<raw[i]) ++wraps;
            run[i]+=d;
            total[i]+=d;
        }
        raw=s; last_ms=now; valid=true;
    }
    static string level(const string& x) {
        if (x=="nan") return "null";
        size_t end=0;
        double v=std::stod(x,&end);
        if (end!=x.size() || !std::isfinite(v)) throw std::invalid_argument("bad_level");
        return to_string(v);
    }
    void update(const string& body, u64 now) {
        auto f=fields(body);
        if(f.size()!=FieldCount+2) throw std::invalid_argument("bad_snapshot");
        Sample sample{};
        for(int i=0;i<FieldCount;i++) sample[i]=number(f[i],UINT32_MAX);
        rssi=level(f[FieldCount]); gain=level(f[FieldCount+1]);
        push(sample,now);
    }
    void drained(const string& body) {
        auto f=fields(body);
        if(f.size()!=8 || !valid) throw std::invalid_argument("bad_drain");
        for(int i=Head;i<=Filtered;i++) {
            u32 v=number(f[i-Head],UINT32_MAX);
            if(!gauge(i)) {
                u32 delta=v-raw[i];
                run[i]+=delta; total[i]+=delta;
            }
            raw[i]=v;
        }
        if(raw[Head]!=raw[Tail] || raw[Head]!=raw[Accepted] || raw[Level])
            throw std::runtime_error("unconfirmed drain");
    }
    static string counters(const Counts& c) {
        std::ostringstream out;
        out<<"{\"d\":"<<c[Drops]+c[TsDrops]<<",\"e\":"<<c[TsErrors]+c[Malformed];
        for(int i=0;i<FieldCount;i++)
            if(!gauge(i)) out<<",\""<<keys[i]<<"\":"<<c[i];
        out<<"}";
        return out.str();
    }
    string json(u64 now) const {
        std::ostringstream out;
        out<<"{\"valid\":"<<(valid?"true":"false")<<",\"age_ms\":"<<(valid?to_string(now-last_ms):"null")
           <<",\"epoch\":"<<raw[Epoch]<<",\"flags\":"<<raw[Flags]<<",\"fifo_level\":"<<raw[Level]
           <<",\"fifo_peak\":"<<raw[Peak]<<",\"ddr_occupancy\":"<<u32(raw[Head]-raw[Tail])
           <<",\"cycle_wraps\":"<<wraps<<",\"ambiguous_gaps\":"<<stale_gaps
           <<",\"unexpected_epochs\":"<<changes<<",\"run\":"<<counters(run)
           <<",\"total\":"<<counters(total)<<"}";
        return out.str();
    }
};
} // namespace yuri
