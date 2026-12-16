// Native x64 ABI integration driver. No GUI or RF device needed.
#include "IBonDriver2.h"
#include "b2_stats.h"
#include <array>
#include <bit>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace {
void check(bool condition, const char *what) {
    if (!condition) throw std::runtime_error(what);
}

using Driver = std::unique_ptr<IBonDriver, void(*)(IBonDriver*)>;

DWORD patTsid(const BYTE *p) {
    // TEI must be clear, PUSI set, PID 0. Priority is independent of PID;
    // PATs in the 1049.480 MHz capture start with 47 60 00, not 47 40 00.
    if ((p[1] & 0xdf) != 0x40 || p[2] || !(p[3] & 0x10)) return 0;
    size_t off = 4;
    if (p[3] & 0x20) off += 1 + p[4];
    if (off >= 188) return 0;
    off += 1 + p[off];
    return off + 5 <= 188 && p[off] == 0 ? (p[off+3] << 8) | p[off+4] : 0;
}

void verify(IBonDriver2 *tuner, DWORD index, DWORD tsid, DWORD minPackets, bool mock) {
    check(tuner->SetChannel(0,index) == TRUE, "SetChannel failed");
#ifdef VIEWER_ABI_TEST
    if (tuner->GetCurSpace() != 0) check(tuner->WaitTsStream(8000)==WAIT_OBJECT_0,"S restore failed");
#endif
    check(tuner->GetCurSpace() == 0 && tuner->GetCurChannel() == index, "wrong channel index");
    float signal = tuner->GetSignalLevel();
    std::printf("channel=%lu signal_db_or_zero=%g\n", index, signal);
    if (mock) check(signal == (index == 0 ? 0.0f : 12.25f), "signal mismatch");

    DWORD got = 0, pid0 = 0, timeouts = 0;
    bool pat = false;
    auto stop = GetTickCount64() + 6000;
    for (int i = 0; GetTickCount64() < stop && (!pat || got < minPackets); ++i) {
        auto wait = tuner->WaitTsStream(300);
        if (wait == WAIT_TIMEOUT) { ++timeouts; continue; }
        check(wait == WAIT_OBJECT_0, "stream ended too early");
        std::array<BYTE, 7*188> copy{};
        BYTE *packet = copy.data();
        DWORD bytes = 0, more = 0;
        const auto result = (i % 2) ? tuner->GetTsStream(packet, &bytes, &more) :
                                      tuner->GetTsStream(&packet, &bytes, &more);
        check(result && bytes && bytes <= copy.size() && packet && !(bytes % 188), "invalid stream read");
        for (DWORD pos = 0; pos < bytes; pos += 188) {
            auto p = packet + pos;
            check(p[0] == 0x47, "lost sync");
            if (!(p[1] & 31) && !p[2]) ++pid0;
            auto id = patTsid(p);
            if (id) {
                check(id == tsid, "unexpected mux after tune");
                pat = true;
            }
#ifdef VIEWER_ABI_TEST
            if (mock && got % 3 == 1) {
                check(p[1]==0x1f && p[2]==0xff && p[3]==0x10, "CAT header reached S player");
                for(int j=4;j<188;++j) check(p[j]==255,"CAT payload reached S player");
            } else
#endif
            if (mock) check(p[187] == BYTE(tsid), "stale data after tune");
            ++got;
        }
    }
    if (got < minPackets || !pat) {
        std::fprintf(stderr, "channel=%lu expected_TSID=%lu got=%lu min=%lu pid0=%lu "
                     "pat=%d timeouts=%lu ready=%lu\n", index, tsid, got, minPackets,
                     pid0, int(pat), timeouts, tuner->GetReadyCount());
        throw std::runtime_error("missing PAT or insufficient packets");
    }
    std::printf("channel=%lu PAT=%lu TS_packets=%lu\n",index,tsid,got);
}

