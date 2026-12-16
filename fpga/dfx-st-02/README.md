# ST‑02 FPGA source: one shell, two receivers

[日本語](README.ja.md) · [Project](../../README.en.md) · [Monitor‑02 FPGA](../README.md)

ST‑02 returns 188-byte MPEG transport packets for **both ISDB‑S and ISDB‑T**. The receive partition holds one personality at a time; replacing it leaves the shared register interface, DDR master and TS ring in the static design. The target is LibreSDR Rev.5, `xc7z020clg400-2`, with an AD9361 sample path and an 80 MHz receiver core.

| Entry point | Role | Output |
|---|---|---|
| [Static shell](static/isdb_pynq.v) | AXI-Lite, isolation/reset, TS and bounded DDR transfers | Shell ID `TSF2` at offset `0x420`; 196-byte ring records |
| [S partition](s/demod_top.v) | Frequency correction, symbol recovery, TMCC and satellite channel decoding | `TSR2` and `SYM1` monitoring; hardware TSID selection |
| [T partition](t/demod_top.v) | OFDM synchronization, FFT, equalization, soft decisions and [FEC](t/st02_fec.sv) | `TST2`; both A/B layers recombined by the shell |
| [IQ loop partition](loop/demod_top.v) | Diagnostic I/Q path | No TS |

## What T does with the A and B layers

The partition sends soft decisions and TMCC to [the shell deinterleaver](static/st02_deint.sv). Its history uses a 16 MiB DDR scratch range through [the bounded HP0 master](static/st02_hp.sv); it returns ordered soft decisions to the partition for Viterbi and Reed–Solomon decoding. Registered reset, a two-entry elastic buffer and registered return signals cut the combinational round trip across the partition boundary. [The shell multiplexer](static/st02_mux.sv) interleaves A/B packets on the supported schedule and restores only the empty slots with null packets. It does not rewrite PCR, filter by SID or perform conditional access.

The supported T profile is **Mode 3 / guard interval 1/8**, with partial reception: A is one QPSK segment at 2/3 (I=4, TMCC interleave code K3), B is twelve 64QAM segments at 3/4 (I=2, K2). A frame has 64 A packets + 2,592 B packets + 1,952 restored null slots = **4,608 TS188 slots**. A different TMCC profile is a stop condition, not a request to guess the nearest mode. ISDB‑S3 is outside this design.

The PS ring stores a 188-byte packet plus an 8-byte tag/sequence trailer. A same-generation host strips the trailer for network TS delivery. ST‑01's `TLR1` was a soft-decision transport; a client for that format must not read the ST‑02 ring as if it were compatible. Neither Monitor‑02 nor ST‑01 can accept an ST‑02 partial bitstream.

## Run an offline smoke test

From the repository root, with Linux or WSL, Python 3, Bash, Verilator **5.020**, GNU Make and a C++ compiler on PATH:

```sh
python3 -B fpga/dfx-st-02/check_sources.py
bash fpga/dfx-st-02/simulate.sh ../st02-smoke
```

Use a new output directory and paths without spaces. The two `PASS` lines check:

1. HP0 address bounds, split AXI channel stalls, orderly completion of already-declared bursts, error responses and ring/scratch arbitration.
2. Static shell profile/refusal, stream faults, sticky status, cleanup and isolation with a synthetic partition stand-in. A single zero I/Q sample initializes the model; it does not represent an RF signal.

The test requires no board, submodules, Vivado, card or recording. It uses a cycle model, not physical DDR or timing sign-off. Output logs stay in `hp/` and `shell/` under the given directory; a missing `PASS` or nonzero exit is a failure. This source bundle passed both tests on Ubuntu 24.04 with Verilator 5.020 and GCC 13.3; S, T and IQ loop were also checked separately for elaboration.

The optional `simulate.sh NEW_OUT IQ REF_TS` form reruns the historical T comparison using the **same** authorized fixture: 40,634,915 complex signed 16-bit little-endian I/Q samples and 73,728 aligned reference packets (188 bytes each). It is a fixed-vector test, not a generic IQ-to-TS converter. The fixture and decoded stream are private and are not part of this release.

## Route a candidate without creating a boot image

Use Vivado 2022.2 on Linux and an independently prepared LibreSDR Rev.5 HDL tree with the generated project includes used by the platform. The [pinned platform and HDL revisions](../../LibreYuriTuner/dependencies.lock.json) identify the source base; the gitlinks alone do not supply the generated board project. The [parent FPGA guide](../README.md) describes the prepared board inputs.

```sh
bash fpga/dfx-st-02/implement.sh /path/to/prepared/r5/hdl /path/to/new/st02-route
```

The script stages a copy, synthesizes the three personalities, routes S, locks the static routing and implements both children against that shell. Its final marker means the route/timing/DRC checks and all three `pr_verify -full_check` comparisons passed. Inspect all three timing reports, including unconstrained endpoints; copy no files to a board. The public fresh-route wrapper was syntax-checked, not run in Vivado. The reference build used a previously routed S/loop shell and rebuilt the final T child against that locked shell. A fresh route need not match it bit for bit.

This release does not contain a board-ready ST‑02 boot set. A deployment needs a single matched generation of the full image, partials, HWH, Linux runtime and service, and an independent recovery copy for that board. Do not use any Monitor‑02 partials, boot pair or prepared state as ST‑02 artifacts.

## Source provenance

The RTL, source lists and ROMs in the four partition directories match the final ST‑02 implementation inputs and cycle-model inputs. The developer scripts only stage and test this same HDL. [NOTICE](NOTICE) explains the generated modules, reference tables and license boundaries.
