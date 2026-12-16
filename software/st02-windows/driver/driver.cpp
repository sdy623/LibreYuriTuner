// Full TS up to the viewer boundary. The card belongs to TVTest, never to the driver.
#include <winsock2.h>
#include <ws2tcpip.h>
#include <roapi.h>
#include <winrt/Windows.Foundation.Collections.h>
#include <winrt/Windows.Data.Json.h>
#include "IBonDriver2.h"
#include "b2_stats.h"
#include "receive_only.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <charconv>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstring>
#include <deque>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <utility>
#include <vector>

namespace {
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using Json = winrt::Windows::Data::Json::JsonObject;
constexpr DWORD None = MAXDWORD;
constexpr size_t Packet = 188, Batch = 7 * Packet;
// Match the PS service's 20 s worker start + 12 s lock/PAT/PMT budgets,
// with transport margin. A timed-out command closes the control socket so PS
// can finish draining; never send a new command on an unconfirmed lease.
constexpr auto TerrestrialTuneTimeout = 35s;
constexpr auto TerrestrialRestoreTimeout = 32s; // PS STOP/drain budget is 30 s.
HMODULE module;

void require(bool ok) {
    if (!ok) throw std::runtime_error("LibreYuriTuner service connection or protocol failure");
}

// TVTest can call from both STA and MTA threads. Balance our own initialization
// only. Use the Windows SDK JSON parser rather than a substring match on "ok".
struct Apartment {
    HRESULT hr = RoInitialize(RO_INIT_MULTITHREADED);
    Apartment() { require(SUCCEEDED(hr) || hr == RPC_E_CHANGED_MODE); }
    ~Apartment() { if (SUCCEEDED(hr)) RoUninitialize(); }
};

struct Socket {
    SOCKET s = INVALID_SOCKET;
    Socket() = default;
    Socket(const Socket&) = delete;
    Socket& operator=(const Socket&) = delete;
    ~Socket() { close(); }
    bool valid() const { return s != INVALID_SOCKET; }
    void close() {
        if (valid()) closesocket(std::exchange(s, INVALID_SOCKET));
    }
    void wait(bool writing, Clock::time_point end, const std::atomic<bool>* cancel=nullptr) const {
        for (;;) {
            require(!cancel || !*cancel);
            auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(end - Clock::now()).count();
            require(ms > 0);
            if (cancel && ms>100) ms=100;
            timeval t{long(ms / 1000), long(ms % 1000 * 1000)};
            fd_set set{}, errors{};
            FD_SET(s, &set);
            FD_SET(s, &errors);
            const int n=select(0, writing ? nullptr : &set, writing ? &set : nullptr, &errors, &t);
            if (!n && cancel) continue;
            require(n>0 && FD_ISSET(s, &set) && !FD_ISSET(s, &errors));
            return;
        }
    }
    void connectTo(const sockaddr_in &address, const std::atomic<bool>* cancel=nullptr) {
        s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        u_long enable = 1;
        require(valid() && ioctlsocket(s, FIONBIO, &enable) == 0);
        if (connect(s, reinterpret_cast<const sockaddr*>(&address), sizeof(address)) != 0) {
            require(WSAGetLastError() == WSAEWOULDBLOCK);
            wait(true, Clock::now() + 3s,cancel);
            int err = 0, size = sizeof(err);
            require(getsockopt(s, SOL_SOCKET, SO_ERROR, reinterpret_cast<char*>(&err), &size) == 0 && !err);
        }
    }
    Json request(const std::string &command, std::chrono::milliseconds timeout,
                 const std::atomic<bool>* cancel=nullptr) const {
        const auto end = Clock::now() + timeout;
        for (size_t pos = 0; pos < command.size();) {
            wait(true, end,cancel);
            int n = send(s, command.data() + pos, int(command.size() - pos), 0);
            require(n > 0);
            pos += n;
        }
        // Keep the binary TS bytes following the STREAM reply in the socket.
        std::string text;
        std::array<char,4096> buf;
        for (;;) {
            wait(false, end,cancel);
            int n = recv(s, buf.data(), int(buf.size()), MSG_PEEK);
            require(n > 0);
            const auto newline = std::find(buf.data(), buf.data() + n, '\n');
            const auto size = newline == buf.data() + n ? n : int(newline - buf.data()) + 1;
            n = recv(s, buf.data(), size, 0);
            require(n > 0 && text.size() + n <= 65536);
            text.append(buf.data(), n);
            if (text.back() == '\n') {
                // A caller which did not initialize COM may uninitialize the last
                // apartment after each call. Never cache the JSON factory past it.
                auto factory = winrt::try_get_activation_factory<Json, winrt::Windows::Data::Json::IJsonObjectStatics>();
                require(bool(factory));
                return factory.Parse(winrt::to_hstring(text));
            }
        }
    }
};

#include "target_psi.hpp"

struct Mux {
    std::wstring label;
    std::string tune;
    unsigned tsid{},sid{};
    std::uint64_t hz{};
};

uint64_t checkNumber(std::string_view text, uint64_t min, uint64_t max) {
    uint64_t value;
    const auto end = text.data() + text.size();
    const auto result = std::from_chars(text.data(), end, value);
    require(result.ec == std::errc() && result.ptr == end && value >= min && value <= max);
    return value;
}

std::array<std::vector<Mux>,2> readTable(const std::filesystem::path &path) {
    std::ifstream in(path);
    std::string line;
    require(bool(std::getline(in, line)));
    const bool dual = line == "standard\thz\ttsid\tsid\tname";
    require(dual || line == "if_hz\ttsid\tsid\tname");
    std::array<std::vector<Mux>,2> entries;
    while (std::getline(in, line)) {
        std::string tune = "TUNE ";
        std::string_view row(line);
        DWORD space = 0;
        if (dual) {
            const auto tab = row.find('\t');
            require(tab != row.npos);
            const auto standard = row.substr(0,tab);
            require(standard == "ISDB-S" || standard == "ISDB-T");
            if (standard == "ISDB-T") {
                space = 1;
                tune += "T ";
            }
            row.remove_prefix(tab+1);
        }
        unsigned ids[2]{};
        std::uint64_t hz{};
        for (int i = 0; i < 3; ++i) {
            auto tab = row.find('\t');
            require(tab != std::string_view::npos);
            auto n = row.substr(0, tab);
            const auto value=checkNumber(n, i == 0 ? 70000000 : 1, i == 0 ? 6000000000ULL : 65535);
            if(i) ids[i-1]=unsigned(value);
            else hz=value;
            tune += n;
            tune += i == 2 ? (space == 1 ? " TS188\n" : "\n") : " ";
            row.remove_prefix(tab + 1);
        }
        require(!row.empty() && row.size() < 1024 && row.find_first_of("\t\r") == row.npos &&
                row.find('\0') == row.npos);
        require(entries[space].size() < 256);
        entries[space].push_back({std::wstring(winrt::to_hstring(row)), std::move(tune),ids[0],ids[1],hz});
    }
    require(in.eof() && (!entries[0].empty() || !entries[1].empty()));
    return entries;
}

class Receiver final : public IBonDriver2 {
    std::array<std::vector<Mux>,2> channels;
    sockaddr_in endpoint{};
    std::mutex controlLock;
    Socket control, stream;
    std::thread reader;
    std::mutex selectionLock;
    std::thread selection;
    bool tvTest = false;
    std::atomic<bool> switching=false, cancelSelection=false;
    bool ownsLease=false, ownsTerrestrial=false, targetReady=false;
    std::filesystem::path tReceipt;
    std::atomic<bool> opened = false;
    std::atomic<std::uint64_t> current = UINT64_MAX;
    float signal = 0;
    Clock::time_point nextStatus{};

