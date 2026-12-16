# B2c-Monitor-02 | IQ to a transport stream

The seven-file [synthesis list](top-s/sources.f) and 90 memory initializers are sufficient for RTL simulation. The radio is **first-generation ISDB-S**, tested with a full 48-slot TC8PSK 2/3 profile. It is not ISDB-S3, DVB-S2 or ISDB-T. All commands below start from the repository root. Use new output directories.

## 1. Run the FPGA tests

Linux, Python 3.10+, Verilator 5.020, GNU Make and a C++17 compiler. On systems with a custom Verilator installation set VERILATOR to its executable and VERILATOR_ROOT to its support directory.

```sh
python3 -B fpga/check.py
bash fpga/simulate.sh "$PWD/sim"
```

The script tests packet boundaries, stalls and aborts in the FIFO, then independent AW/W, 4 KiB splits, errors, ring wrap and drain in the DMA. It compiles the complete [bridge](tests/bridge.cpp) with **IS_S=1, STREAM_VERSION=2, ENABLE_AUTO_CFO=1** and checks the AXI ID, input rate and record capacity. Bare module defaults leave the CFO survey off. The bridge models two clocks and AXI backpressure, not physical time or timing closure.

## 2. Make the inputs yourself

Use a disposable, separate source copy of [isdb-rs at 5ddbf99](https://github.com/a1678991/isdb-rs/tree/5ddbf99d1a5a191f7631b427b653cdbf2fb2f23c) and its locked Rust toolchain. The commands below use the [pinned submodule](../README.v0.1.md#source-and-optional-submodules). No transmitter device, broadcast video or recording is used.

```sh
# With the [optional] vendor/isdb-rs submodule initialized, copy its pinned tree
# to a new directory so the example does not modify the submodule.
ISDB_RS="$(mktemp -d)"
git -C vendor/isdb-rs archive HEAD | tar -x -C "$ISDB_RS"
example="$ISDB_RS/crates/isdbs-phy/examples/bs1_sample.rs"
test ! -e "$example" && cp fpga/tests/bs1_sample.rs "$example" || exit 1
cargo build --manifest-path "$ISDB_RS/Cargo.toml" --locked --release --target-dir "$PWD/rust-target" -p isdbs-phy --example bs1_sample
python3 -B fpga/tests/vector.py rust-target/release/examples/bs1_sample vectors
python3 -B fpga/replay.py vectors/input.sigmf-data run sim
python3 -B fpga/tests/compare.py vectors run
```

The generator feeds three synthetic TS_IDs (0x4010–12), each with 16 slots. The IF is complex baseband, +5,800 Hz offset, 40 MS/s, signed little-endian int16 I then Q. The 3,155,070-sample case includes a preamble. Compare the complete suffix of each stream, **640 packets after 128 acquisition packets**. A later gap or a missing tail is a failure. The rc.1 lab used its previously compiled Rust example; the source matches the one here. The external Cargo build is not vendored. On Windows use the .exe example to generate files and Linux to run the Verilator model.

For private IQ, replay accepts an aligned .sigmf-data and adjacent .sigmf-meta of the same format and rate. The capture stays local. Records on disk use little-endian uint32 sequence, uint32 tag, then 188 bytes. The hardware ring instead writes 188 bytes, tag, sequence. The synthetic compare script is specific to the example, not arbitrary services.

## 3. Follow or regenerate the datapath

| Stage | Starting points |
|---|---|
| Survey, NCO, crossing | [CFO](top-s/b2_coarse_cfo.sv), [CDC](../tools/isdbs-lab/adc_cdc.py), [radio wrapper](../tools/isdbs-lab/radio.py) |
| Matched filtering, timing and AGC | [fixed frontend](reference/isdb_fpga/frontend.py), [feedback specialization](../tools/isdbs-lab/compact/fast_front.py), [parameters](../analysis/isdbs-iqtap/nominal.json) |
| Acquisition and tracking | [air](../tools/isdbs-lab/air.py), [alignment](../tools/isdbs-lab/compact/align.py), [pilot-assisted carrier](../tools/isdbs-lab/compact/carrier.py) |
| Control and FEC | [TMCC](../tools/isdbs-lab/header.py), [slot epoch](../tools/isdbs-lab/air_epoch.py), [metrics](../tools/isdbs-lab/compact/fast_metric.py), [Viterbi](../tools/isdbs-lab/viterbi.py), [outer](../tools/isdbs-lab/outer.py), [RS](../tools/isdbs-lab/rs.py) |
| Packet delivery | [TS interface](../tools/isdbs-lab/ts_axis.py), [selection](top-s/isdb_pynq.v), [FIFO](top-s/ts_fifo.v), [HP0 writer](top-s/ts_dma.v) |

Optional regeneration, tested on Windows with Python 3.12 and [pinned tools](requirements.txt). Run in a fresh copy. PYTHONHASHSEED fixes clock-domain port ordering. Input paths in the generated src attributes vary by host. The check lifts the monitor ports into a temporary copy using monitor.py, masks only those attributes and compares the remaining RTL and every memory file.

```powershell
python -m pip install -r fpga/requirements.txt
$env:PYTHONHASHSEED='0'
python -B tools/isdbs-lab/compact/build.py --radio --trial stable
python -B fpga/check.py analysis/isdbs-next/stable/radio
```

## 4. Optional Rev.5 integration

Provide an independently prepared **r5** HDL tree with generated project includes and the board constraints used by Yuri, not another board’s XSA. The board sources are under `vendor/PYNQ-LibreSDR/vendor/hdl`; prepare the generated includes in a separate build directory. See [pins](../LibreYuriTuner/dependencies.lock.json). The gitlink alone does not supply the generated board project. The staging script copies only the required r5 HDL into a fresh directory. With Vivado/Vitis 2022.2 and ADI prerequisites configured on Linux:

```sh
python3 -B fpga/stage_r5.py /path/to/prepared/r5/hdl ../r5-test
bash fpga/implement.sh ../r5-test
```

[Attach](attach.tcl) checks the target and inserts the ADC tap, GP0 register window at 0x43C00000 and 80 MHz clock. [Injection](inject.tcl) enables CFO and HP0. Inspect [CDC constraints](cdc.tcl), post-route timing, RAM initialization, DRC and the generated XSA before any hardware use. Preserve existing IIO DMA ownership. No auto-install or live PL replacement. See the [Monitor-02 routed results](monitor-02.json) and [boot pairing](../MONITOR-02.md). The historical validation.json describes rc.1 only.
