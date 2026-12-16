# LibreYuriTuner

[English](README.en.md) · [導入手順](docs/ja/install.md) · [受信の仕組み](docs/ja/architecture.md) · [FPGA の配置とタイミング](docs/ja/fpga.md) · [AGENT.md](AGENT.md) · [ダウンロード](https://github.com/sdy623/LibreYuriTuner/releases/tag/v0.2.0-rc.1)

LibreYuriTuner は、LibreSDR Rev.5 で BS デジタル放送（ISDB-S）と地上デジタル放送（ISDB-T）を受信する実験用チューナーです。

BS から地デジに切り替えるときは、Zynq-7020 の FPGA にある復調回路だけを入れ替えます。どちらの放送も、復調から誤り訂正までを FPGA で処理し、Windows には 188 バイト単位の MPEG-TS を送ります。受信できるのは一度にどちらか一方です。

![BS と地デジの受信経路。AD9361 から FPGA、ARM 上の受信サービスを経て Windows に TS が届く](docs/figures/receiver-ja.svg)

## 実機がなくても試せること

[FPGA の配置図](https://github.com/sdy623/LibreYuriTuner/releases/download/v0.2.0-rc.1/ST02-Explorer.html)をダウンロードして、ブラウザーで開いてみてください。ISDB-S と ISDB-T を切り替えると、同じ領域にそれぞれの復調回路をどう配置したかがわかります。

| 試したいこと | 手順 | 必要な環境 |
|---|---|---|
| 選局から受信停止までの動作を確認する | [テスト用の TS を受信する](docs/ja/install.md) | Linux または WSL、G++、Python 3.10 以上 |
| DDR 転送やエラー時の動作を調べる | [RTL シミュレーション](fpga/dfx-st-02/README.ja.md) | Verilator 5.020、GNU Make、C++ コンパイラー |
| Windows で手元の TS ファイルからデータ放送を読む | [Windows 版のビルド](software/st02-windows/README.ja.md) | Windows x64、Visual Studio 2022、.NET 8 など |

v0.2.0-rc.1 で配布するのはソースコードと説明書です。実機の起動に必要な SD カードイメージや `BOOT.BIN` は含みません。Monitor-02 に ST-02 の部分ビットストリームだけを読み込ませることはできません。

## 地デジの A 層と B 層を両方受信する理由

地デジの受信データを調べたところ、番組を探すための PAT は B 層に、放送局名を含む SDT は A 層にありました。この例では、B 層だけを受信すると映像のパケットが届いても局名がわかりません。

そこで ST-02 では、A 層と B 層を FPGA で復号し、両方のパケットを送出順に並べてから PC に渡すようにしました。全サービスを含めても、PC への転送に必要な帯域は計算上、従来の約 325 Mbit/s から約 30 Mbit/s に下がります。[1 フレームあたりのパケット数と転送速度の計算](docs/ja/architecture.md)

## 対応する放送方式

| 方式 | 対応範囲 |
|---|---|
| ISDB-S | 全スロットが TC8PSK 2/3 の BS 放送。TS_ID を指定して受信 |
| ISDB-T | モード 3、ガードインターバル 1/8。A 層は 1 セグメント（QPSK 2/3）、B 層は 12 セグメント（64QAM 3/4） |
| ISDB-S3（BS 4K など） | 非対応 |

## 実機での受信結果

BS の受信待ちから地デジの 1 波（557.154590 MHz）に切り替えると、10 秒間で Windows に **202,936 パケット**（36 PID）が届きました。連続性カウンターのエラーは 0 件で、TEI が 1 のパケットもありませんでした。データ放送のモジュールは 12 個すべてがそろい、BML 1 ページの静的な部分を表示できました。受信を止めるとバッファーが空になり、BS の受信待ちに戻りました。

この試験ではカードを使わず、PC に届いた TS までを確認しました。TVTest での実放送の映像・音声、長時間の連続受信、別の TMCC 構成、ST-02 での BS 複数波の受信は未確認です。[測定結果と未確認項目（JSON）](docs/evidence/st02.json)

[FPGA のソース](fpga/dfx-st-02/README.ja.md) · [ARM/Linux の受信サービス](software/st02-service/README.ja.md) · [Windows 版と BonDriver](software/st02-windows/README.ja.md) · [付録：80 MHz でのタイミング違反を解消するまで](docs/ja/fpga.md)

[v0.1.x の導入手順](README.v0.1.md) · [Monitor-02](MONITOR-02.md) · [ReceiverLab](LibreYuriTuner/docs/README.md) · [放送局データ](LibreYuriTuner/station-guide/USAGE.md) · [ライセンスと出典](NOTICE)
