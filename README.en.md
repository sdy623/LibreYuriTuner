# LibreYuriTuner

**Receive Japanese satellite and terrestrial TV with one LibreSDR.**

[日本語](README.md) · [Installation](docs/en/install.md) · [Architecture](docs/en/architecture.md) · [FPGA appendix](docs/en/fpga.md) · [Agent runbook](AGENT.md) · [v0.2.0-rc.1](https://github.com/sdy623/LibreYuriTuner/releases/tag/v0.2.0-rc.1)

ST-02 is an experimental receiver for the Zynq-7020 on LibreSDR Rev.5. Switch between ISDB-S and ISDB-T by replacing just the demodulator inside the FPGA. Either way, the PC receives **188-byte MPEG transport packets** and selects the service. One standard runs at a time.

![BS intermediate frequency or UHF enters the AD9361. The FPGA decodes the channel, ARM streams the multiplex, and Windows selects a service.](docs/figures/receiver-en.svg)

## What would you like to try?

| Goal | Start here | Requirements |
|---|---|---|
| Look inside the FPGA | [Download the chip explorer](https://github.com/sdy623/LibreYuriTuner/releases/download/v0.2.0-rc.1/ST02-Explorer.html) and open it locally | A desktop browser, offline |
| Run the receiver service | [Tune and stop a synthetic multiplex](docs/en/install.md) | Linux or WSL, G++, Python 3.10+ |
| Test the logic | [HDL and simulation](fpga/dfx-st-02/README.md) | Verilator 5.020, no Vivado needed |
| Build the Windows app | [Console, BonDriver and TVTest](software/st02-windows/README.md) | Windows x64 development tools; bring your own player |

**This is a source release.** Real hardware needs a matched boot set. There is no ST-02 SD image or BOOT.BIN here. A partial image cannot upgrade a Monitor-02 board.

## Why decode both terrestrial layers?

In one capture, layer B held the programme association table (PAT), while layer A carried the service names in the service description table (SDT). A B-only receiver could find the video but miss the station name. ST-02 **decodes both layers in hardware and puts their packets back into transmission order**. This keeps every service while reducing the calculated link budget from about 325 Mbit/s for soft decisions to 30 Mbit/s for packets. [See the packet arithmetic →](docs/en/architecture.md)

## What ran on hardware?

**VERIFIED · One 10-second terrestrial window at 557.154590 MHz.** After switching from S to T, a Windows parser received **202,936 packets across 36 PIDs**, with zero continuity errors and zero transport error indicators. The data service delivered all 12 announced modules and one static BML page. On stop, the receiver drained its buffers and returned to S.

| Standard | Scope |
|---|---|
| ISDB-S | First-generation BS, full-slot TC8PSK 2/3. Hardware selection by TS_ID |
| ISDB-T | Mode 3, GI 1/8. A: one QPSK 2/3 segment. B: twelve 64QAM 3/4 segments |
| ISDB-S3 / 4K | Out of scope |

**PENDING** · Live TVTest picture and sound, extended reception, additional TMCC profiles and a new multi-carrier S test. The hardware run used no card. [Measurement summary, JSON](docs/evidence/st02.json)

## Follow the source

[FPGA synchronization and error correction](fpga/dfx-st-02/README.md) → [ARM/Linux tuning and transport](software/st02-service/README.md) → [Windows service selection and data broadcasting](software/st02-windows/README.md). The appendix shows [how the 80 MHz timing failure was fixed](docs/en/fpga.md), alongside the actual placements.

**Earlier versions** · [v0.1.x instructions](README.v0.1.md) · [Monitor-02](MONITOR-02.md) · [ReceiverLab](LibreYuriTuner/docs/README.md) · [Station data](LibreYuriTuner/station-guide/USAGE.md) · [Licenses and attribution](NOTICE)