    std::mutex bufferLock;
    std::condition_variable changed;
    std::deque<std::vector<BYTE>> queue;
    std::vector<BYTE> last;
    bool stopping = true, eof = true;
    YuriTunerStatsV1 stats{};

    void clearQueue(std::uint64_t &reason) {
        reason += stats.queued_packets;
        stats.queued_packets = 0;
        queue.clear();
    }

    bool appendTs(const BYTE* start,size_t len) {
        std::unique_lock lock(bufferLock);
        changed.wait(lock, [&] { return stopping || queue.size() < 2048; });
        if (stopping) return false;
        queue.emplace_back(start,start+len);
        stats.accepted_packets += len / Packet;
        stats.queued_packets += len / Packet;
        stats.peak_packets = std::max(stats.peak_packets, stats.queued_packets);
        changed.notify_all();
        return true;
    }

    void receive(const Mux* terrestrial=nullptr) noexcept {
        try {
            std::array<BYTE, 32*Batch> buf;
            std::vector<BYTE> preRoll;
            TargetPsi table(terrestrial?terrestrial->tsid:0,terrestrial?terrestrial->sid:0);
            bool matched=!terrestrial;
            size_t pending = 0;
            auto limit=Clock::now()+8s;
            while (true) {
                stream.wait(false, matched ? Clock::now()+5s : limit);
                const auto n=recv(stream.s,reinterpret_cast<char*>(buf.data())+pending,
                                  int(buf.size()-pending),0);
                require(n>0 || (n==0 && !pending));
                if (!n) break;
                {
                    std::lock_guard guard(bufferLock);
                    stats.socket_bytes+=n;
                }
                pending += n;
                size_t pos = 0;
                while (pending - pos >= Packet) {
                    size_t len = std::min(Batch, (pending - pos) / Packet * Packet);
                    for (size_t i = 0; i < len; i += Packet) require(buf[pos+i] == 0x47);
                    if (!matched) {
                        preRoll.insert(preRoll.end(),buf.data()+pos,buf.data()+pos+len);
                        // A-layer service PMTs can arrive later than B-layer
                        // PATs. Keep initial bytes (including null and unknown
                        // PID) until the selected PMT, rather than trimming.
                        require(preRoll.size()<=32768*Packet);
                        for (size_t i=0;i<len;i+=Packet) matched=table.accept(buf.data()+pos+i);
                        if (matched) {
                            {
                                std::lock_guard lock(bufferLock);
                                // TVTest may not read until SetChannel returns.
                                // Let it drain even when the validated pre-roll
                                // is larger than our normal delivery queue.
                                targetReady=true;
                                changed.notify_all();
                            }
                            for (size_t i=0;i<preRoll.size();i+=Batch)
                                if (!appendTs(preRoll.data()+i,std::min(Batch,preRoll.size()-i))) return;
                            preRoll.clear();
                        }
                    } else if (!appendTs(buf.data()+pos,len)) return;
                    pos += len;
                }
                pending -= pos;
                if (pending) std::memmove(buf.data(), buf.data()+pos, pending);
            }
        } catch (...) {
            shutdown(stream.s, SD_BOTH);
            std::lock_guard guard(bufferLock);
            if (!stopping) {
                ++stats.stream_errors;
                if (terrestrial) { clearQueue(stats.cleared_on_fault); targetReady=false; }
            }
        }
        std::lock_guard lock(bufferLock);
        eof = true;
        changed.notify_all();
    }