void showCounts(IBonDriver2 *tuner, ReadYuriTunerStatsV1 read, bool closed, bool mock) {
    YuriTunerStatsV1 s{};
    check(!read(tuner,&s,sizeof(s)-1), "invalid stats version accepted");
    check(read(tuner,&s,sizeof(s)), "stats unavailable");
    const auto removed = s.cleared_on_tune+s.cleared_on_purge+s.cleared_on_close+s.cleared_on_fault;
    check(s.accepted_packets == s.delivered_packets+s.queued_packets+removed, "queue accounting error");
    check(s.socket_bytes >= 188*s.accepted_packets && s.peak_packets >= s.queued_packets,
          "invalid socket counters");
    check(!closed || !s.queued_packets, "close left unread TS");
    if (mock) check(s.tunes == 4 && s.cleared_on_tune && s.peak_packets && !s.stream_errors,
                    "missing switch or transport stats");
    std::printf("%s: tunes=%llu TCP_bytes=%llu accepted=%llu delivered=%llu queued=%llu "
                "peak=%llu cleared_tune=%llu purge=%llu close=%llu fault=%llu stream_errors=%llu\n",
                closed ? "closed" : "active",s.tunes,s.socket_bytes,s.accepted_packets,s.delivered_packets,
                s.queued_packets,s.peak_packets,s.cleared_on_tune,s.cleared_on_purge,s.cleared_on_close,
                s.cleared_on_fault,s.stream_errors);
}

void run(IBonDriver2 *tuner, ReadYuriTunerStatsV1 read, int argc, wchar_t **argv) {
    check(tuner->OpenTuner() && tuner->IsTunerOpening(), "open failed");
    const std::wstring mode=argv[2];
    if (mode==L"st" || mode==L"st-real" || mode==L"t" || mode==L"t-refuse") {
        check(tuner->EnumTuningSpace(0) && tuner->EnumTuningSpace(1) && !tuner->EnumTuningSpace(2),
              "expected exactly S and T spaces");
        check(std::wstring(tuner->EnumTuningSpace(1))==L"LibreYuriTuner ISDB-T" &&
              tuner->EnumChannelName(1,0) && tuner->EnumChannelName(1,1) &&
              !tuner->EnumChannelName(1,2),"invalid terrestrial channel layout");
        if (mode==L"t-refuse") {
            check(!tuner->SetChannel(1,0),"unsupported T unexpectedly tuned");
            check(tuner->GetCurChannel()==MAXDWORD && tuner->GetCurSpace()==MAXDWORD &&
                  !tuner->GetReadyCount() && tuner->WaitTsStream(50)==WAIT_ABANDONED,
                  "failed T leaked stream");
        } else {
            check(argc==4,"expected output TS path");
            if (mode==L"st" || mode==L"st-real") verify(tuner,0,16400,mode==L"st"?16:128,mode==L"st");
            for(DWORD index=0;index<2;index++) {
                check(tuner->SetChannel(1,index),"failed terrestrial TS188 tune");
#ifdef VIEWER_ABI_TEST
                check(tuner->WaitTsStream(35000)==WAIT_OBJECT_0, "T async not ready");
#endif
                check(tuner->GetCurSpace()==1 && tuner->GetCurChannel()==index,"not the terrestrial channel");
                auto path=std::filesystem::path(argv[3]);
                if(index) path.replace_filename("received-alternate.ts");
                std::ofstream file(path,std::ios::binary|std::ios::out);
                check(bool(file),"could not open TS output");
                unsigned got=0;
                const auto end=GetTickCount64()+15000;
                for (unsigned i=0; GetTickCount64()<end && got<73728; ++i) {
                    auto wait=tuner->WaitTsStream(300);
                    if (wait==WAIT_TIMEOUT) continue;
                    check(wait==WAIT_OBJECT_0,"stream ended before fixture complete");
                    BYTE *p=nullptr;
                    DWORD bytes=0,more=0;
                    std::array<BYTE, 7*188> copy{};
                    p=copy.data();
                    auto ok=(i%2)?tuner->GetTsStream(p,&bytes,&more):tuner->GetTsStream(&p,&bytes,&more);
                    check(ok && p && bytes && !(bytes%188),"bad T TS");
                    for(DWORD off=0;off<bytes;off+=188) {
                        check(p[off]==0x47,"not TS188");
                        auto id=patTsid(p+off);
                        check(!id || id==32736,"T route delivered wrong mux");
                    }
                    got+=bytes/188;
                    file.write(reinterpret_cast<const char*>(p),bytes);
                }
                check(file.good() && got==73728,"incomplete T fixture");
                std::printf("T channel=%lu PMT-gated full TS:%u packets\n",index,got);
            }
            if (mode==L"st" || mode==L"st-real") verify(tuner,0,16400,mode==L"st"?16:128,mode==L"st");
        }
        showCounts(tuner,read,false,false);
        tuner->CloseTuner();
        showCounts(tuner,read,true,false);
        return;
    }
    check(tuner->EnumTuningSpace(0) && !tuner->EnumTuningSpace(1), "invalid tuning spaces");
    check(tuner->GetTunerName() && std::wstring(tuner->GetTunerName()) == L"LibreYuriTuner",
          "wrong tuner display name");
    check(std::wstring(tuner->EnumTuningSpace(0)) == L"LibreYuriTuner ISDB-S", "wrong tuning space");
    check(!tuner->GetReadyCount() && !tuner->SetChannel(1,0), "invalid first tune");
    check(tuner->GetCurChannel() == MAXDWORD, "unexpected initial tune");
    if (std::wstring(argv[2]) == L"mock") {
        check(!tuner->EnumChannelName(0,3), "invalid channel grouping");
        verify(tuner,0,16400,16,true);
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
        check(tuner->GetReadyCount() > 0, "old queue was not primed");
        verify(tuner,1,16401,16,true);
        verify(tuner,2,16432,16,true);
        check(!tuner->SetChannel(0,0), "rejected tune reported success");
        check(!tuner->GetReadyCount() && tuner->GetCurChannel() == MAXDWORD, "failed tune leaked old mux");
        check(tuner->WaitTsStream(50) == WAIT_ABANDONED, "failed tune not abandoned");
        verify(tuner,0,16400,16,true);
        tuner->PurgeTsStream();
    } else if (std::wstring(argv[2]) == L"broken") {
        check(!tuner->SetChannel(0,0), "bad handshake accepted");
        check(!tuner->GetReadyCount() && tuner->GetCurChannel() == MAXDWORD, "invalid stream exposed");
    } else if (std::wstring(argv[2]) == L"blocked") {
        check(static_cast<IBonDriver*>(tuner)->SetChannel(BYTE(0)), "no-data channel not opened");
        check(tuner->WaitTsStream(40) == WAIT_TIMEOUT, "no-data timeout failed");
        DWORD result = 0;
        std::thread waiter([&] { result = tuner->WaitTsStream(0); });
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
        tuner->CloseTuner();
        waiter.join();
        check(result == WAIT_ABANDONED, "close did not wake blocked consumer");
    } else {
        check((argc-2)%2 == 0, "expected pairs: <channel-index> <decimal-tsid>");
        for (int i = 2; i < argc; i += 2)
            verify(tuner, std::stoul(argv[i]), std::stoul(argv[i+1]), 128, false);
    }
    showCounts(tuner,read,false,std::wstring(argv[2]) == L"mock");
    tuner->CloseTuner();
    showCounts(tuner,read,true,std::wstring(argv[2]) == L"mock");
    check(!tuner->IsTunerOpening() && !tuner->GetReadyCount(), "close failed");
    check(tuner->OpenTuner(), "reopen failed");
    tuner->CloseTuner();
}
}

