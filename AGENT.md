# LibreYuriTuner ST-02 deployment guide for agents

[Installation](docs/en/install.md) | [Receiver architecture](docs/en/architecture.md) | [Test results](docs/evidence/st02.json) | [Release v0.2.0-rc.1](https://github.com/sdy623/LibreYuriTuner/releases/tag/v0.2.0-rc.1)

Start offline. If the user asks for setup without specifying a target, run the source check in step 1 and report the result. The public package includes source code and test fixtures, but no boot image or installer for the board.

Stop if a required file is missing, the versions do not match, the receiver is busy or the user has not authorized the operation. Do not guess a device address, scan channels, load firmware or access a card.

## 0. Select one outcome

Use the directory containing this file as the working directory. Do not run from a parent workspace or `software/`. Read the user's requested action, not just their hardware list.

| Request | Run | Finish when |
|---|---|---|
| Inspect the chip | Open `docs/explorer/index.html#en` in a local browser | Switch T -> S; the total changes from 93,097 to 96,002 |
| Check source / unspecified setup | 1 | PASS source |
| Demonstrate receiver on Linux or WSL | 1 -> 2 | PASS service |
| Simulate logic | 1 -> 3 | Both HDL logs contain PASS and the command exits with code 0 |
| Install the portable Windows console | 1 -> 4 | Build and native stream test pass in a new directory |
| Deploy board firmware | 1 -> 5 | BLOCKED with this source package alone |

Run only the selected branch. Never install missing tools, fetch credentials, open a device, change a boot partition or publish a result just to make a check pass. Preserve existing directories and private receipts. Use an isolated new source copy if the tree is mixed or modified.

## 1. Validate the input

Use the exact [release](https://github.com/sdy623/LibreYuriTuner/releases/tag/v0.2.0-rc.1). For the downloadable kit, compare the SHA-256 of `ST02-Source-Guide.zip` with the corresponding entry in `SHA256SUMS` **before** unpacking, then extract the whole ZIP. Use Python 3.10 or newer; on Windows use `python` instead of `python3`.

```sh
python3 -B tools/st02/check.py --json
```

Require exit 0, `"release": "v0.2.0-rc.1"`, `"stage": "source"`, `"status": "PASS"`, `"hardware": false`. This checks presence, manifests and the T slot ROM, not authenticity or hardware. A STOP, incomplete JSON or nonzero exit ends the run. If a file is missing, obtain a complete clean copy of this version, not an individual file from main.

## 2. Native service demo

Linux or WSL, Bash, G++ with C++17 and Python 3.10+. No network service beyond loopback is needed. The command builds in a temporary directory, starts the synthetic worker and stops it.

```sh
python3 -B tools/st02/check.py --service --json
```

Expect exit 0, `stage=service`, `status=PASS`, seven checks including `PASS ST-02 synthetic S/T to TS188, stop/drain`. If loopback is prohibited, report BLOCKED. Do not change firewall settings or try a board. [Protocol](software/st02-service/README.md)

## 3. HDL simulation

Use a Linux path without spaces, Verilator 5.020, GNU Make and a C++ compiler. The sibling directory `../st02-smoke` must not exist. Choose another new name if needed.

```sh
bash fpga/dfx-st-02/simulate.sh ../st02-smoke
```

Require exit 0 and `PASS alignment` in `../st02-smoke/hp/result.log`, `PASS static shell` in `../st02-smoke/shell/result.log`. Preserve generation and compile logs on failure. These tests use a stand-in partition. No recording, Vivado, FPGA or reference TS is needed. [Optional developer flow](fpga/dfx-st-02/README.md)

## 4. Portable Windows console

Read [Windows prerequisites](software/st02-windows/README.md). Use PowerShell 7.4+, Python 3.12 and an existing trusted LibreYuriDTV source repository. Confirm the paths below or replace them with approved local paths. The output parent must exist and the output directory must not. The build restores locked NuGet packages; use an approved offline feed when required.

```powershell
git -C C:/src/LibreYuriDTV cat-file -t 5391ac63a98164078606ef97ce2c69d124cabb87
```

Require `commit`. If absent, report the exact missing revision. Do not patch a different release.

```powershell
pwsh -NoProfile -File ./software/st02-windows/Build-Windows.ps1 -DtvRepository C:/src/LibreYuriDTV -Output C:/portable/LibreYuriTuner-ST02
```

Require exit 0, `PASS: raw TS188; TVTest CAT replaced; S/T retune and STOP`, and `Application:` pointing to the new `LibreYuriTuner.exe`. Keep its entire directory. Default build: no viewer profile, no card software. Do not add a private TVTest profile, CAS components or import channels without a separate request. To revert, close the new app after any owned session has drained and reopen the previous installation.

## 5. Hardware decision - never infer approval

`board_installable=false` is intentional. Do not copy old service overrides, change boot files, load partials or execute a repository maintenance script. If asked to flash this release, return `BLOCKED: matching ST-02 boot and recovery set not distributed`. The [hardware gates](software/st02-service/README.md) explain what a board maintainer needs.

For an **already provisioned** receiver, only with explicit authorization, use its trusted paired client to check status. Require the expected Rev.5 boot identity, Fix-01 pairing, S default, TSF2, TSR2/SYM1, exclusive DMA, idle, session zero, drained, both standards and T transport TS188. Unknown state, old TLR1, missing rollback or another owner -> STOP. Never stop someone else's session. No automatic scan, card access, S3 or retries.

If a separately approved single-service test is in progress, follow the [two-socket protocol](software/st02-service/README.md). On completion stop only your own session, verify drain, S restoration and idle DMA. If ownership or restoration is uncertain, cease changes and hand off to the maintainer. Do not force a second partial or a power cycle.

## Report exactly what ran

```json
{"release":"v0.2.0-rc.1","stage":"source","status":"PASS","evidence":"source manifests and slot ROM","hardware":false,"next":"none"}
```

Replace the example with observed values. Use `STOP` for failures and `BLOCKED` for missing inputs or authority. Include the first failing check and the minimal next action. Never attach raw captures, addresses, host identities, private paths, credentials or card data. A fixture PASS is not a live RF or playback result.
