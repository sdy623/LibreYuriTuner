# LibreYuriTuner | ISDB-S in programmable logic

**Start with `ReceiverLab-en.ipynb`.** Extract the whole English lab package. In a Python 3.10+ Jupyter kernel with NumPy installed, choose **Restart Kernel and Run All Cells**. Keep the PNG and the `yurituner` directory beside the notebook. No radio, recordings or service connection is needed for the default exercises.

[Open the architecture drawing (PDF)](LibreYuriTuner-PL-en.pdf) · [Edit it in diagrams.net](LibreYuriTuner-PL-en.drawio)

## Look up a station without a receiver

Keep the entire `StationGuide` folder beside the notebook. Run section 0 to compare BS 161 with CS110 161. They have the same service number but different ONIDs, transport IDs and IFs. Set both filters to `None` for the full reference. Only results from the current discovery appear in B. The reference contains no programme schedules.

## Receive a channel

Run A–E in order. A sets the BS-IF. B searches only that IF. C chooses a programme locally. D tunes the selected multiplex, displays reception counters and stops. E identifies the audio and video PIDs. Try changing row 0 to row 1 and then row 2. Note which change requires a different TS_ID.

In offline mode, the notebook parses the programme tables of two synthetic multiplexes. The three Demo names are examples. To observe an existing live session, choose `monitor` in A and run B. For exclusive hardware use, check the IF, choose `b2`, set `CONFIRM_RF = True` and run one cell at a time. D receives ten seconds by default, finishing at a batch boundary. Its optional output is a new file on the kernel host, not a download to the browser.

## Follow one packet

1. **Recover the carrier.** Change the sign of the offset in section 01. Look for the peak in the eighth-power spectrum. Compare the residual with the 152.588 Hz carrier bin spacing.
2. **Decode a symbol.** Trace a TC8PSK survivor in section 02. Use the wrong row of signs and see which bit changes. The FPGA stores all four signs with the 64 decisions for that step.
3. **Find the packet.** Follow the green TMCC path to the slot map and the blue payload path through RS(204,188). They meet at the packet tag. Hardware selects a multiplex by TS_ID before the DDR write. A client selects a programme by service ID later.
4. **Locate a loss.** Decode a 196-byte ring record. Compare the expected gaps after filtering with the continuity error from removing one packet of the selected transport stream.

## Input for a physical receiver

Supply your **own satellite dish and compatible low-noise block downconverter (LNB)**. The RF input expected by LibreSDR is **BS-IF**, the LNB’s intermediate-frequency output. The notebook does not power the LNB. Use the LO specified for your own LNB. The example uses low-side conversion: 11,727.480 MHz − 10,678.000 MHz = 1,049.480 MHz. This is an example carrier, not a fixed channel.

This lab covers **B2b-CFO-03 on LibreSDR Rev.5**, first-generation ISDB-S with 48 active TC8PSK 2/3 slots. The FPGA runs the demodulator and both error-correction paths. ARM software controls the radio and transports the packets. Sections 03–06 cover optional status, stream analysis and dish alignment. A live session requires a separately configured receiver and a running `yuritunerd` service. Use `monitor` first. Only `b2` with explicit RF confirmation requests a live tune.

## What the evidence means

- **Exercises:** idealized floating-point acquisition, a single survivor step, synthetic records and a transport continuity test. The notebook does not run HDL simulation or program a board.
- **Archived RTL replay:** one second of captured, uncorrected I/Q at 40 MS/s. After startup, all 33,792 returned packets matched the Rust reference. Rust had 128 additional leading packets per TS_ID. The four ADC loss counts occurred at acquisition handover. The DDR writes in that comparison were simulated.
- **Implementation:** resource figures in the diagram are for the entire routed XC7Z020-2 design (Vivado 2022.2), not incremental demodulator cost. Timing slack covers constrained paths, not a measurement of the external analog interface.

This package contains the lab, its Python dependencies from the project and the diagrams. It contains no broadcast captures, receiver firmware or FPGA build. The source guide at the end of the notebook lists the hardware modules by filename.
