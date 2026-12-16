> **Archive · v0.1.x (ISDB-S only).** [ST-02 日本語](README.md) · [ST-02 English](README.en.md). Keep the Monitor-02 release set together.

# LibreYuriTuner

[简体中文](README.zh-CN.md) · [FPGA and simulation](fpga/README.md) · [Windows desktop adapter](software/windows-adapter/README.md) · [ReceiverLab](LibreYuriTuner/docs/README.md) · [Station Guide](LibreYuriTuner/station-guide/USAGE.md) · [Licenses](NOTICE)

**A first-generation ISDB-S receiver for LibreSDR Rev.5.** The Zynq-7020 programmable logic takes complex samples at 40 MS/s through automatic frequency correction, symbol recovery, TMCC, TC8PSK, Viterbi and outer FEC. It selects a transport by TS_ID and writes 188-byte packets to a DDR ring over HP0. The ARM service controls tuning and streams the complete multiplex. A desktop client selects a programme by SID.

![From BS-IF and I/Q through the programmable logic to transport packets](tools/isdbs-b2/service/LibreYuriTuner-PL-en.png)

[Diagram PDF](LibreYuriTuner/docs/LibreYuriTuner-PL-en.pdf) · [Editable draw.io](LibreYuriTuner/docs/LibreYuriTuner-PL-en.drawio)

