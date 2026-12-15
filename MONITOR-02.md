# Monitor-02 · LibreYuriTuner v0.1.0-rc.2

**Experimental, offline-verified. No Monitor-02 board boot yet.** Target: LibreSDR Rev.5, xc7z020clg400-2, static B2 receiver, ISDB-S full-slot TC8PSK 2/3. [Prerelease downloads](https://github.com/sdy623/LibreYuriTuner/releases/tag/v0.1.0-rc.2).

| Asset suffix | Contents and intended use |
|---|---|
| Rev5-boot.zip | Matched BOOT.BIN and system.hwh. Hardware developers with an existing compatible B2 system only. |
| Rev5-fsbl.zip | Standalone fsbl.elf, generated PS7 initialization and notices. Not a boot image. |
| PS-armhf.tar.gz | Linux armhf yuritunerd, private worker, PS bindings and synthetic demo. No boot files, installer, service activation or credentials. |
| boot-sources.zip | Matching U-Boot and HDL sources, platform configuration, patches, DTS and build scripts. See the source tag for receiver RTL. |
| SHA256SUMS | Verify the downloaded archives before use. Keep the matching files together. |

## Compatibility and recovery

This is a **boot delta, not an SD image**. A stock Yuri installation is insufficient. It assumes the existing B2 static runtime, matching AD9361/DMA configuration, 1 GiB DDR map, 40 MS/s receive chain, corrected ZOCL FIT (zyxclmm_drm), PYNQ environment, and exclusive access. Check the boot archive's compatibility manifest against the existing B2c-SlotFix-01 installation before any upgrade. Stop on an unknown or mixed pair. The FIT, boot script, OS, credentials and device services are not replaced or supplied.

Keep an independently bootable fallback and backups of the complete previous BOOT.BIN, /opt/libreyuridtv/b2/system.hwh and service tree. Keep the boot file and matching HWH as a unit across a cold boot. Never hot-load this PL while IIO owns devices. If any boot or runtime check fails, restore the whole prior set offline. Confirm the actual running build and idle DMA before allowing receiver access. A matching HWH alone does not identify the running image. Do not try the new registers on older images.

## What changed

* The B2c slot/epoch fix precedes a passive tap after carrier correction and before soft decisions. The 80 MHz AXI domain freezes 1,024 accepted main-channel symbols without gating RX. A capture contains frame, position and signed 12-bit I/Q scaled by 1/1024. See [register logic](fpga/top-s/isdb_pynq.v) at 0x300–0x31c and [the tap](fpga/top-s/symbol_tap.sv).
* The [PS service](tools/isdbs-b2/service/README.md) keeps v1. Optional `--fast-switch` reuses a valid filtered run for the same carrier. A new session needs fresh target tables. A changed IF uses ordinary tuning. Only the paired Monitor-02 build can use `--symbols`; the worker reads 64 points per pass and drops incomplete or stale windows. Both options default off.
* Unpack the PS archive on a compatible Linux armhf host. In its root, `python3 -B service/check_demo.py ./service/yuritunerd` exercises generated services on loopback with no hardware, playback software or card. The old offline kit remains available on rc.1. For a trusted deployment the service and first-picture directories must remain siblings; the hardware worker requires the privileged isolated PYNQ environment. Do not expose the unauthenticated local socket.
* The [Windows source adapter](software/windows-adapter/README.md) adds a constellation, nearest-point MER/EVM estimates, transport/decoder counters and static data broadcasting. It never interprets BML as browser code. The dedicated viewer tap accepts clear selected data in memory. Use authorized clear samples for tests. No TVTest binaries, CAS modules, private recordings, channel cache or programme assets are shipped.

## Evidence

**VERIFIED:** [Vivado 2022.2](fpga/monitor-02.json) routed at 80 MHz with +0.056 ns whole-board setup and +0.051 ns hold. No new critical CDC entries vs. B2b; 134 inherited entries, 10 input and 16 output missing-delay constraints remain. In a bounded IQ replay, observation on/off matched all 256 TS records including sequence and tags. Three 1,024-point snapshots were read. Native Linux and ARM Cortex-A9 QEMU ran with mock inputs. Windows x64 and the reader were tested offline. These are not measurements of real-time performance.

**PENDING:** cold boot, actual reception and live Viewer/CAS integration, lock continuity, sustained throughput with observation enabled, first picture and first audio. No DFX or ISDB-S3 support is claimed.

## Reproduction and provenance

The existing B2 FSBL is reused, **not recompiled**. Debug sections were removed from the standalone ELF; the ARM load bytes and entry address match the FSBL partition. Generated ps7_init.c, .h and .tcl match the B2a XSA. The U-Boot load payload matches the [published Yuri rc.2 boot files](https://github.com/sdy623/PYNQ-LibreSDR/releases/tag/v0.1.0-rc.2). Bootgen read back all three partitions. Compared with B2c-SlotFix-01 only bytes [104256, 4149824) in the FPGA partition may differ. See [RTL generation and board build](fpga/README.md). Bootgen uses Zynq mode and the ordered inputs `[bootloader] fsbl.elf`, `system.bit`, `u-boot.elf`. Do not use another board's DDR initialization.

Source pins: [platform](https://github.com/sdy623/PYNQ-LibreSDR/tree/170d4c19b8dbc99a244d54b75bad7790942c894d), HDL c3ed3038d5b35158a2f0009c1538cdb7fe8a7014, U-Boot a09d2660433d3d1ade6a14a82b21a13c2bbb3821, [embeddedsw 2022.2](https://github.com/Xilinx/embeddedsw/tree/xilinx_v2022.2). The FSBL includes cryptographic software written by Eric Young (eay@cryptsoft.com). Retain the accompanying FSBL/BSP, isdb-rs, platform, HDL and U-Boot notices. Licenses remain component-specific. Build tools are not distributed.

**中文｜仅限 Rev.5 实验。** 此版将 B2c 槽位修正、SYM1、快速换台与 Windows 受限数据广播一并提供。BOOT.BIN 和 system.hwh 必须同版。独立 FSBL 不是启动镜像，PS 守护程序不在 BOOT.BIN 内。仅面向已有匹配 B2 静态环境和修正 ZOCL FIT 的设备；原版 Yuri 不能直接套用。先核对清单，保留旧版整套引导、元数据和服务，不能混装或在 IIO 使用中热换 PL。只做了离线验证，未验证新镜像冷启动和实收。