    // All transitions serialize on controlLock. Joining the only producer before
    // retuning means no late data from a previous socket can enter the new queue.
    void detach(std::uint64_t &reason) {
        current = UINT64_MAX;
        {
            std::lock_guard lock(bufferLock);
            stopping = eof = true;
            targetReady = false;
            clearQueue(reason);
        }
        changed.notify_all();
        if (stream.valid()) shutdown(stream.s, SD_BOTH);
        if (reader.joinable()) reader.join();
        stream.close();
        signal = 0;
        nextStatus = {};
    }

    void releaseLease() noexcept {
        const auto timeout = ownsTerrestrial ? TerrestrialRestoreTimeout : 3s;
        ownsTerrestrial=false;
        if (!control.valid()) return;
        if (!ownsLease) { control.close(); return; }
        ownsLease=false;
        try {
            Apartment apartment;
            control.request("STOP\n", timeout);
        } catch (...) {
            // The server also releases ownership on control EOF.
        }
        control.close();
    }

    void writeTReceipt(const Mux &mux,DWORD session) const noexcept {
        if (tReceipt.empty()) return;
        try {
            auto tmp=tReceipt;
            tmp+=L".tmp";
            std::ofstream file(tmp,std::ios::trunc|std::ios::binary);
            file << "{\"format\":\"TS188\",\"state\":\"pat_pmt_valid\",\"pid\":" << GetCurrentProcessId()
                 << ",\"session\":" << session << ",\"rf_hz\":" << mux.hz
                 << ",\"tsid\":" << mux.tsid << ",\"sid\":" << mux.sid << "}\n";
            file.close();
            if (file) MoveFileExW(tmp.c_str(),tReceipt.c_str(),MOVEFILE_REPLACE_EXISTING);
        } catch (...) { /* Observability cannot stop or change the stream. */ }
    }

