# LibreYuriTuner · I/Q 观察台 / IQ scope

**先找一条线。** 运行以下代码；在瀑布图找出 +5 MHz 的固定竖线和 −14 → −3 MHz 的斜线。
**Start with one tone.** Find the vertical line at +5 MHz and the rising sweep from −14 to −3 MHz. This is generated data, not a TV carrier.

```python
from yurituner import spectrum

iq = spectrum.demo()
view = iq.analyze(nfft=1024, window="hann")
view.panel(lang="zh")          # "en" for English; last line in a Jupyter cell
```

**只反转 Q / Reverse Q only.** 预测哪一条线会移动，再运行。I 不变，复平面旋转方向反转，两条线都关于 0 Hz 镜像。
Both components mirror around zero: the in-phase samples stay fixed, but the direction of rotation changes.

```python
mirror = spectrum.from_iq(iq.samples.conj(), iq.sample_rate_hz, iq.center_hz)
mirror.analyze().panel(lang="en")
```

## 用自己的录样 / Bring a recording

只读同名的 `.sigmf-data`、`.sigmf-meta`。单通道、单次采集、首样本 0、无头部的 `ci16_le`，按小端有符号 I、Q 各 16 位读取。必须有采样率和中心频率。`start` 和 `count` 按**复样本对**计；请求超过文件末尾、长度不符或不支持的布局会报错。
Use a matching, headerless, single-capture, single-channel `ci16_le` pair with sample rate and center frequency. Offsets and lengths are **complex pairs**, not bytes. Each window must fit in the file.

```python
from pathlib import Path
from IPython.display import display

path = Path("input.sigmf-data")  # your local file, next to input.sigmf-meta
iq = spectrum.load(path, start=0, count=32_768)
display(iq.analyze().panel(lang="zh"))
for block in spectrum.blocks(path, count=32_768, limit=3):
    a = block.analyze()
    print(block.start, a.rms_dbfs, a.peak_offset_hz)
```

同一块改用 2048 点 FFT，格距减半，独立平均段数也减半。把 `window` 改成 `"rect"` 比较谱泄漏。
Try a 2048-point FFT on the same block. The spacing halves, but so does the number of non-overlapping averages. Compare leakage with `window="rect"`.

## 跟随既有数据源 / Observe an existing producer

`frames` 只复制已有生产者交来的有限个复数向量。下例模拟一块循环缓冲的两个视图，不是实机。真实生产者须自行限制每次读取的等待时间、处理超时和释放资源。图形只用于抽看快照，不能放在每秒 4,000 万样本的主接收路径上。
`frames` consumes a bounded number of complex arrays. This example uses local arrays, not live RF. A real producer owns read deadlines, cleanup, and decimation of updates. Never back-pressure the 40 MS/s receiver with plotting.

```python
source = (iq.samples, iq.samples.conj())  # normalized I + 1j*Q
out = display(display_id=True)
for block in spectrum.frames(source, iq.sample_rate_hz, iq.center_hz, limit=2):
    out.update(block.analyze().panel(lang="en"))
```

**所有权 / Ownership.** Receiver Service 的 `STREAM` 是 188 字节 TS，不是 IQ；别用 TS 画射频频谱。本模块不导入 PYNQ、不启用 IIO、不开 DMA、不调频。服务运行时用已有文件或独立生产者快照。未来若另获授权录样，先停止服务及所有板端接收，确认排空、解绑和独占；参考源工程 `tools/isdbs-b2/yuri-runtime/capture_raw_iq_1s.py` 的板卡、内存、IIO、DMA 空闲与射频恢复检查。该入口会调频，不由本模块或 Notebook 启动。
Receiver Service streams 188-byte TS packets, not raw IQ. This module never opens a radio. Use saved files while the service owns the receiver. Any new capture needs separate authorization, exclusive ownership, and the original capture checks.

## 读数 / Measurement contract

- **电平 / Level** — `samples` is normalized complex64, divided by `isdb:full_scale` (2048 on the recorded Yuri stream, 32768 when the field is absent). `from_iq` and `frames` expect normalized complex arrays unless given `full_scale=`. `rms_dbfs = 10 log10(mean(I² + Q²))`. 未校准时 dBFS 不能换成 dBm 或场强。No RF power or field strength without calibration.
- **谱 / PSD** — `freq_hz` is signed offset from `center_hz`. `waterfall` is oldest first; each row is `|FFT(xw)|² / (Fs × Σw²)` after centering. `psd` averages those rows in linear FS²/Hz. Symmetric Hann by default, no DC removal, overlap, padding or tail trimming. `bin_hz = Fs/N`; `enbw_hz = Fs × Σw² / (Σw)²`. 最强谱线不代表 ISDB-S 的载波频偏。A broad signal’s strongest bin is not CFO.
- **边界 / Limits** — 1–262,144 samples per input; power-of-two FFT lengths 64–8192 dividing the block; 1–1024 windows per iterator. 波形显示前 49 对；大图按分组峰值压缩，仅影响显示。Time trace: first 49 pairs. The chart uses peak pooling and an automatic dB range; numerical arrays remain full-resolution. Silence has no peak.

## VERIFIED · 离线 / Offline

在工作区根目录执行 / From the workspace root:

```shell
python -B -m unittest discover -s tools/isdbs-b2/service -p test_spectrum.py -v
```

实录 / Real file: `analysis/isdbs-b2/field-if-1049480-1s-20261212-000500/input.sigmf-data`, 40 MS/s, center **1049.479998 MHz**, first three 32,768-pair blocks. Hann 1024, 39.0625 kHz spacing. Relative error against the original `tuner/signal_lab.py:psd` below 1e−14 in those windows.

| Start / 起点 | RMS (dBFS) | Peak offset / 最强格 (MHz) |
|---:|---:|---:|
| 0 | −10.536 | +8.5546875 |
| 32768 | −10.552 | +8.6328125 |
| 65536 | −10.548 | −0.4687500 |

For a public input, first generate the [synthetic IQ example](../../../fpga/README.md). From this source root:

```python
import sys
sys.path.insert(0, "tools/isdbs-b2/service")
from yurituner import spectrum
for iq in spectrum.blocks("vectors/input.sigmf-data", limit=3):
    print(iq.start, iq.analyze().peak_offset_hz)
```

The reference recording is private. These checks do not establish ADC continuity.
