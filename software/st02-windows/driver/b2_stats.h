#pragma once

#include "IBonDriver.h"
#include <cstdint>

// Optional extension, separate from the IBonDriver2 vtable. All counts are
// cumulative for the lifetime of this driver object, across reopens and tunes.
struct B2StatsV1 {
    std::uint64_t tunes, socket_bytes, accepted_packets, delivered_packets;
    std::uint64_t queued_packets, peak_packets;
    std::uint64_t cleared_on_tune, cleared_on_purge, cleared_on_close, cleared_on_fault;
    std::uint64_t stream_errors;
};

using ReadB2StatsV1 = BOOL (WINAPI *)(IBonDriver *, B2StatsV1 *, DWORD);

// New code uses YuriTuner_GetStatsV1. Keep the original struct tag, ABI and
// type aliases for callers compiled against LibreYuriB2_GetStatsV1.
using YuriTunerStatsV1 = B2StatsV1;
using ReadYuriTunerStatsV1 = ReadB2StatsV1;
static_assert(sizeof(YuriTunerStatsV1) == 11 * sizeof(std::uint64_t));
