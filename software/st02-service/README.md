# ST‑02 receiver service — ARM/Linux

[日本語](README.ja.md) · [Project](../../README.en.md) · [FPGA sources](../../fpga/dfx-st-02/README.md)

The FPGA demodulates the channel and produces TS packets. The ARM service owns tuning, DFX and buffer lifetime; it does not demodulate or descramble the stream. The Windows player receives an ordinary MPEG transport stream and selects a service by SID.

| Part | Job |
| --- | --- |
| [Board worker](board/stworker.py) | Owns the RF and DFX locks, checks the hardware handoff (HWH) aperture, starts and stops capture, and returns the partition to S after a normal T stop. |
| [T ring consumer](board/t_stream.py) | Reads DDR records and removes the 8-byte trailer. Forwards the 188-byte packets without filtering PIDs or rewriting tables. |
| [Linux daemon](daemon/receiver.cpp) | Uses private worker pipes; accepts loopback clients, checks PAT/PMT, manages one active receive session and bounds the stream queue. |
| [Runtime gate](board/runtime.py) | Requires the matching boot set and installation receipt, platform identity, an idle receiver and exclusive ownership before using the PL. |

## 1. Run the synthetic smoke test

From the repository root, with **Linux or WSL, Bash, a C++17 G++ compiler and Python 3.10+**:

```sh
bash software/st02-service/smoke.sh
```

No root, board, Vivado, recordings, viewer or smart card. The script compiles a temporary native binary and connects only to a local mock daemon on an ephemeral port. The T fixture publishes simulated DDR records to the production ring consumer. Its PAT/PMT identify two synthetic services and its dummy payload is not playable audio or video.

**Verified on Linux in WSL:** 36,864 packets / 6,930,432 bytes arrived byte-for-byte, including 7,200 null packets and 7,200 packets with a synthetic scrambling flag. The test requires S → T → T → S, a different session on retune, refusal of stale stream IDs, legacy soft-decision requests and a wrong TSID. It also checks STOP/drain, queue overflow without a reader, and recovery after an injected media failure. Modeled checks cover rejecting an old shell and a bad HWH aperture before changing modes, blocking a second partial after an uncertain write, holding a busy DDR allocation and advancing the tail only after delivery. Completion requires exit 0, the line `PASS ST-02 synthetic S/T to TS188, stop/drain`, and five safety PASS lines. This is a software transport test, not RF, live DMA or playback validation.

### Keep a mock server running for client work

Use a fresh output directory (the builder refuses to overwrite an existing binary):

```sh
out=$(mktemp -d)
bash software/st02-service/build.sh "$out/yuritunerd"
"$out/yuritunerd" --mock "$PWD/software/st02-service/tests/fixture_worker.py" \
  --fast-switch --dfx-st --port 0
```

Use the port printed as `READY <port>`. Stop the mock with Ctrl+C. Test-only identities: S IF `1049480000`, TSID `16400`, SID `151` or `152`; T RF `473142857`, TSID `32001`, SID `2001` or `2002`. Do not use those values as instructions to tune a physical receiver. The loopback protocol is not authenticated. To reach a real board, use a trusted, explicitly provisioned local relay; never expose the daemon or relay on a public interface.

## 2. Client protocol

Send one LF-terminated ASCII command per request. Control responses and the initial stream acknowledgement are JSON lines. Frequencies, TSID and SID use decimal integers. The v1 S contract is unchanged.

| Send | Expect |
| --- | --- |
| `STATUS` | For ST‑02: `standards: ["ISDB-S", "ISDB-T"]` and `t_transport: "TS188"`. Also check `state`, `session` and `drained`. `OBSERVE` returns additional diagnostics. |
| `TUNE IF_HZ TSID SID` | Legacy S tune to the satellite IF. S selects the requested transport. `ok: true` and a nonzero `session` identify the receive generation. |
| `TUNE T RF_HZ TSID SID TS188` | T tune to the terrestrial RF. `ok: true` includes `standard: "ISDB-T"`, `transport: "TS188"` and a nonzero `session` after complete records and target PAT/PMT are available. |
| `STREAM SESSION` | On a second connection: one `{"ok":true}` line, then raw TS188 until the stream closes. Keep any bytes already read beyond the acknowledgement. |
| `STOP` | On the owning control connection: wait for the acknowledgement, then check `state: "idle"`, `session: 0` and `drained: true`. A normal T stop detaches DMA and restores S before acknowledgement. |

