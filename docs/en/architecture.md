# From the antenna to a Windows service

[Overview](../../README.en.md) · [日本語](../ja/architecture.md) · [Install](install.md) · [Architecture](architecture.md) · [FPGA appendix](fpga.md)

![Receiver signal path](../figures/receiver-en.svg)

## What actually changes on a channel change?

A frequency identifies a carrier, TS_ID selects a transport, and SID selects a service within it. Two satellite services can require a different TS without changing frequency. Whether a running receiver can reuse its lock also depends on service settings and current state.

| Change | RF and FPGA | Client |
|---|---|---|
| Another service on the same TS | Current transport suffices | Select a different SID |
| Another TS on the same BS carrier | Keep RF lock, select the new TS_ID | Validate PAT/PMT and select SID |
| New frequency, same standard | Retune and resynchronize with the same demodulator | Subscribe to the new stream |
| S ↔ T | Quiesce, isolate, reconfigure the partition, retune | Verify a new session and transport |

These are signal-path requirements. A fresh API TUNE always means a fresh subscription, even at the same frequency.

## FPGA: what stays and what moves

The AD9361 produces complex samples. The [static shell](../../fpga/dfx-st-02/static/isdb_pynq.v) keeps the control registers, isolation, DDR interface and packet DMA in place. Dynamic Function eXchange (DFX) swaps the contents of a single partition.

- **[Satellite S](../../fpga/dfx-st-02/s/demod_top.v)** takes BS-IF at 40 MS/s through frequency correction, symbol recovery, TMCC, TC8PSK demodulation, Viterbi and Reed–Solomon (RS) decoding. Hardware selects the requested TS_ID. SYM1 provides bounded snapshots of received symbols for a constellation plot, separately from the programme stream.
- **[Terrestrial T](../../fpga/dfx-st-02/t/demod_top.v)** takes 8,126,983 samples/s. After OFDM synchronization and an 8K FFT, pilot carriers estimate the channel. Equalization and demapping turn symbols into soft bit decisions. The static [DDR time deinterleaver](../../fpga/dfx-st-02/static/st02_deint.sv) restores order and returns the decisions to [error correction](../../fpga/dfx-st-02/t/st02_fec.sv) inside the partition. Reversing energy dispersal here is distinct from conditional access.
- **[I/Q loop](../../fpga/dfx-st-02/loop/demod_top.v)** exercises the partition interface. It cannot produce a programme TS.

## Account for all 4,608 packets in a terrestrial frame

The tested Mode 3, GI 1/8 profile has 204 symbols in 231.336 ms. A different TMCC configuration stops this path. Table locations in the last column are observations from one capture.

| Input | Configuration | Slots per frame | Observed contents |
|---|---|---:|---|
| Layer A | One segment, QPSK 2/3, I=4 (K3) | 64 | OneSeg, SDT, NIT, TOT |
| Layer B | Twelve segments, 64QAM 3/4, I=2 (K2) | 2,592 | Main programmes and PAT |
| Vacant slots | PID 0x1FFF | 1,952 | Restored transport cadence |

The [multiplexer](../../fpga/dfx-st-02/static/st02_mux.sv) generates null packets only for unassigned slots. It does not conceal missing payload, rewrite PCR or filter services. The result is TS188, not a 204-byte broadcast transport stream (BTS).

```text
ST-01   (235 × 204 + 1) × 196 × 8 / 0.231336 s  ≈ 324.95 Mbit/s
ST-02             4,608 × 188 × 8 / 0.231336 s  ≈  29.96 Mbit/s
```

ST-01 sent soft decisions to the PC. Moving error correction into the FPGA leaves only the second stream on the network. Both estimates exclude network overhead.

## ARM/Linux: open the data connection first

The DDR ring holds 32,768 × 196 bytes (6.125 MiB). Each record is TS188 plus an eight-byte tag and sequence trailer. T also needs 16 MiB of scratch space. The [worker](../../software/st02-service/board/stworker.py) owns the devices; the [daemon](../../software/st02-service/daemon/receiver.cpp) serves TS188 over loopback. Windows uses an authenticated SSH relay.

1. Open control and data connections. Complete a STATUS exchange on each.
2. Send TUNE on control. Once it succeeds, send STREAM with the returned session number on the **already open data socket**. TS bytes begin immediately after the reply line.
3. Send STOP on control. Confirm idle, session zero, drained buffers and return to S. [Wire commands and failure handling](../../software/st02-service/README.md)

Opening the data connection after lock once filled the 4 MiB backlog: the board decoded 22,315 packets but the PC received zero bytes. With the connection ready in advance, the PC received 38,151,968 bytes. RF lock and successful delivery are separate checks.

## Windows: verify transport before playback

The [console](../../software/st02-windows/README.md) selects a saved channel and BonDriver delivers the stream to TVTest. Raw analysis preserves scrambled packets. Only the TVTest path replaces the CAT with an equal-length null packet; the paired player configuration disables contract updates. Reader presence cannot establish entitlement or successful playback.

Data services repeatedly transmit modules in a DSM-CC carousel. The viewer assembles these modules and renders supported static BML without executing broadcaster scripts or making return-channel requests. Complete module reception does not guarantee an interactive page will render.