**[Download ReceiverLab in English · v0.1.0-rc.1](https://github.com/sdy623/LibreYuriTuner/releases/download/v0.1.0-rc.1/ReceiverLab-en-v0.1.0-rc.1.zip)** — extract the whole ZIP, open `ReceiverLab-en.ipynb` and run all cells with Python 3.10+, NumPy and Jupyter. The default lesson needs no hardware, submodules or recordings.

**[v0.1.0-rc.2 · Monitor-02](MONITOR-02.md)** adds a matched Rev.5 boot pair, a separate armhf daemon, receiver-side symbol snapshots and an updated Windows adapter. Hardware boot and live reception with this combination are **pending**. Use the existing synthetic lab for an offline introduction.

## Choose a starting point

- **Explore the receiver without hardware.** Extract the entire ReceiverLab ZIP or build it below. Open the English or Chinese notebook in Jupyter. Section 0 compares BS 161 and CS110 161. A–E demonstrate discovery, selection and packet analysis. F decodes an original synthetic Japanese caption with FFmpeg and libaribcaption. For the [Windows playback bench](tools/isdbs-b2/service/MEDIA.md), provide your own authorized local content.
- **Simulate the hardware.** [Run the RTL tests and generate a tri-mux IQ vector](fpga/README.md). The frozen seven HDL files and 90 memories do not require Python HDL generation. Amaranth sources and a pinned regeneration path are included.
- **Build a network receiver client.** Run the Linux mock below. It does not need a radio, card, pre-recorded TS or elevated permissions. See [API v1](tools/isdbs-b2/service/README.md).
- **Use the Windows desktop adapter.** [Build the standalone launcher and console](software/windows-adapter/README.md) for a paired Yuri receiver. It reuses LibreYuriDTV's interface for scanning, saved channels and optional TVTest playback. Supply your own TVTest and authorized card software; neither is distributed here.
- **Connect hardware later.** Provide your own dish and LNB with a compatible BS-IF output. Use the actual oscillator and IF for your installation. The r5 base, operating system, matching handoff files and vendor tools are separate. This repository does not build a card image or install a service.

## Source and optional submodules

The checked-in RTL, memories, mock service and notebooks work without a recursive clone. For development, start with the exact release:

```sh
git clone --branch v0.1.0-rc.2 https://github.com/sdy623/LibreYuriTuner.git
cd LibreYuriTuner
# For the Rust IQ vector generator:
git submodule update --init -- vendor/isdb-rs
# For the optional platform and its pinned r5 HDL only:
git submodule update --init -- vendor/PYNQ-LibreSDR
git -C vendor/PYNQ-LibreSDR submodule update --init -- vendor/hdl
```

See [the pinned commits](LibreYuriTuner/dependencies.lock.json). The platform owns the OS and board HDL. The local frontend contains a START reset modification; do not replace it with the unmodified reference. GitHub source archives omit submodule contents. To regenerate the English kit, run `python -B tools/isdbs-b2/service/package_lab.py --english ReceiverLab-en-local.zip` with the packaging environment below.

## ReceiverLab and reference data

Use Python 3.12 with SQLite 3.49.1 for packaging: the reviewed database is rebuilt and checked byte for byte. Notebook runtime: Python 3.10+, NumPy and Jupyter. For headless verification use nbclient, nbconvert and a registered Python 3 kernel.

```sh
python -B LibreYuriTuner/station-guide/seed.py check
python -B tools/isdbs-b2/service/package_lab.py ReceiverLab.zip
python -B tools/isdbs-b2/service/check_lab.py --bilingual ReceiverLab.zip proof
python -B tools/isdbs-b2/service/package_lab.py --guide-only StationGuide.zip
```

The public reference contains **36 BS and 54 right-hand 110°CS services**, 21 carriers and 38 transports. Six secondary BS entries have historical evidence. A station is not a received signal; join by system, ONID, TS_ID and SID. Short-lived EIT listings stay separate from the long-lived reference. Clear private Notebook output before sharing.

## Build and test

Linux, C++17, Python 3.10+:

```sh
g++ -O2 -std=c++17 tools/isdbs-b2/service/receiver.cpp -o yuritunerd
python3 -B tools/isdbs-b2/service/check_demo.py ./yuritunerd
```

To leave a local mock running for ReceiverLab, start the following in a separate terminal. Set MODE to "mock" and PORT to 21520 in A. Choose 1049.480 MHz for the synthetic lesson. Stop the daemon with Ctrl+C.

```sh
./yuritunerd --mock "$PWD/tools/isdbs-b2/service/board/demo_worker.py" --stations "$PWD/LibreYuriTuner/station-guide/public/stations.tsv" --port 21520
```

Windows, VS 2022 x64, CMake 3.20+ and your own compatible BonDriver SDK headers including IBonDriver2.h:

```powershell
cmake -S LibreYuriTuner -B build -G "Visual Studio 17 2022" -A x64 -DBON_SDK=C:/path/to/headers
cmake --build build --config Release
```

The [BonDriver](tools/isdbs-b2/service/windows/driver.cpp) uses the service protocol, not the original UDP transport. The service binds loopback. Do not expose it directly on a public network.

## What has been verified

| Evidence | Result |
|---|---|
| rc.1 RTL, synthetic IQ | 3,155,070 samples → 1,920 packets. Three exact 640-packet suffixes after 128 acquisition packets per transport. |
| rc.1 RTL, private 100 ms recording | 4,000,000 samples → 2,688 packets. Each stream matched 896 Rust packets byte for byte after the same prefix. No post-prefix mismatch or DDR sequence gap. Startup counters include four ADC losses and one receiver restart. |
| Prior B2b-CFO-03 routing | Vivado 2022.2, 80 MHz receiver. Whole-board WNS +0.292 ns, WHS +0.059 ns, 45,492 LUTs, 39,267 FFs, 90 BRAM36 equivalents and 168 DSPs. [Counters and scope](fpga/validation.json). |
| Prior field milestone | 600 s of SID 151 with the earlier UDP player path, not the current daemon. |
| Current software | Native Linux demo, Windows x64 build, bilingual synthetic exercises. ARM/QEMU replay using local fixtures identified nine A/V services and a data-only SID 768. |

**Pending:** cold boot of the [routed Monitor-02 design](fpga/monitor-02.json), full external I/O and inherited CDC sign-off, continuous hardware playback with this daemon, and complete field caption decoding. The current caption exercise does not overlay subtitles on HLS. This preview targets the full-slot TC8PSK 2/3 configuration; it is not a universal ISDB receiver.

## Distribution

See [NOTICE](NOTICE), [source pins](LibreYuriTuner/dependencies.lock.json), [isdb-rs notices](fpga/NOTICE.isdb-rs) and [data attribution](LibreYuriTuner/station-guide/public/NOTICE.md). Keep component licenses with the source. Recordings and private listings are excluded. Boot artifacts are separate prerelease assets, not repository files.
