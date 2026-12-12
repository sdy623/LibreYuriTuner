# Third-party notices

[日本語](THIRD_PARTY_NOTICES.md) · English

Repository-authored code and patches are licensed under GPL-3.0-or-later.
The Windows archive redistributes the locked WebView2 SDK assemblies/loader and
AribB24.DotNet library. Complete package licenses and notices are retained in
[licenses](licenses/README.md), with package identities and text hashes in its
manifest. The Edge WebView2 Runtime, .NET Desktop Runtime, TVTest, CAS components,
and Linux runtime packages are installed separately.

| Component | Purpose | Version/lock | License |
|---|---|---:|---|
| gr-isdbt | ISDB-T GNU Radio blocks | base `56b2556`, P0 `7ccf42b` plus patch 0002 | GPL-3.0-or-later |
| GNU Radio | DSP runtime | tested with 3.10.9.2 | GPL-3.0-or-later |
| libiio | device control and CI16 streaming | system-provided | LGPL-2.1-or-later |
| Microsoft.Web.WebView2 | Windows controller UI | 1.0.3650.58 | BSD-3-Clause |
| AribB24.DotNet | ARIB STD-B24 strings | 0.1.0-beta2 | MIT |
| System.Text.Encoding.CodePages | transitive text encoding support | 4.7.1 | MIT |
| Microsoft.NETCore.Platforms | transitive platform metadata | 3.1.1 | MIT |
| TVTest / BonDriver ABI | optional television front end | user-provided | upstream terms apply |
| TVTest plugin SDK headers | post-descrambler telemetry plugin | revision `1915401c` | CC0; notices retained in `src/TvTestTelemetry/sdk` |
| libaribb25 | optional authorized B-CAS processing | tested with 0.2.10 | Apache-2.0 |
| tvstation-lod `channel_minpo.ttl` | commercial terrestrial station/parent-transmitter RF discovery hints | commit `0dbc05f99e8e15306a7a9de4aae2bde89df94c21` | CC BY-SA 4.0; Copyright 2023 yufiny |
| nhkrd/antwapp4hc `channels.json` | bundled terrestrial ONID/TSID/SID fallback index (TD subset only) | commit `08a80f8b1a987d0895192d238d2254d234103228` | MIT; Copyright (c) 2020 - NHK |
| [Japanese Wikipedia remote-control-key ID page](https://ja.wikipedia.org/wiki/%E6%97%A5%E6%9C%AC%E3%81%AE%E3%83%AA%E3%83%A2%E3%82%B3%E3%83%B3%E3%82%AD%E3%83%BCID) | normalized region-number/name cross-reference only | retrieved 2026-09-11 | CC BY-SA 3.0; no article prose or table formatting redistributed |

The user obtains TVTest and any CAS/B25 implementation independently. The WSL
installer obtains GNU Radio and libiio from Ubuntu packages; their installed
package and license records remain in that runtime. System.Text.Encoding.CodePages
and Microsoft.NETCore.Platforms are locked transitive build dependencies; the
.NET 8 runtime supplies text-encoding support, and no standalone Platforms binary
is shipped. Their original shared .NET notices are retained in `licenses/dotnet`.
No smart-card identifiers, keys, private fixtures, or unverified/proprietary
station table are included. The bundled SID index is the separately attributed
MIT-licensed derivative described above; its exact source and transformation are
recorded in `src/BonDriver_LibreSDR/LibreYuriDTV-terrestrial-service-index.metadata.json`
and `src/BonDriver_LibreSDR/THIRD_PARTY_ANTWAPP4HC_MIT.txt`.

The complete-source archive includes an unmodified, hash-verified export of the pinned gr-isdbt submodule with its upstream license. The regional RF-hint derivative excludes the source project's separate NHK dataset. It does not prove current reception or service identity. [Source and transformation details](PROVENANCE.en.md)

The console additionally redistributes unmodified Latin WOFF2 assets for **Barlow Condensed**, **IBM Plex Sans**, and **IBM Plex Mono**, under SIL Open Font License 1.1. The font assets are distributed unmodified, with their original copyright and license notices. Their license/copyright notices are retained beside the files in `src/GrIsdbtEvalSwitch/ui/fonts/OFL-*.txt` and copied with the desktop output. The fonts are embedded for offline rendering; no font CDN is contacted.

The receiver architecture SVG contains embedded **Inter** font data, Copyright 2016 The Inter Project Authors, under SIL Open Font License 1.1. The upstream Fontsource license is retained as `src/GrIsdbtEvalSwitch/ui/fonts/OFL-Inter.txt` and copied with the desktop output.
