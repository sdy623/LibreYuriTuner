# LibreYuriTuner • Japan satellite station guide — 2026-12-12-bs

**VERIFIED · External reference data, not reception.** First-generation ISDB-S,
BS and 110°E broadband CS, right circular polarization. No video, logos,
programme schedules or reception records. No source endorses this product.
BS keys are external tuning references. Six secondary numbers have older
SDT evidence; see bs_bindings.tsv for individual sources and locators.
Use only complete keys for display. Treat channel labels as brand hints,
not as SDT strings. Update on evidenced changes, not on a timer.

## Attribution and permissions

* BS DVB parameters: [kaikoma-soft / mkChConvTable, generated 2026-12-01 18:10 JST](https://github.com/kaikoma-soft/mkChConvTable/blob/eae6a167f3511cce92a9fddf1e424d64793f597e/Output/ch_conv_table_dvb.h#L30-L62).
  LibreYuriTuner extracted 30 numeric BS carrier/TSID/SID associations,
  normalized the units and identifiers, and discarded comments, slot indexes,
  code, names, radio and NHK services. The generator and this checked-in example
  are distinct: the [generator](https://github.com/kaikoma-soft/mkChConvTable/blob/eae6a167f3511cce92a9fddf1e424d64793f597e/mkChConvTable.rb)
  identifies the fields as broadcast transport_stream_id and service_id.
  [Apache-2.0](https://github.com/kaikoma-soft/mkChConvTable/blob/eae6a167f3511cce92a9fddf1e424d64793f597e/LICENSE);
  the same full license text is included in **isdb-rs.LICENSE**.
* Six remaining BS secondary identifiers were compared in two dated public
  technical examples: [dygafsct-the-sasster, 2025-03-01](https://codepen.io/dygafsct-the-sasster/pen/ExqNpbp)
  and [ppsrbn, 2022-03-10](https://codepen.io/ppsrbn/pen/KKZPapG).
  [CodePen public Pen terms](https://blog.codepen.io/documentation/licensing/):
  see **CodePen.MIT**. Only matching numeric type-1 relationships were used,
  not the embedded SDT text, page code or station names. These are historical
  identifier checks, not independent claims of present broadcast availability.

* 出典：[「衛星放送の現状」総務省、令和8年12月1日](https://www.soumu.go.jp/main_content/001104019.pdf)
  印刷20、22頁（PDF 23、25頁）。[総務省サイト利用条件](https://www.soumu.go.jp/menu_kyotsuu/policy/tyosaku.html#tyosakuken)
  ・[公共データ利用規約 第1.0版](https://www.digital.go.jp/resources/open_data/public_data_license_v1.0)。
  2026年12月12日利用。LibreYuriTuner が対象の右旋2K枠と名称・周波数を抜粋し、
  単位変換、識別番号との突合および中間周波数の計算を実施。総務省作成の原表ではない。
  The ministry permits adaptation and redistribution with attribution and a
  change notice. No third-party figures, artworks, service marks as graphics
  or embedded databases are included. Brand names identify services only.
* © Japanese Wikipedia contributors, the 12 articles and revisions in
  **sources.tsv** (permanent links include contributor history). Source:
  [Japanese Wikipedia](https://ja.wikipedia.org/), [terms §7](https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use/en#7._Licensing_of_Content).
  LibreYuriTuner extracted 2K service numbers and CS network groups, expanded
  explicit ranges, noted the BS255/CS292 exchange, matched the services to
  MIC brand cells and changed the layout.
  No linked listings or media. The Wikipedia-derived data and adapted compilation
  are shared under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)
  ([legal code](https://creativecommons.org/licenses/by-sa/4.0/legalcode.en)).
  Credit the contributors, link the revisions and license, indicate changes,
  retain notices and share adaptations under the same license without additional
  restrictions. This covers the compilation, not application code or other
  licensors' independent material.
* isdb-rs, Copyright 2026 a1678991 and the isdb-rs contributors.
  [First-party TMCC measurements, 2026-10-20](https://github.com/a1678991/isdb-rs/blob/5ddbf99d1a5a191f7631b427b653cdbf2fb2f23c/VERIFICATION.md#L928-L966):
  carrier/TS_ID pairs from the authors' receiver experiment, not service names
  or a third-party SDT dump. LibreYuriTuner split rows, converted hexadecimal
  IDs to decimal and checked a low-side 10,678 MHz profile against these
  [IF equations](https://github.com/a1678991/isdb-rs/blob/5ddbf99d1a5a191f7631b427b653cdbf2fb2f23c/VERIFICATION.md#L517-L521).
  [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0), see the accompanying
  **isdb-rs.LICENSE** and **isdb-rs.NOTICE**. No quoted specifications included.
* Network numbers and channel-number interpretation are protocol conventions;
  see [A-PAB](https://www.apab.or.jp/business/remote-viewing/implementation/)
  and [ARIB STD-B10 Annex N](https://www.arib.or.jp/english/html/overview/doc/6-STD-B10v5_13-E1.pdf#page=273)
  as checks, not table or document licenses.

Keep this file, **sources.tsv**, **CodePen.MIT** and both isdb-rs notices with downstream copies.
No warranty of completeness or current reception. A changed IF converter or
cable head-end may require a different plan.
