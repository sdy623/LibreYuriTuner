# ReceiverLab · Windows Media Bridge

**Watch a recording without a tuner.** Use a 64-bit Windows kernel with Python 3.10+, Notebook, NumPy, and FFmpeg with libx264 / AAC on PATH. Open the notebook from the extracted ReceiverLab folder on localhost. Run **M1 → M2**, not Run All. In M1 set `INPUT = "file"`, `FILE = r"C:\captures\clear.ts"` and the correct SID. M2 starts a private loopback player. Click its speaker to unmute. M3 reads a fresh PID snapshot without opening a second stream. M4 stops input and removes the temporary HLS window. Run M4 before closing the tab or changing the source. A paused video does not stop reception.

**实体卡**：只用自己的卡和有权收看的节目。关闭其他占卡的应用，插入卡。使用原始 TS 时设置 `INPUT = "card"` 和对应的文件路径，使用明流时选择 `"file"`。本机启动器提供这两份 SID 151 文件的路径，不需要手填。运行 M1、M2，M3 可以反复取样，M4 结束。不要直接「全部运行」，后面的停止格会关闭播放器。运行前也可以从 Windows 终端使用下列命令。

```powershell
# Run from the extracted folder. Replace paths with your own.
$env:YURITUNER_CA_LIBRARY = 'C:\trusted\libarib25.dll'
python -m yurituner.media C:\captures\raw.ts --sid 151 --card --lang zh
```

Use a trusted x64 libarib25.dll exporting create_arib_std_b25 and create_b_cas_card. The local development tree can find its pinned build. Card processing uses the local reader, disables EMM and keeps null packets. No DLLs, card identifiers, recordings or keys are bundled. The printed loopback URL works only on the same PC while the process is alive. Do not share it or publish saved notebook outputs. Ctrl+C closes the CLI. To display an already running Windows bridge in another trusted notebook on the same PC:

```python
from yurituner.media import panel
panel("http://127.0.0.1:PORT/SESSION/")  # paste the current URL
```

The browser must be on Windows and the notebook origin must be localhost or 127.0.0.1. If using a remote notebook kernel, open Jupyter through an authenticated localhost tunnel; use the Windows CLI and only the panel call on the remote kernel. M3 uses the local bridge object in a Windows kernel. No server-side card processing is needed on the board.

## Signal path and diagnostics

- A file is paced from the initial PCR estimate. With an authenticated Windows loopback forward to Receiver Service v1, use A–C only after authorizing the IF. Select INPUT = "live" in M1, then run M2. This calls desk.watch() for one TUNE / STREAM session. M4 releases it. No second owner, automatic scan, retry or silent retune. With a free-to-air source, use LIVE_CARD = False.
- A single clear transport stream feeds a **bounded** HLS encoder queue and optional local TVTest datagrams. FFmpeg selects one SID, deinterlaces and scales a 16:9 broadcast to 960×540, encoding H.264 / stereo AAC, with roughly one-second segments and a nine-segment playlist. The preview is not the original video. A late browser can only see this rolling window. No full recording is retained by the server.
- File input gives no RF, TMCC or DDR measurements. On a service session, the hardware tab samples STATUS on the existing control connection. Input telemetry is ahead of buffered video. Missing values are dashes. The stream tab counts all-PID CC/TEI and selected A/V scrambling. The player tab reports decoder submission errors separately from browser frame drops. For details inspect `bridge.status()["encoder_log"]`. Clear scrambling flags do not guarantee decodable media.
- TVTest **direct**: leave the original BonDriver_YuriTuner TCP profile alone. Use A/B monitor only while TVTest owns that service. **Simultaneous**: for the fixed SID 151 First Live TV profile, start the isolated receive-only EVR viewer **before** M2, wait for its local virtual channel to settle, set `TVTEST_PORT = 21510` in M1 and run M1/M2. This profile uses the original BonDriver_LibreSDR LSD1 UDP framing, not the new TCP port. The bridge is the only card owner. A send counter is not a receipt. Restart that isolated viewer for a new sequence. Never direct this branch to an external interface.
- Windows 卡解扰、TS 分流和编码在后台运行。TVTest 同看使用**旧版只接收明流的独立 EVR 配置**，不要在这个配置里再开读卡插件。TCP 直连模式与 Bridge 不能同时持有同一接收机。调试时先看 CC/TEI，再看解扰后剩余加扰，最后看解码错误、缓冲和浏览器丢帧。文件回放不提供硬件读数。

## Offline dependencies

[HLS.js 1.7.5](https://github.com/video-dev/hls.js/releases/tag/v1.7.5), unmodified npm dist/hls.light.min.js, is served locally; see yurituner/player/hls.LICENSE and LICENSE.APACHE. FFmpeg, Windows smart-card drivers, libarib25 and TVTest remain external. The bridge is optional and not installed into Yuri.