int wmain(int argc, wchar_t **argv) {
    if (argc < 3) {
        std::fprintf(stderr, "usage: b2-abi.exe <absolute-path.dll> <channel-index> <decimal-tsid> [<channel-index> <decimal-tsid> ...]\n");
        return 64;
    }
    auto dll = LoadLibraryW(argv[1]);
    int status = 1;
    try {
        check(dll != nullptr, "DLL missing");
        using Factory = IBonDriver*(*)();
        auto raw = GetProcAddress(dll,"CreateBonDriver");
        check(raw != nullptr, "CreateBonDriver missing");
        auto create = std::bit_cast<Factory>(raw);
        Driver driver(create(), [](IBonDriver *base) { base->Release(); });
        check(bool(driver), "CreateBonDriver failed (check .tsv and .ini)");
        auto read = std::bit_cast<ReadYuriTunerStatsV1>(GetProcAddress(dll,"YuriTuner_GetStatsV1"));
        auto legacy = std::bit_cast<ReadB2StatsV1>(GetProcAddress(dll,"LibreYuriB2_GetStatsV1"));
        check(read && legacy, "stats export missing");
        run(static_cast<IBonDriver2*>(driver.get()),read,argc,argv);
        // The reader is joined by CloseTuner, so these snapshots cannot race.
        YuriTunerStatsV1 current{};
        B2StatsV1 previous{};
        check(read(driver.get(), &current, sizeof(current)) &&
              legacy(driver.get(), &previous, sizeof(previous)) &&
              std::memcmp(&current, &previous, sizeof(current)) == 0,
              "incompatible legacy statistics");
        std::printf("LibreYuriTuner: stats v1 and legacy ABI match (%zu bytes)\n",sizeof(current));
        status = 0;
    } catch (const std::exception &e) {
        std::fprintf(stderr,"ABI error: %s\n",e.what());
    }
    if (dll) FreeLibrary(dll);
    return status;
}
