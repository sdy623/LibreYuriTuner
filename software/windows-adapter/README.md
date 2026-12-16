# LibreYuriTuner for Windows

Open **LibreYuriTuner.exe** to use the existing LibreYuriDTV console in ISDB-S FPGA mode. It opens as a Windows application, not a terminal. Open the receiver panel and verify the paired Yuri, then select a saved service or start an explicit BS scan. Mark the NHK checkbox only if you want NHK services included. The console can restore a previously received channel list; a channel map is not evidence of reception until a scan or live stream succeeds.

## Monitor-02

The diagnostics panel uses OBSERVE during catalogue viewing, with STATUS fallback for older daemons. No fresh SYM1 frame means no plot. MER/EVM use the nearest unit 8PSK point, not a known transmitted reference. RS good-packet rate uses the selected TS interval. Use **d** for data broadcasting. Open an authorized clear TS and select its SID; the built-in static renderer does not execute broadcaster scripts or make return-channel requests. The four color shortcuts and news table reader target one BS 151 layout; pages depending on scripts may be incomplete.

For the optional live tap, build from this folder against the pinned LibreYuriDTV checkout:

```powershell
cmake -S viewer -B viewer-build -A x64 -DTELEMETRY=C:/path/to/LibreYuriDTV/src/TvTestTelemetry
cmake --build viewer-build --config Release
```

Use YuriData.tvtp in the private profile's Plugins directory and the matching receiver/profile/TVTest-template.ini as TVTest-viewing.ini in a new profile. Keep existing settings backed up. Without this plugin use the previous one-processor profile and local files. The launcher checks the processor settings, explicit EnableContract=False and plugin allowlist before startup. The updated BonDriver replaces CAT packets with null packets. Use the matching driver; external CAS behavior has not been physically certified. Do not test update behavior with a real card. The live tap uses a bounded in-memory filter and requires a new daemon reporting the selected PMT PID.

## What to bring

- Windows x64 with the .NET 8 Desktop Runtime, the Evergreen Microsoft Edge WebView2 Runtime, PowerShell 7 (`pwsh.exe`), Python 3 (`python.exe`), and the Windows OpenSSH Client.
- A LibreYuriTuner B2 receiver with the v1 `yuritunerd` service and the restricted, previously paired Windows viewer identity. Keep the viewer key in the current Windows account’s `.ssh` folder. Do not copy it with the app or disable host-key verification. This adapter does not pair a board, install a daemon, or change the Yuri base system, bitstream, or boot files.
- For playback, supply your own compatible TVTest profile at `receiver/TVTest`. Build the matching BonDriver from the [FPGA repository’s Build and Test section](../../README.v0.1.md#build-and-test) with your own BonDriver SDK. The optional A/V probe is only needed for player decode telemetry and cold-start retry; without it the app can confirm TS and receiver drain, but not decoded video or audio. TVTest, CAS/codec components, station logos, EPG caches, recordings and saved tuner credentials are not distributed here. CAS stays on Windows with the local card and supported reader. A scan can be performed without TVTest when a paired tuner is idle.

## Build the portable application

Use Git, the .NET 8 SDK, and PowerShell 7. Obtain the public [LibreYuriDTV source](https://github.com/sdy623/LibreYuriDTV) in a Git checkout with commit `5391ac63a98164078606ef97ce2c69d124cabb87` available. `Build-Windows.ps1` exports the pinned sources to a new directory, applies the B2 changes, and compiles that copy. The original checkout is not edited.

From `software/windows-adapter` in the LibreYuriTuner checkout:

```powershell
./Build-Windows.ps1 -DtvRepository C:/src/LibreYuriDTV `
  -StationGuide ../../LibreYuriTuner/station-guide/public -Output C:/portable/LibreYuriTuner
```

The output contains `LibreYuriTuner.exe` and its required adjacent files; move the folder as a unit. The application state is separate from LibreYuriDTV in `%LOCALAPPDATA%/LibreYuriTuner/tvtest/state/yuri-b2`. `YURITUNER_DATA_ROOT` can point a test at an isolated state tree. The files under `receiver/` are private to this portable copy; launcher receipts and the TVTest catalogue are generated there, so extract to a writable folder.

For a **private** portable build, add `-LocalTvTestProfile` pointing to an existing compatible B2 TVTest viewer profile. The build copies only the named player/driver files in its allowlist, not caches or executables from other folders. `-LocalLogoSeed` optionally reads `LogoData` and `LogoData.ini` from your local profile, and `-LocalChannelSeed` optionally imports a valid v1 `libresdr-yuri.local` channel library into an empty destination on first launch. Neither option should be used to create a public distributable.

## Scan, watch and EPG

1. Apply the paired receiver address (`libresdr-yuri.local` or its IPv4 address). Saved results can be opened immediately. The list retrieved from the tuner is its **last saved nonempty** scan, not necessarily what is on air now.
2. To refresh reception, explicitly confirm either one known IF or the supported first-generation BS carrier plan. Scan time and first lock are measured on Windows; an IIO RSSI reading is not SNR. Missing counters are displayed as unavailable rather than zero.
3. Choose a saved service to open TVTest. The player’s dedicated B2 profile is separate from your original profile; change services in the console or TVTest. Exit TVTest to release the receiver and finish draining. Services are keyed by IF, TSID and SID, with ONID retained separately for EPG.
4. TVTest learns the programme guide and logos over the received transport. Its guide has only the services/tables actually received and retained; it cannot populate a complete schedule for unvisited transports. The BS Teleto EPG mapping for `1049.480 MHz / 0x4012 / SID 171–173` supplies ONID 4 to TVTest when the scan did not provide it; it does not invent an ONID in the exported scan.

### Offline check

`python -B tests/test_packaged_profile.py C:/portable/LibreYuriTuner` checks packaged scanner imports and builds a TVTest channel table from placeholder services. For the UI and adapter fixtures, use `tests/Test-YuriB2Adapter.ps1` and `tests/Test-YuriB2Library.ps1` with `-Binary` pointing to the portable `LibreYuriTuner.dll`. No TVTest session or receiver is started by these tests.

## Provenance and licenses

The Windows application/adapter source in this directory is licensed under **GPL-3.0-or-later**, as is the original LibreYuriDTV application. See `LICENSE` and `upstream/`. The patch is the corresponding modified GUI source when applied to the verified public Git commit above; `receiver/` contains the matching Windows integration scripts and protocol client. No license change is made to the FPGA, daemon, or PYNQ base. WebView2, the original embedded fonts, and the station reference data retain their own notices. The build supplies those notices beside the portable application. Third-party TVTest and CAS/player binaries are not part of this source distribution.
