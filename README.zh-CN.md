> **以下为 v0.1.x 卫星版历史指南。** 新一代 ST-02 地面波与卫星双制式：[日文](README.md) · [English](README.en.md) · [离线部署流程](AGENT.md)。请勿跨代混装。

# LibreYuriTuner · 第一代 ISDB-S 接收机

[English / 构建命令](README.v0.1.md#build-and-test) · [Windows 软件适配](software/windows-adapter/README.md) · [查询说明](LibreYuriTuner/station-guide/USAGE.md) · [来源与许可](LibreYuriTuner/station-guide/public/NOTICE.md) · [本地播放](tools/isdbs-b2/service/MEDIA.md)

本项目针对 LibreSDR Rev.5、Zynq-7020 和第一代 ISDB-S 满槽 TC8PSK 2/3。自备天线和 LNB，接入兼容的 BS-IF。PL 以 40 MS/s 接收 IQ，完成自动粗频偏校正、符号同步、TMCC、主信道解调与纠错，按 TS_ID 硬件选流，经 HP0 写入 DDR。ARM 管理调谐与网络传输，客户端在整路 TS 中按 SID 选节目。系统基座、启动文件和硬件交付件另备。

![可编程逻辑接收链](tools/isdbs-b2/service/LibreYuriTuner-PL-en.png)

**[下载英文 ReceiverLab · v0.1.0-rc.1](https://github.com/sdy623/LibreYuriTuner/releases/download/v0.1.0-rc.1/ReceiverLab-en-v0.1.0-rc.1.zip)**。完整解压后打开 `ReceiverLab-en.ipynb`，默认离线实验无需硬件或子模块。

[按需获取基础模块](README.v0.1.md#source-and-optional-submodules)：生成合成 IQ 用 `vendor/isdb-rs`，系统基座用 `vendor/PYNQ-LibreSDR`，r5 HDL 使用其嵌套的 `vendor/hdl`。GitHub 源码压缩包不含子模块内容。保留本项目带 START 复位修订的定点前端。

**[v0.1.0-rc.2 · Monitor-02](MONITOR-02.md)** 加入 B2c 槽位修正、同频快切和软判决前 1024 点观测。Windows 可看星座图、MER/EVM、计数与受限 BML。启动包内 BOOT.BIN 与 system.hwh 必须配对；独立 FSBL 不能代替启动镜像，armhf 守护程序在 Linux 中运行。仅供已有 B2 静态驱动和修正 ZOCL FIT 的 Rev.5 系统，不是通用整卡更新。整板时序及离线回放已验，冷启动、实时图和首帧仍待实板验证。

## 从仿真到接收

- [FPGA 复现](fpga/README.md)：先运行 `python -B fpga/check.py`，再运行 `bash fpga/simulate.sh "$PWD/sim"`。可使用自生成的三路测试向量从 IQ 一直验到模拟 DDR。生成器需固定的 isdb-rs 源与 Rust 工具链；直接仿真随附的 7 份 RTL 和 90 份存储器文件不需要重新生成 HDL。
- [Linux 模拟接收、Windows BonDriver 与课本打包](README.v0.1.md#build-and-test)：先用 check_demo.py 验证模拟扫台、EIT、选流和停收排空。模拟输入是合成数据，不含真实节目。Windows 编译需另备 BonDriver SDK。服务只绑定回环，保持控制端独占。
- [Windows 控制台](software/windows-adapter/README.md)：在已配对的 Yuri 上使用原 LibreYuriDTV 界面扫台、保存频道、选台。构建后的入口为 `LibreYuriTuner.exe`；需要播放时请另备 TVTest 与合法的本机读卡软件。
- [rc.1 历史验证数据](fpga/validation.json)：合成 IQ 输出 1,920 包，100 ms 私有实录输出 2,688 包。每路分别比输入或 Rust 少 128 个启动包，余下各 640、896 包逐字节一致。启动阶段有 4 个 ADC 丢样计数和 1 次重启，不称全程零丢样。
- **VERIFIED｜历史硬件**：B2b-CFO-03 使用 Vivado 2022.2，80 MHz，整板 WNS +0.292 ns，WHS +0.059 ns。此前 600 秒直播走旧 UDP 通路。新版 ARM/QEMU 回放识别 9 个音视频服务和 1 个数据服务。**PENDING**：Monitor-02 实板启动、外部时序与继承 CDC 告警、现服务持续实收、实录字幕。
- [许可边界](NOTICE)：原集成代码、上游前端、台表数据和播放器分开署名。不要把私人 EPG、TS、IQ、密钥或启动产物放进公开仓库。

## ReceiverLab 与频道参考表

完整解压 ReceiverLab，使用 Python 3.10+、NumPy 和 Jupyter 打开 `ReceiverLab-zh.ipynb` 或英文版。第 0 节比较 BS 161（BS-TBS，4 / 0x4011，1049.480 MHz）与 CS110 161（QVC，7 / 0x7160，2013 MHz）。两个筛选值设为 `None` 查看全部。可选填自己可信的 `epg.db` 路径和来源，查询录制时的当前与下一档，分享前清空输出。A–E 默认用合成数据。实收 BS 需自备天线与 LNB，确认接收端 IF。

**长期台表和短期节目缓存分开。** 2026-12-12-bs 有 36 个 BS、54 个右旋 110°CS 服务，覆盖 38 路传输流、21 个载波。6 个 BS 副频道绑定使用历史资料。保持来源及许可完整；公开包不含私人节目、媒体、NHK 可选数据或读卡软件。仅按制式、ONID、TSID、SID 四项完整匹配补缺失台名，已有名称优先，不凭参考表增加搜台结果。

独立包的 `StationGuide/public/stations.tsv` 可供原 Receiver Service API v1 的 `--stations` 选项使用，仅含卫星数据，不能覆盖原地面波与卫星合并表。硬件基线为 B2b-CFO-03，本包不自动部署。按英文说明在本目录用 Python 3.12、SQLite 3.49.1 和 Jupyter 重建到新目标；输入改变、公开目录混入文件或数据库字节不一致均拒绝打包。
