#pragma once
#include "mux.hpp"

namespace yuri {
// Atomic snapshot, packed little-endian signed Q1.10 at the output of Air.
struct Symbols {
    u64 at=0;
    u32 epoch=0;
    string json;
    void reset() { at=0; json.clear(); }
    void ingest(const byte* data, size_t n, u64 now, u32 active) {
        reset();
        if(n!=1027*4 || le(data)!=active) return;
        epoch=active;
        const auto first=le(data+4),last=le(data+8);
        if(first>=524288 || last>=524288) return;
        std::ostringstream points;
        double sum=0;
        for(unsigned k=0;k<1024;k++) {
            const auto word=le(data+12+4*k);
            if(word>>24) return;
            auto unit=[](u32 v){return (int((v&4095)^2048)-2048)/1024.0;};
            double i=unit(word), q=unit(word>>12);
            // Dot product with the closest of the eight unit vectors.
            double peak=std::max(std::max(std::abs(i),std::abs(q)),
                                 (std::abs(i)+std::abs(q))*std::sqrt(.5));
            sum+=std::max(0.0,i*i+q*q+1-2*peak);
            if(k) points<<',';
            points<<'['<<i<<','<<q<<']';
        }
        const double mse=sum/1024;
        std::ostringstream out;
        out<<"{\"source\":\"SYM1\",\"epoch\":"<<epoch<<",\"first\":"<<first
           <<",\"last\":"<<last<<",\"mer_db\":"<<(mse?to_string(-10*std::log10(mse)):"null")
           <<",\"evm_percent\":"<<100*std::sqrt(mse)<<",\"points\":["<<points.str()<<"]}";
        json=out.str(); at=now;
    }
};
}
