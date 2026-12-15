# Receiver Service / 接收服务

**Offline first** · Use the Linux commands in the [project README](../../../README.md). The unprivileged demo worker generates two multiplexes and three services. It does not import device bindings. Run the CLI in this directory or use the assembled Notebook package. The recording-based Windows/QEMU helpers additionally require private developer fixtures, not included here.

| API v1 | Ownership and units |
|---|---|
| OBSERVE | Read-only STATUS plus symbols and symbol_age_ms. Both null if unavailable. Do not poll on the STREAM socket. |
| STATUS / LIST | Read-only. LIST is the last successful discovery; not a lock indication. |
| SCAN | Explicit receiver IFs in Hz. Use the current response, not LIST, after failure. Packet and bad-tag counts cover the discovery window, not the final drain. Only the one-IF scan returns bounded EIT p/f. |
| TUNE | IF in Hz, TS_ID, SID. Choose a complete observed identity. Wait for the new session. |
| STREAM | Second connection, session-bound. Read complete 188-byte packets. The multiplex is not SID-filtered. |
| STOP | Finish the active session. Verify idle and drained before handing off. |

The daemon binds loopback. Do not expose this unauthenticated protocol externally. Hardware mode is exclusive; the [worker](board/worker.py) expects the matching static B2 HWH at the legacy deployed path and the PS bindings under [first-picture](../first-picture). Never launch it against a mismatched PL, or in parallel with a direct MMIO Notebook. The reference Python demo uses no hardware. The original live acceptance was not a test of this daemon.

The optional `--fast-switch` reuses a locked filtered run after RF, DMA and epoch readback. A change of TS_ID also updates the selector. Acquire fresh PAT/PMT and open a new session-bound stream in either case. STATUS.switch reports worker ACK, observed lock, first TS, PAT, PMT and first send in milliseconds since request, not player latency. `fpga.run` spans hot switches; `transport` covers the current selection. [Monitor-02](../../../MONITOR-02.md) is required for `--symbols`; do not enable it on earlier hardware.

**中文**：先看[主说明](../../../README.zh-CN.md)。B 格使用本次 SCAN，数据服务列出但不能选作电视；D 格只解析所选复用流的节目。源文件中的硬件后端保留已部署的旧路径约定，Yuri 系统、HWH 和读卡组件均需外供。切换控制端先停收并确认排空。

[Windows playback](MEDIA.md) · [Dish](DISH.md) · [Spectrum](SPECTRUM.md) · [Transport](TRANSPORT.md)
