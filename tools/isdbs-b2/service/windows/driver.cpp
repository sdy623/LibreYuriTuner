// Private receive-only Windows candidate. Replace CAT packets before TVTest.
#include "receive_only.h"
#include <winsock2.h>
#include <ws2tcpip.h>
#include <roapi.h>
#include <winrt/Windows.Foundation.Collections.h>
#include <winrt/Windows.Data.Json.h>
#include "IBonDriver2.h"
#include "b2_stats.h"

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
    void wait(bool writing, Clock::time_point end) const {
        auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(end - Clock::now()).count();
        require(ms > 0);
        timeval t{long(ms / 1000), long(ms % 1000 * 1000)};
        fd_set set{}, errors{};
        FD_SET(s, &set);
        FD_SET(s, &errors);
        require(select(0, writing ? nullptr : &set, writing ? &set : nullptr, &errors, &t) > 0
                && FD_ISSET(s, &set) && !FD_ISSET(s, &errors));
    }
    void connectTo(const sockaddr_in &address) {
        s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        u_long enable = 1;
        require(valid() && ioctlsocket(s, FIONBIO, &enable) == 0);
        if (connect(s, reinterpret_cast<const sockaddr*>(&address), sizeof(address)) != 0) {
            require(WSAGetLastError() == WSAEWOULDBLOCK);
            wait(true, Clock::now() + 3s);
            int err = 0, size = sizeof(err);
            require(getsockopt(s, SOL_SOCKET, SO_ERROR, reinterpret_cast<char*>(&err), &size) == 0 && !err);
        }
    }
    Json request(const std::string &command, std::chrono::milliseconds timeout) const {
        const auto end = Clock::now() + timeout;
        for (size_t pos = 0; pos < command.size();) {
            wait(true, end);
            int n = send(s, command.data() + pos, int(command.size() - pos), 0);
            require(n > 0);
            pos += n;
        }
        // Keep the binary TS bytes following the STREAM reply in the socket.
        std::string text;
        std::array<char,4096> buf;
        for (;;) {
            wait(false, end);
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

struct Mux {
    std::wstring label;
    std::string tune;
};

void checkNumber(std::string_view text, uint64_t min, uint64_t max) {
    uint64_t value;
    const auto end = text.data() + text.size();
    const auto result = std::from_chars(text.data(), end, value);
    require(result.ec == std::errc() && result.ptr == end && value >= min && value <= max);
}

std::vector<Mux> readTable(const std::filesystem::path &path) {
    std::ifstream in(path);
    std::string line;
    require(bool(std::getline(in, line)) && line == "if_hz\ttsid\tsid\tname");
    std::vector<Mux> entries;
    while (std::getline(in, line)) {
        std::string tune = "TUNE ";
        std::string_view row(line);
        for (int i = 0; i < 3; ++i) {
            auto tab = row.find('\t');
            require(tab != std::string_view::npos);
            auto n = row.substr(0, tab);
            checkNumber(n, i == 0 ? 70000000 : 1, i == 0 ? 6000000000ULL : 65535);
            tune += n;
            tune += i == 2 ? '\n' : ' ';
            row.remove_prefix(tab + 1);
        }
        require(!row.empty() && row.size() < 1024 && row.find_first_of("\t\r") == row.npos &&
                row.find('\0') == row.npos);
        entries.push_back({std::wstring(winrt::to_hstring(row)), std::move(tune)});
    }
    require(in.eof() && !entries.empty());
    return entries;
}

class Receiver final : public IBonDriver2 {
    std::vector<Mux> channels;
    sockaddr_in endpoint{};
    std::mutex controlLock;
    Socket control, stream;
    std::thread reader;
    std::atomic<bool> opened = false;
    std::atomic<DWORD> channel = None;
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

    void receive() noexcept {
        try {
            std::array<BYTE, 32*Batch> buf;
            size_t pending = 0;
            while (true) {
                stream.wait(false, Clock::now() + 5s);
                int n = recv(stream.s, reinterpret_cast<char*>(buf.data()) + pending,
                             int(buf.size() - pending), 0);
                require(n > 0 || (n == 0 && !pending));
                if (!n) break;
                {
                    std::lock_guard guard(bufferLock);
                    stats.socket_bytes += n;
                }
                pending += n;
                size_t pos = 0;
                while (pending - pos >= Packet) {
                    size_t len = std::min(Batch, (pending - pos) / Packet * Packet);
                    for (size_t i = 0; i < len; i += Packet) {
                        require(buf[pos+i] == 0x47);
                        receive_only(buf.data()+pos+i);
                    }
                    std::unique_lock lock(bufferLock);
                    // Never silently evict old packets. Backpressure reaches the service.
                    changed.wait(lock, [&] { return stopping || queue.size() < 2048; });
                    if (stopping) return;
                    queue.emplace_back(buf.data()+pos, buf.data()+pos+len);
                    stats.accepted_packets += len / Packet;
                    stats.queued_packets += len / Packet;
                    stats.peak_packets = std::max(stats.peak_packets, stats.queued_packets);
                    pos += len;
                    changed.notify_all();
                }
                pending -= pos;
                if (pending) std::memmove(buf.data(), buf.data()+pos, pending);
            }
        } catch (...) {
            shutdown(stream.s, SD_BOTH);
            std::lock_guard guard(bufferLock);
            if (!stopping) ++stats.stream_errors;
        }
        std::lock_guard lock(bufferLock);
        eof = true;
        changed.notify_all();
    }

    // All transitions serialize on controlLock. Joining the only producer before
    // retuning means no late data from a previous socket can enter the new queue.
    void detach(std::uint64_t &reason) {
        channel = None;
        {
            std::lock_guard lock(bufferLock);
            stopping = eof = true;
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
        if (!control.valid()) return;
        try {
            Apartment apartment;
            control.request("STOP\n", 3s);
        } catch (...) {
            // The server also releases ownership on control EOF.
        }
        control.close();
    }

    BOOL take(BYTE *dst, BYTE **view, DWORD *size, DWORD *remain) {
        if ((!dst && !view) || !size || !remain) return FALSE;
        std::lock_guard lock(bufferLock);
        if (view) *view = nullptr;
        *remain = *size = 0;
        if (queue.empty()) return TRUE;
        last = std::move(queue.front());
        queue.pop_front();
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
    LPCTSTR EnumTuningSpace(DWORD space) override { return space == 0 ? L"LibreYuriTuner ISDB-S" : nullptr; }
    LPCTSTR EnumChannelName(DWORD space, DWORD index) override {
        return space == 0 && index < channels.size() ? channels[index].label.c_str() : nullptr;
    }
    const DWORD GetCurSpace() override { return channel == None ? None : 0; }
    const DWORD GetCurChannel() override { return channel.load(); }
    const BOOL IsTunerOpening() override { return opened ? TRUE : FALSE; }

    const BOOL OpenTuner() override {
        std::lock_guard lock(controlLock);
        if (opened) return TRUE;
        WSADATA info{};
        if (WSAStartup(MAKEWORD(2,2), &info)) return FALSE;
        opened = true;
        return TRUE;
    }

    void CloseTuner() override {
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
        std::lock_guard lock(controlLock);
        if (!opened) return FALSE;
        detach(stats.cleared_on_tune);
        try {
            Apartment apartment;
            if (!control.valid()) control.connectTo(endpoint);
            Json answer = control.request(channels[index].tune, 25s);
            if (!answer.GetNamedBoolean(L"ok")) return FALSE;
            const double id = answer.GetNamedNumber(L"session");
            require(id >= 1 && id <= MAXDWORD && std::floor(id) == id);
            stream.connectTo(endpoint);
            const auto request = "STREAM " + std::to_string(DWORD(id)) + "\n";
            require(stream.request(request, 5s).GetNamedBoolean(L"ok"));
            {
                std::lock_guard guard(bufferLock);
                stopping = eof = false;
            }
            reader = std::thread([this] { receive(); });
            {
                std::lock_guard guard(bufferLock);
                ++stats.tunes;
            }
            channel = index;
            return TRUE;
        } catch (...) {
            detach(stats.cleared_on_fault);
            control.close();
            return FALSE;
        }
    }

    const float GetSignalLevel() override {
        std::unique_lock lock(controlLock, std::try_to_lock);
        if (!lock || channel == None) return 0;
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
            control.close();
            return 0;
        }
    }

    const DWORD WaitTsStream(DWORD timeout = 0) override {
        std::unique_lock lock(bufferLock);
        auto done = [&] { return !queue.empty() || eof; };
        if (!timeout) changed.wait(lock, done);
        else if (!changed.wait_for(lock, std::chrono::milliseconds(timeout), done)) return WAIT_TIMEOUT;
        return !queue.empty() ? WAIT_OBJECT_0 : WAIT_ABANDONED;
    }
    const DWORD GetReadyCount() override {
        std::lock_guard lock(bufferLock);
        return DWORD(queue.size());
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