For T, open both sockets **before** sending TUNE. Send STATUS on the data socket and read its full reply. Then TUNE on the control socket, and send STREAM on the **same already-open data socket** as soon as TUNE succeeds. Do not pipeline or send STREAM before the session arrives. Retuning needs a new data connection and session ID, even within the same multiplex. Closing only the data socket is not STOP. Loss of the control socket releases its lease, but the client must verify that the service has drained before another receive.

A lagging data reader or missing subscription can hit the T backlog limit of **4 MiB**. The service stops that T session rather than delivering a stream with a silent gap; check `isdbt_slow_reader` or `isdbt_preroll_overflow` and wait for verified idle before a fresh request. TLR1 and SOFT are not valid protocols here. ST‑02 has no S3 receive profile.

## 3. Hardware build and installation boundary

**This source release provides the native demo and board-side implementation, not an installable ST‑02 card image or a generic upgrade kit.** On an existing Monitor‑02 system, keep its release and operating files together; do not copy the example service override or a partial bitstream onto it.

A board operator preparing a matched ST‑02 set must close all of these gates:

1. **Choose the target.** The required profile is LibreSDR Rev.5, Zynq-7020 `xc7z020clg400-2`, AD9361, Yuri `0.1.0-rc.1` PYNQ/armhf, the matched `5.15.36-libresdr-pynq` kernel and functional XRT/ZOCL. The runtime checks the board/device tree, SD partition roles, RO boot partition and writable root. A similar Zynq dev board is not a substitute.
2. **Build and stage without touching boot media.** Run `bash software/st02-service/build.sh /path/to/new/yuritunerd`. For ARM, set `CXX=arm-linux-gnueabihf-g++` to a toolchain/sysroot compatible with the target rootfs. Verify ELF32 ARM EABI hard-float, executable mode and the target's dynamic-library ABI. Build FPGA artifacts from the matching [ST‑02 sources](../../fpga/dfx-st-02/README.md). Treat the bootable S full design, matching HWH and S/T/IQ-loop partials as one configuration set. The implementation and `pr_verify`/frame checks must agree; a partial cannot initialize or replace the static shell.
3. **Require the release-specific installer and a recovery set before touching the board.** Keep the previous boot+HWH+worker set and a verified backup of the card, plus a usable local recovery path. The runtime requires the ST‑02 `yuri-r5-dfx-st-v2` manifest, unchanged legacy S first-picture bindings and station-reference data, approved files and a completed installation receipt from the boot *before* the first ST‑02 cold start. Paths and schema are in [common.py](board/common.py) and [runtime.py](board/runtime.py); the [.conf example](board/80-dfx2-fit01.conf.example) is a code reference, not a copy-and-enable recipe. Do not hand-create a receipt or bypass a file, identity, ownership or boot check. If the matching kit and recovery are unavailable, stop at the smoke test.
4. **After an authorized install, first check cold-start S with no active capture.** Expect the operating manager, DFX1 + TSF2, detached DMA and default S with the TSR2 ring and SYM1 monitor. Check service state before tuning one known channel. Verify STOP/drain before the next operator-approved test. An interrupted switch, uncertain DMA state or failed cold start requires the approved matched recovery procedure. Do not try a second partial, forcibly stop the worker, or mark it ready manually.

### What the gate protects

- In T mode the static shell reports `TSF2` and the T ring reports `TST2`. The device advertises a **16 MiB** PL-only scratch area. One contiguous **22.125 MiB** allocation holds 32,768 × 196-byte records and scratch. The PS checks packet sync, zero tag and sequence progression, sends each packet as 188 bytes, and advances tail only after successful pipe delivery. It does not read scratch.
- Fix‑01 checks the installed HWH by its absolute path and verifies the unique `isdb_pynq_0` / `0x43c00000` 4 KiB aperture before changing mode. Teardown stops production first, then allows FIFO, ring and scratch writes to drain. If DMA quiescence cannot be shown, keep the allocation pinned and diagnose. A pending switch receipt is a recovery condition.
- The runtime uses the kernel FPGA Manager for matching partials only. Its privileges belong to the verified board service, not to the demo, client or general-purpose user shell.

## Source and evidence

The daemon is the ST‑02 derivative of the [existing receiver service](../../tools/isdbs-b2/service/README.md) and reuses its mux, symbol and telemetry headers directly. The board sources track the ST‑02 Fix‑01 worker and gate; `b2_base.py` contains only the shared identity and file-access routines needed at runtime, not the historical card installer. The synthetic fixture reuses the teaching transport code and models DDR. See [LICENSE](../../LICENSE) and [NOTICE](../../NOTICE) for scope and upstream terms. Bitstreams, platform packages, install receipts and recordings are not included.
