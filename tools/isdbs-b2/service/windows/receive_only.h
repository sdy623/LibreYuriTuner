#pragma once
#include <cstring>
// Drop the entire CAT at the Windows player boundary, not just section starts.
// Preserve 188-byte alignment and PCR pacing; no field of an untrusted CAT
// selects a PID, card command, file name or decoder setting here.
inline void receive_only(unsigned char *packet) {
    if(((packet[1]&31)<<8 | packet[2])==1) {
        packet[1]=0x1f; packet[2]=0xff; packet[3]=0x10;
        std::memset(packet+4,0xff,184);
    }
}
