# Appendix · Closing timing at 80 MHz and reading the chip

[Overview](../../README.en.md) · [日本語](../ja/fpga.md) · [Install](install.md) · [Architecture](architecture.md) · [FPGA appendix](fpga.md)

**VERIFIED** · LibreSDR Rev.5, XC7Z020-CLG400-2, Vivado 2022.2. The original ST-02 implementation retained the routed S and I/Q loop shell and replaced the T child. A fresh run of the [public implementation flow](../../fpga/dfx-st-02/README.md) remains **PENDING**.

## A. A round trip cost more than one clock

At 80 MHz the clock period is 12.5 ns. The old T design sent control into the partition and returned ready to the static read pointer in the same cycle. Its longest path crossed the boundary twice and took **19.344 ns**, of which **17.998 ns was routing**. Faster arithmetic alone would not fix it.

![T at 80 MHz: data delay falls from 19.344 to 12.160 ns and reported slack becomes positive](../figures/timing.svg)

The [final boundary circuit](../../fpga/dfx-st-02/t/demod_top.v) registers reset and the return signals. If the consumer stalls, `spare` can hold one more item already in flight. The producer no longer has to hear about the stall in the same cycle. Without slowing the clock or relaxing timing exceptions, worst setup slack in the 80 MHz domain rose to **+186 ps**. The new worst path is a different path.

## B. The tightest path now uses a different clock

| ST-02 | WNS | WHS | 80 MHz WNS | LUT / 53,200 | BRAM36 / 140 | DSP / 220 | Routed nets |
|---|---:|---:|---:|---:|---:|---:|---:|
| S | +0.056 | +0.050 | +0.329 | 41,213 | 122 | 168 | 76,512 |
| I/Q loop | +0.014 | +0.052 | +0.014 | 17,918 | 37.5 | 28 | 37,750 |
| T | +0.056 | +0.052 | +0.186 | 40,790 | 123 | 92 | 71,717 |

WNS and WHS are worst setup and hold slack in ns. The whole-chip limiting setup path for both S and T is a static AD9361 DAC control path at 250 MHz. Logic takes 589 ps; three routing segments take 532 + 786 + 1,650 ps. Total data delay is 3.557 ns. Clock skew, uncertainty and setup time also enter the slack calculation, leaving **56 ps**, not simply the period minus data delay.

TNS and THS are zero in all three configurations. External delays are missing on 10 inputs and 16 outputs. These are post-route static timing results under the inherited constraints, not electrical sign-off or an SDF gate-delay simulation.

## C. Compare S and T in the same partition

![Final satellite placement on the left, terrestrial on the right](../figures/placement.svg)

[Open the local viewer](../explorer/index.html#en) · [Download standalone HTML](https://github.com/sdy623/LibreYuriTuner/releases/download/v0.2.0-rc.1/ST02-Explorer.html)

Select **ISDB-T → FFT**, then switch to **ISDB-S**. The shell outside the partition stays put. Both use the same 10,633-tile region; do not add the two resource totals. The upper left is the processing system. Colors show the largest group in each tile; filtering reveals all tiles containing that group. These are placements, not congestion estimates.

## D. Separate simulation from reception

- **Public tests**: rerun the [HP0 and shell fault tests](../../fpga/dfx-st-02/README.md) with synthetic inputs. The capture used below is not distributed.
- **Final T RTL cycle simulation**: 40,634,915 complex samples with simulated DDR stalls. Of 20 frames, four warmed up the pipeline. The next 16 × 4,608 = **73,728 packets** matched an independent Rust reference byte for byte. The ring wrapped twice. Of 77,296 total records, the final 3,568 were outside the complete-frame comparison.
- **Hardware to PC**: 38,151,968 bytes in one ten-second window, 29.966 Mbit/s over its last five seconds. The stream preserved 101,535 scrambled packets. STOP took 4.125 s round trip. The S partial write itself took 52.109 ms; it was only one part of stopping and restoring the receiver.

[Measurements and open checks as JSON](../evidence/st02.json)