    BOOL take(BYTE *dst, BYTE **view, DWORD *size, DWORD *remain) {
        if ((!dst && !view) || !size || !remain) return FALSE;
        std::lock_guard lock(bufferLock);
        if (view) *view = nullptr;
        *remain = *size = 0;
        if (switching || queue.empty()) return TRUE;
        last = std::move(queue.front());
        queue.pop_front();
        // One boundary for S, T (including validated pre-roll) and both ABI overloads.
        // Do not pass update routing to the local card processor. Keep raw consumers intact.
        if (tvTest) {
            for (size_t pos=0; pos<last.size(); pos+=Packet) receive_only(last.data()+pos);
        }
        stats.queued_packets -= last.size() / Packet;
        stats.delivered_packets += last.size() / Packet;
        *size = DWORD(last.size());
        *remain = DWORD(queue.size());
        if (view) *view = last.data();
        else std::memcpy(dst, last.data(), last.size());
        changed.notify_all();
        return TRUE;
    }

public:
    Receiver() {
        wchar_t path[32768], host[64];
        DWORD n = GetModuleFileNameW(module, path, DWORD(std::size(path)));
        require(n && n < std::size(path));
        std::filesystem::path profile(path);
        n=GetModuleFileNameW(nullptr,path,DWORD(std::size(path)));
        require(n && n < std::size(path));
        tvTest = _wcsicmp(std::filesystem::path(path).filename().c_str(),L"TVTest.exe")==0;
        wchar_t report[32768];
        DWORD len=GetEnvironmentVariableW(L"LIBREYURI_T_LOCK_RECEIPT",report,DWORD(std::size(report)));
        if(len && len<std::size(report)) {
            std::filesystem::path p(report);
            if(p.is_absolute() && p.filename()==L"t-lock.json") tReceipt=std::move(p);
        }
        channels = readTable(profile.replace_extension(L".tsv"));
        profile.replace_extension(L".ini");
        GetPrivateProfileStringW(L"Receiver", L"Host", L"127.0.0.1", host, DWORD(std::size(host)), profile.c_str());
        auto port = GetPrivateProfileIntW(L"Receiver", L"Port", 21520, profile.c_str());
        require(port > 0 && port <= 65535 && InetPtonW(AF_INET, host, &endpoint.sin_addr) == 1);
        endpoint.sin_family = AF_INET;
        endpoint.sin_port = htons(static_cast<unsigned short>(port));
    }
    ~Receiver() { CloseTuner(); }
    YuriTunerStatsV1 counters() {
        std::lock_guard lock(bufferLock);
        return stats;
    }
    void Release() override { delete this; }
    LPCTSTR GetTunerName() override { return L"LibreYuriTuner"; }
    LPCTSTR EnumTuningSpace(DWORD space) override { return space == 0 ? L"LibreYuriTuner ISDB-S" :
        space == 1 && !channels[1].empty() ? L"LibreYuriTuner ISDB-T" : nullptr; }
    LPCTSTR EnumChannelName(DWORD space, DWORD index) override {
        return space < channels.size() && index < channels[space].size() ? channels[space][index].label.c_str() : nullptr;
    }
    const DWORD GetCurSpace() override { return DWORD(current.load() >> 32); }
    const DWORD GetCurChannel() override { return DWORD(current.load()); }
    const BOOL IsTunerOpening() override { return opened ? TRUE : FALSE; }

    const BOOL OpenTuner() override {
        std::lock_guard serial(selectionLock);
        std::lock_guard lock(controlLock);
        if (opened) return TRUE;
        WSADATA info{};
        if (WSAStartup(MAKEWORD(2,2), &info)) return FALSE;
        opened = true;
        return TRUE;
    }

