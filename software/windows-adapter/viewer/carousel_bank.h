#pragma once
#include <windows.h>
#include <cstring>
#include <cstddef>

// Shared with YuriMonitor.cs. Nonblocking single-writer, finite window.
// 0=idle, 1=armed, 2=copying, 3=full. Controller disarms only between packets.
struct CarouselBank {
    volatile LONG state;
    LONG count;
    BYTE permitted[8192];
    BYTE packets[65536][188];

    void accept(const BYTE *p) {
        if(p[0]!=0x47 || (p[1]&128) || (p[3]&192))return;
        unsigned pid=((p[1]&31)<<8)|p[2];
        if(pid==1 || pid==8191 || InterlockedCompareExchange(&state,2,1)!=1)return;
        if(count>=0 && count<65536 && permitted[pid])
            std::memcpy(packets[count++],p,188);
        InterlockedExchange(&state,count>=65536?3:1);
    }
};
static_assert(offsetof(CarouselBank,packets)==8200);
