# Windows ST-02: build the console, then add playback

[日本語](README.ja.md) · [Receiver service](../st02-service/README.md) · [Source and licenses](NOTICE.md)

The Windows console controls an already paired LibreSDR Rev.5 receiver. The x64 BonDriver checks the expected ISDB-T PAT/PMT before handing TS188 to TVTest. TVTest decodes the selected service; the optional BML reader displays static data separately. Neither the console nor BonDriver programs the FPGA or handles card commands.

## 1. Build in a new directory — no device required

Use Windows x64, PowerShell 7.4+, Git, Python 3.12, Visual Studio 2022 **Desktop development with C++**, Windows SDK and CMake 3.20+. Use a .NET SDK with the .NET 8 Windows Desktop targeting pack. The application needs the .NET 8 Desktop Runtime and Evergreen WebView2 Runtime. Windows OpenSSH Client is needed only to use a paired receiver. Obtain [LibreYuriDTV](https://github.com/sdy623/LibreYuriDTV) with commit `5391ac63a98164078606ef97ce2c69d124cabb87` available. The script exports those source paths, applies the earlier public patch and then the ST-02 overlay in a separate scratch directory. NuGet dependencies are restored in locked mode.

Run from the **LibreYuriTuner repository root**. Create the parent directory first and choose an output folder that does not yet exist:

```powershell
pwsh -NoProfile -File ./software/st02-windows/Build-Windows.ps1 `
  -DtvRepository C:/src/LibreYuriDTV -Output C:/portable/LibreYuriTuner-ST02
```

Use Visual Studio's developer shell if `cmake` is not on PATH, or pass its path as `-CMake`. For a trusted offline NuGet mirror, use `-OfflineNuGetFeed`. The build reports both `PASS: raw TS188; TVTest CAT replaced; S/T retune and STOP` and `Application: …/LibreYuriTuner.exe`. This test generates synthetic PSI and streams over loopback. It does not tune or use TVTest, a card, or the Zynq board. A build with no player flags lets you inspect the console and the local TS data viewer; it does not install a television player. Do not move only the EXE; keep the new portable directory together.

## 2. Add your own x64 TVTest

Repeat the build with a **different new output** and add the following two arguments. Use a local TVTest installation you are authorized to use, and the SDK directory containing `sdk/TVTestPlugin.h`.

```powershell
pwsh -NoProfile -File ./software/st02-windows/Build-Windows.ps1 `
  -DtvRepository C:/src/LibreYuriDTV -Output C:/portable/LibreYuriTuner-ST02-Player `
  -LocalTvTestProfile C:/local/TVTest -TvTestTelemetrySdk C:/src/LibreYuriDTV/src/TvTestTelemetry
```

The build reads `TVTest.exe`, `TVTest_Image.dll`, `TVTestVideoDecoder.ax` and `TVTest.style.ini`; it does not copy the source INI, plugins, EPG, logos or recordings. The template expects your local x64 LAV Video Decoder and EVR. It adds the driver built from this checkout and compiles the YuriData tap from source against the supplied headers. The first **catalogue** launch creates `receiver/TVTest-dfx-st` with separate INI/EPG files. The player default is clear streams only; scrambled services will not play without authorized local conditional access.

**Optional, reviewed combinations only:** add `-ReviewedLocalCas` in a new private build if your legally obtained local profile also has compatible `B25.tvcas`, `Plugins/CasProcessor.tvtp` and `Plugins/LibreYuri_ViewerProbe.tvtp`. The script checks their reviewed identities, including TVTest itself, and refuses any mismatch. Do not override that check or copy CAS plugins by hand. With a permitted combination, TVTest uses a local SmartCard for the selected service. The launcher requires `EnableContract=False`, checks the driver and plugin inventory, and rejects changed paired binaries. The BonDriver replaces CAT (PID 1) packets with equal-size null packets on the TVTest path; non-TVTest consumers get the complete input TS. This is an installation guard with offline verification, not a certification of external player/card behavior. The console displays passive reader/card presence, not authorization or whether decryption worked.

## 3. Verify the receiver, then choose one known service

1. Start `LibreYuriTuner.exe`, enter the paired receiver address, and select **Check receiver**. The Windows connection expects the existing restricted `libreyurituner-view` command and trusted `libresdr-yuri` host key; see the receiver installation guide before connecting. Use your own credentials; the build does not pair the board or supply SSH keys. Keep the receiver service on loopback.
2. A ready receiver must report the expected protocol and be idle to start viewing. **T also requires the advertised TS188 capability.** A legacy satellite-only or TLR1 service is not a T playback endpoint. If it is busy or does not match, stop. Do not retry, change permissions or upgrade hardware.
3. For **S**, use **Sync from Yuri** to load its last saved service list. If there is no list, use a confirmed scan of one known BS-IF only. For **T**, import your own locally verified terrestrial RF/TS_ID/SID list; the Windows release does not scan ISDB-T. From PS, S uses IF Hz while T uses RF Hz. Never reuse the project's test tuning values as a deployment preset.

```powershell
python -B ./software/st02-windows/Import-Terrestrial.py C:/local/terrestrial.tsv C:/portable/LibreYuriTuner-ST02-Player
```

The UTF-8 TSV header consists of six **tab-separated** cells, in this order: `rf_hz tsid sid onid name received_at`. Use decimal IDs, Hz, blank ONID if unknown and an ISO 8601 timestamp with timezone. The script writes a new `initial-channels/terrestrial-history.json` and never overwrites an existing seed. Import while the app is closed; reopen and check the receiver again to show T entries. A saved row is not a lock result.

4. Select a service and choose **Open TVTest**. After tuning, the expected evidence is a TS188 lock receipt for T or a verified S stream. A TS receipt is not proof of decoded audio/video. To stop, exit TVTest normally and wait for the session to report idle/drained before switching clients. If shutdown fails to drain, do not start a second session; preserve the private session receipt under `receiver/sessions`.
5. Press **d** in the console to read supported static data for the selected service, or open a user-provided TS file with the correct SID. Unsupported/scrambled carousel modules remain unavailable. The reader does not execute broadcast scripts or make return-channel requests.

## Rollback and evidence

Exit the TVTest session, confirm drain, and close this console. Reopen your original Windows application; ST-02 uses its own `dfx-st-state` and does not overwrite the earlier player's library. Leave the new directory and receipts intact if failure needs diagnosis. This does not roll back a board installation.

**VERIFIED (offline):** x64 console/driver/tap built from the pinned source export and overlay. The synthetic native test covers S → T → another T service → S, validated PSI, both driver pull methods, raw TS equivalence, CAT replacement at the player boundary and STOP. Private clear-only and reviewed-CAS player profiles passed startup checks without running a card. **PENDING:** an independent install on another Windows system, live TVTest audio/video and physical-card validation. The board service's own bench does not change these Windows evidence limits.