    void CloseTuner() override {
        std::lock_guard serial(selectionLock);
        {
            std::lock_guard guard(bufferLock);
            cancelSelection = true;
        }
        changed.notify_all();
        if (selection.joinable()) selection.join();
        std::lock_guard lock(controlLock);
        if (!opened) return;
        detach(stats.cleared_on_close);
        releaseLease();
        opened = false;
        WSACleanup();
    }

    const BOOL SetChannel(BYTE index) override { return SetChannel(0, index); }
    const BOOL SetChannel(DWORD space, DWORD index) override {
        if (!EnumChannelName(space, index)) return FALSE;
        std::lock_guard serial(selectionLock);
        if (!opened || switching) return FALSE;
        if (selection.joinable()) selection.join();
        // This LibISDB/TVTest version only allows 10 s for SetChannel and
        // never starts consuming TS when that request reports timeout.
        // In TVTest, accept the selection promptly but publish current/TS
        // only after verification. Other ABI consumers remain synchronous.
        if (tvTest && (space==1 || GetCurSpace()==1)) {
            try {
                cancelSelection = false;
                {
                    std::lock_guard guard(bufferLock);
                    switching = true;
                    current = UINT64_MAX;
                }
                selection=std::thread([this,space,index] {
                    selectChannel(space,index,&cancelSelection);
                    {
                        std::lock_guard guard(bufferLock);
                        switching=false;
                    }
                    changed.notify_all();
                });
                return TRUE;
            } catch (...) {
                // Failure to create the worker must not expose the old mux.
                std::lock_guard lock(controlLock);
                detach(stats.cleared_on_fault);
                ownsTerrestrial=ownsLease=false;
                control.close(); // PS drains on EOF; no wait in TVTest's streaming thread.
                switching=false;
                changed.notify_all();
                return FALSE;
            }
        }
        return selectChannel(space,index);
    }

private:
    BOOL selectChannel(DWORD space, DWORD index, const std::atomic<bool>* cancel=nullptr) {
        std::lock_guard lock(controlLock);
        if (!opened) return FALSE;
        const auto &mux=channels[space][index];
        detach(stats.cleared_on_tune);
        bool controlReplyPending = false;
        try {
            Apartment apartment;
            require(!cancel || !*cancel);
            if (ownsTerrestrial && space==0) {
                // Return the measured T session to S before sending a v1 S tune;
                // same-standard T changes retain the control lease.
                controlReplyPending = true;
                require(control.valid() && control.request("STOP\n",TerrestrialRestoreTimeout,cancel).GetNamedBoolean(L"ok"));
                control.close();
                ownsTerrestrial=ownsLease=false;
                controlReplyPending = false;
            }
            if (space==1) {
                // The PS TS queue starts with the TUNE ACK. Finish opening
                // the second SSH channel now, then attach that same socket
                // immediately after ACK to avoid overrunning the 4 MiB queue.
                stream.connectTo(endpoint,cancel);
                require(stream.request("STATUS\n",10s,cancel).GetNamedBoolean(L"ok"));
            }
            if (!control.valid()) control.connectTo(endpoint,cancel);
            controlReplyPending = space==1 || cancel;
            Json answer = control.request(mux.tune, space==1?TerrestrialTuneTimeout:25s,cancel);
            controlReplyPending = false;
            if (!answer.GetNamedBoolean(L"ok")) {
                if (space==1) {
                    stream.close();
                    // PS may still be draining on an error reply. Reopen the
                    // control connection rather than reuse its uncertain state.
                    control.close();
                    ownsTerrestrial=ownsLease=false;
                }
                return FALSE;
            }
            ownsLease=true;
            if (space==1) ownsTerrestrial=true; // Even a malformed ACK can own hardware.
            const auto standard = answer.GetNamedString(L"standard", L"");
            if (space==1) {
                require(standard == L"ISDB-T" && answer.GetNamedString(L"transport",L"")==L"TS188");
            } else require(standard.empty() || standard == L"ISDB-S");
            const double id = answer.GetNamedNumber(L"session");
            require(id >= 1 && id <= MAXDWORD && std::floor(id) == id);
            if (space==0) stream.connectTo(endpoint,cancel);
            const auto request = "STREAM "+std::to_string(DWORD(id))+"\n";
            auto reply=stream.request(request,5s,cancel);
            require(reply.GetNamedBoolean(L"ok"));
            if (space==1) require(!reply.HasKey(L"transport") || reply.GetNamedString(L"transport")==L"TS188");
            {
                std::lock_guard guard(bufferLock);
                stopping = eof = false;
            }
            reader = std::thread([this,space,&mux] { receive(space==1?&mux:nullptr); });
            {
                std::unique_lock guard(bufferLock);
                if (space==1)
                    require(changed.wait_for(guard,8s,[&] { return targetReady||eof||(cancel&&*cancel); }) && targetReady);
                require(!cancel || !*cancel);
                ++stats.tunes;
            }
            current = (std::uint64_t(space) << 32) | index;
            if (space==1) writeTReceipt(mux,DWORD(id));
            return TRUE;
        } catch (...) {
            detach(stats.cleared_on_fault);
            if (!controlReplyPending && (ownsTerrestrial || (cancel && ownsLease))) releaseLease();
            else { ownsTerrestrial=ownsLease=false; control.close(); }
            return FALSE;
        }
    }

public:
    const float GetSignalLevel() override {
        std::unique_lock lock(controlLock, std::try_to_lock);
        if (!lock || current == UINT64_MAX) return 0;
        {
            std::lock_guard guard(bufferLock);
            if (eof) return 0;
        }
        if (Clock::now() < nextStatus) return signal;
        try {
            Apartment apartment;
            auto status = control.request("STATUS\n", 1s);
            signal = 0;
            if (status.GetNamedBoolean(L"ok") && status.HasKey(L"signal_db")) {
                auto level = status.GetNamedValue(L"signal_db");
                if (level.ValueType() == winrt::Windows::Data::Json::JsonValueType::Number)
                    signal = float(level.GetNumber());
            }
            nextStatus = Clock::now() + 1s;
            return signal;
        } catch (...) {
            detach(stats.cleared_on_fault);
            // This callback can run on TVTest's streaming thread. A broken
            // control channel is safest closed, leaving PS to drain on EOF.
            ownsTerrestrial=ownsLease=false;
            control.close();
            return 0;
        }
    }

