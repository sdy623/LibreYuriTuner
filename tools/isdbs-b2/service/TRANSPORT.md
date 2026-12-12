# LibreYuriTuner · 从包到播放 / From packets to playback

先回答三个问题：收到的 TS 是否连续？指定 SID 的音视频还带加扰标志吗？本地播放器实际记录了什么？这三项证据来自不同位置。  
Check the input stream, the selected service’s A/V flags, then the player's measurements. Each answers a different question.

## 1 · 离线第一格 / First offline cell

```python
from yurituner.transport import Transport, analyze, compare, panel, demo

display(panel(demo(), lang="zh"))    # lang="en" for English
```

**VERIFIED · 历史实录 / Archived capture.** `demo()` 只有已存档计数和播放器指标，不含节目、卡数据或解扰逻辑。它不联网，不调频，也不代表当前 RF。  
The portable example contains counters only. It neither opens a tuner nor measures the current signal.

- SID 151，TS_ID `0x4010`，1049.480 MHz。筛选节目之后共 314,656 包，首末 PCR 相距 29.967915 s，约 15.768 Mb/s。原复用流和单节目导出的码率不同。
- 包头非零加扰标志：音视频 289,684 → 0，整份文件 312,991 → 0。输入 CC 跳变、TEI、重复均为 0。
- mpv 报告解码丢帧 0、音画偏差峰值 2.973 ms。独立 FFmpeg 检查仍出现音视频告警；mpv 记录的是退出，不是自动到达文件尾。没有单独的处理耗时，不能推算卡速率。
- The SI-filtered file is **15.768 Mb/s**, not the full **17.39 Mb/s** multiplex. The selected A/V flags fell from **289,684 to 0**, but a separate FFmpeg decode still reported video and audio warnings. Neither PCR duration nor player runtime measures CA processing time.

## 2 · 读取实时批次 / Measure a bounded stream

在已经选好 SID 151 的 `with Tuner() as tv:` 内运行以下代码。每个批次须为对齐的 188 B 包，输入同一次选台的连续数据，不要跳读。每次切台都新建分析器。  
Use this inside an existing tuned session. Start a new analyzer after each tune. No second client or board access is required.

```python
meter = Transport(sid=151)
for block in tv.batches(17_536, batch_size=2_048):
    meter.feed(block)
report = meter.report()
display(panel(report, lang="en"))
print(report["programs"], report["pcr_pid"], report["psi_errors"])
```

`report["packets"]`、`cc`、`tei`、`duplicates`、`encrypted` 指整个输入，`av_packets` 和 `av_encrypted` 只计由 PAT/PMT 识别的目标 SID 音视频。看 `report["pids"]` 区分视频、音频、数据及其他 PID。共用 PID 只按物理包统计。  
Overall counts cover the supplied TS, not the whole RF channel. A/V totals are scoped to the SID. A missing service or missing PMT gives no A/V verdict. Check `programs` and collect more contiguous packets if needed.

- 码率以所选服务首末 PCR 之间的 188 B 包间隔数计算，PID 码率按全样本包数占比估算。时钟回绕正常展开；不足两个有效 PCR、时钟断点或单步超过 1 s 时不估算。  
  PCR rate uses the distance between the first and last PCR packets. Per-PID rates approximate each PID’s share. Clock breaks suppress rate estimates.
- CC 只在载荷包递增；适配字段单独成包时保持。重复包、TEI 分开计数，声明的断点重置该 PID。CC 为零不能证明网络全程无丢包。  
  CC gaps, exact duplicates and TEI are distinct. Check receiver FIFO and network counters separately.
- 每包解析用标准库，复用原有 CRC 校验 `psi.py`。套件需随包带 `yurituner/_psi.py`。  
  Uses the existing CRC-checked parser. Keep the analysis out of the critical receive loop for long sessions until PS throughput is measured.

## 3 · 本地配对 / Compare local files

只在存有原始文件及获授权处理副本的电脑上运行。文件路径也可换成内存中的 TS 字节。  
Run locally where both files already exist. No upload, key material or card access is needed.

```python
raw = "sid-151.ts"
processed = "sid-151.b25.ts"
display(panel(analyze(raw, sid=151), lang="zh"))
pair = compare(raw, processed, sid=151)
display(panel(pair, lang="en"))
```

如果实际测了完整外部处理步骤的墙钟秒数，传入 `elapsed_s=measured_seconds`。若有此项目的单次 mpv 遥测文件，额外传入 `playback_log="playback.json"`；文件名与视频、音频 PID 必须对应。  
Use a measured external processing interval for `elapsed_s`. `throughput_mbps` is input bits per elapsed second, `media_speed` is PCR time divided by elapsed time. Neither is the runtime of this analyzer. The optional playback log must identify the matching output filename and both selected A/V PIDs.

| status | 怎么读 / Interpretation |
| --- | --- |
| `unpaired` / `unknown` | 缺少输出或有效 PSI、A/V、连续 PCR，不能比较。No valid pair or insufficient evidence. |
| `mismatch` | 数量、包顺序对应的头部、适配字段或原本明文的包不一致。Stop; do not compare a remux, trim or another capture. |
| `no_encrypted_av` | 输入 A/V 无加扰标志。No input A/V flags to evaluate. |
| `residual` | 仍有 A/V 包带标志。Inspect the output PIDs; do not infer a card fault. |
| `flag_only` | 至少一个 A/V 包只改了标志。Flags changed without a payload change. |
| `clear_flags` | A/V 标志清零且对应载荷变化。Inspect all other PIDs and verify decoding separately. |

`matched` 仅表示包结构对齐，并非内容正确性证明。文件路径错误、包不完整、服务映射中途变化会报错；不要以补零或跳包规避。  
Structural matching cannot prove decoded content. Invalid input, lost alignment or a changed TS_ID/service map requires a new, correctly bounded capture.

## 4 · 复核 / Reproduce

在工作区根目录运行 / From the workspace root:

```sh
python -X utf8 -B tools/isdbs-b2/service/test_transport.py -v
```

**VERIFIED · 离线 / Offline.** 8 个合成边界测试和 2 个存档回归通过。无私有录制时存档测试自动跳过。  
The two private archive tests are skipped when recordings are absent. Their sources, relative to `analysis/isdbs-b2/yuri-b2b-cfo-online-01/`:

- `long151-39e56df3/`: `sid-151.ts`, `sid-151.b25.ts`, `b25.json`, `playback.json`, `decode-tail.json`. Paired report checked against every field in the portable example.
- `live-4d2bff11f4f7/windows-ts-2a4a9347/`: `ts-4010.ts` through `ts-4012.ts` and corresponding `.b25.ts` copies. Each 17,536 packets, ~17.390 Mb/s; input flags 15,804 / 14,436 / 11,704, output all zero. These are short captures, not the ten-minute TVTest run.

**PENDING · 实时 / Live.** 此轮没有在 Cortex-A9 实测分析吞吐、重新跑卡或进行实板直播验收。No new PS, card or live reception run.
