# Install ST-02

[Overview](../../README.en.md) · [日本語](../ja/install.md) · [Install](install.md) · [Architecture](architecture.md) · [FPGA appendix](fpga.md)

**Start with steps 1 and 2.** They exercise tuning, delivery and shutdown without hardware. For a visual tour, open [the chip explorer](../explorer/index.html#en) in a local browser. GitHub displays its source rather than running it.

## 1. Get a consistent set of files

Download `ST02-Source-Guide.zip` and `SHA256SUMS` together from the [prerelease](https://github.com/sdy623/LibreYuriTuner/releases/tag/v0.2.0-rc.1). Use one of these checks. Compare the ZIP digest against the line with the same filename. Stop on a mismatch.

```powershell
Get-FileHash ./ST02-Source-Guide.zip -Algorithm SHA256
Get-Content ./SHA256SUMS
```

```sh
sha256sum ST02-Source-Guide.zip
cat SHA256SUMS
```

Extract the whole ZIP to a new short path without spaces. Open `ST02/START.html` for the offline guide. Run the commands below from the `ST02` directory containing `AGENT.md`. The automatic GitHub source archives also work, without the rendered guide. None of the default tests needs submodules.

## 2. Receive a synthetic stream and stop it

Use Linux or WSL with Bash, G++ (C++17) and Python 3.10+. For HDL testing on WSL, prefer a writable location in the Linux filesystem.

```sh
python3 -B tools/st02/check.py --service
```

Look for `PASS service offline only` and exit code 0. The test builds the daemon in temporary storage, starts a mock receiver on loopback, changes S → T → T → S, compares 36,864 terrestrial packets byte for byte and checks shutdown under faults. It leaves no installed service.

On Windows alone, run `python -B tools/st02/check.py` to check the sources. If loopback is restricted, stop at the source check rather than opening a firewall port. [Try the protocol manually](../../software/st02-service/README.md)

## 3. Choose either or both builds

### Exercise the HDL

Use Linux or WSL with Verilator 5.020, GNU Make and G++. Choose an output directory that does not exist yet.

```sh
bash fpga/dfx-st-02/simulate.sh ../st02-smoke
```

Expect PASS in both `hp/result.log` and `shell/result.log` under the output directory. This checks DDR transfers and shell fault handling without receiving RF. [Additional implementation prerequisites](../../fpga/dfx-st-02/README.md)

### Build a portable Windows console

Use Windows x64, PowerShell 7.4+, Git, Python 3.12, VS 2022 Desktop development with C++, Windows SDK, CMake 3.20+, the .NET 8 Desktop targeting pack and runtime, and WebView2. The [LibreYuriDTV Git repository](https://github.com/sdy623/LibreYuriDTV) must contain `5391ac63a98164078606ef97ce2c69d124cabb87`. In this example `C:/portable` already exists but the output directory does not. NuGet restore requires connectivity or an approved offline feed.

```powershell
pwsh -NoProfile -File ./software/st02-windows/Build-Windows.ps1 -DtvRepository C:/src/LibreYuriDTV -Output C:/portable/LibreYuriTuner-ST02
```

Look for `PASS: raw TS188; TVTest CAT replaced; S/T retune and STOP` and `Application:`. Open the reported `LibreYuriTuner.exe`. Keep the whole directory together. The default build gives you the console and local TS data viewer. For playback, [add your own TVTest to a separate new output](../../software/st02-windows/README.md).

## 4. Connect only to an already provisioned receiver

If you have a blank SD card or Monitor-02, stop here. A board needs a matched Rev.5 full S image, S/T/IQ partials, HWH, Linux runtime, Fix-01 service and an independent recovery set. Do not write anything if you cannot establish the [hardware prerequisites](../../software/st02-service/README.md).

1. With permission, select **Check receiver** using the paired SSH endpoint. Verify default S, TSF2, TSR2/SYM1, detached DMA, idle, session zero and drained. Terrestrial reception also requires advertised ISDB-T and TS188.
2. Pick one known service from your reception history and select **Open TVTest**. If there is no entry, check the [import format](../../software/st02-windows/README.md). Do not tune fixture IDs.
3. Check the expected PAT/PMT, then test picture and sound separately. Use **d** in the console for supported static data pages.
4. Close TVTest. Confirm your session stopped, buffers drained and S returned. To switch back to your old PC app, close the new one and open the original. This does not roll back the board.

| Symptom | Next check |
|---|---|
| T is unavailable | A TLR1 or S-only STATUS reply means the generations differ. Do not force a connection |
| Lock but zero bytes | Check the data connection order and 4 MiB backlog. Review the [sequence](architecture.md) before another attempt |
| Packets but no picture | Inspect SID, scrambling flags and player codecs. Isolate the issue with an authorized clear stream |
| Stop did not drain | Do not retune. Save the receipt privately and refer recovery to the board maintainer |