    const DWORD WaitTsStream(DWORD timeout = 0) override {
        std::unique_lock lock(bufferLock);
        auto done = [&] { return !switching && (!queue.empty() || eof); };
        if (!timeout) changed.wait(lock, done);
        else if (!changed.wait_for(lock, std::chrono::milliseconds(timeout), done)) return WAIT_TIMEOUT;
        return !queue.empty() ? WAIT_OBJECT_0 : WAIT_ABANDONED;
    }
    const DWORD GetReadyCount() override {
        std::lock_guard lock(bufferLock);
        return switching ? 0 : DWORD(queue.size());
    }
    const BOOL GetTsStream(BYTE *dst, DWORD *size, DWORD *remain) override {
        return dst && take(dst, nullptr, size, remain);
    }
    const BOOL GetTsStream(BYTE **dst, DWORD *size, DWORD *remain) override {
        return dst && take(nullptr, dst, size, remain);
    }
    void PurgeTsStream() override {
        std::lock_guard lock(bufferLock);
        clearQueue(stats.cleared_on_purge);
        changed.notify_all();
    }
};
}  // namespace

extern "C" __declspec(dllexport) IBonDriver* CreateBonDriver() {
    try { return new Receiver(); } catch (...) { return nullptr; }
}

extern "C" __declspec(dllexport) BOOL WINAPI YuriTuner_GetStatsV1(
        IBonDriver *driver, YuriTunerStatsV1 *out, DWORD size) {
    if (!driver || !out || size != sizeof(*out)) return FALSE;
    auto *receiver = dynamic_cast<Receiver*>(driver);
    if (!receiver) return FALSE;
    *out = receiver->counters();
    return TRUE;
}

extern "C" __declspec(dllexport) BOOL WINAPI LibreYuriB2_GetStatsV1(
        IBonDriver *driver, B2StatsV1 *out, DWORD size) {
    return YuriTuner_GetStatsV1(driver, out, size);
}

BOOL APIENTRY DllMain(HMODULE dll, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        module = dll;
        DisableThreadLibraryCalls(dll);
    }
    return TRUE;
}
