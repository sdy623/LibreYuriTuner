# ST-02 のセットアップ

[概要](../../README.md) · [English](../en/install.md) · [受信の仕組み](architecture.md) · [FPGA の配置とタイミング](fpga.md)

LibreSDR が手元になくても、テスト用の TS で選局から受信停止までを試せます。FPGA の配置だけを見たい場合は、[配置図の HTML ファイル](https://github.com/sdy623/LibreYuriTuner/releases/download/v0.2.0-rc.1/ST02-Explorer.html)を保存してブラウザーで開いてください。

## 1. ソースコードと説明書をダウンロードする

[v0.2.0-rc.1 の配布ページ](https://github.com/sdy623/LibreYuriTuner/releases/tag/v0.2.0-rc.1)から `ST02-Source-Guide.zip` と `SHA256SUMS` を同じフォルダーに保存します。Windows では PowerShell、Linux ではシェルで、それぞれ下のコマンドを実行します。ZIP の SHA-256 が `SHA256SUMS` の同名ファイルの値と一致しなければ、展開しないでください。

```powershell
Get-FileHash ./ST02-Source-Guide.zip -Algorithm SHA256
Get-Content ./SHA256SUMS
```

```sh
sha256sum ST02-Source-Guide.zip
cat SHA256SUMS
```

ZIP を新しいフォルダーに展開します。パスは短くし、空白を含めないでください。`ST02/START.html` を開くと説明書をオフラインで読めます。

以降のコマンドは、`AGENT.md` のある `ST02` ディレクトリで実行します。GitHub が自動生成するソースアーカイブには `START.html` がありませんが、同じ手順でテストできます。サブモジュールは不要です。

## 2. 実機なしで選局と受信停止を試す

Linux または WSL で Bash、G++（C++17 対応）、Python 3.10 以上を用意します。

```sh
python3 -B tools/st02/check.py --service
```

最後に `PASS service offline only` と表示され、終了コードが 0 なら成功です。一時ディレクトリにビルドした受信デーモンが、同じ PC 上の模擬受信機と通信します。BS → 地デジ → 地デジの別サービス → BS の順に選局し、地デジの 36,864 パケットが入力と一致するか、異常時に停止できるかを調べます。テストが終わるとデーモンも終了します。

Windows だけでソースの確認をするには `python -B tools/st02/check.py` を実行します。ループバック通信が禁止されている場合も、ポートを開放せずにソースの確認までにとどめてください。[模擬受信機にコマンドを送る方法](../../software/st02-service/README.ja.md)

## 3. FPGA のシミュレーションと Windows 版のビルド

### RTL シミュレーション

Linux または WSL で Verilator 5.020、GNU Make、G++ を使います。出力先には、まだ存在しないディレクトリを指定します。WSL なら Linux 側の書き込み可能な場所を選んでください。

```sh
bash fpga/dfx-st-02/simulate.sh ../st02-smoke
```

出力先の `hp/result.log` と `shell/result.log` にそれぞれ PASS があり、終了コードが 0 なら、DDR 転送と固定部の異常処理のテストは成功です。電波の受信試験は行いません。[Vivado で配置配線を試す場合](../../fpga/dfx-st-02/README.ja.md)

### Windows 版のビルド

Windows x64 で PowerShell 7.4 以上、Git、Python 3.12、Visual Studio 2022 の「C++ によるデスクトップ開発」、Windows SDK、CMake 3.20 以上、.NET 8 の開発・実行環境、WebView2 を用意します。

以下の例では、[LibreYuriDTV](https://github.com/sdy623/LibreYuriDTV) の Git リポジトリが `C:/src/LibreYuriDTV` にあり、コミット `5391ac63a98164078606ef97ce2c69d124cabb87` を参照できるものとします。`C:/portable` まで作成し、出力先の `LibreYuriTuner-ST02` は作成せずに実行してください。NuGet のパッケージを復元するには、インターネット接続または信頼できるローカルフィードが必要です。

```powershell
pwsh -NoProfile -File ./software/st02-windows/Build-Windows.ps1 -DtvRepository C:/src/LibreYuriDTV -Output C:/portable/LibreYuriTuner-ST02
```

`PASS: raw TS188; TVTest CAT replaced; S/T retune and STOP` と表示されたら、`Application:` に続くパスの `LibreYuriTuner.exe` を起動します。移動するときはフォルダーごと移してください。

この構成では操作画面を開いたり、手元の TS ファイルからデータ放送を読んだりできます。実際に視聴するには、[手元の TVTest を組み込む手順](../../software/st02-windows/README.ja.md)に従い、別のフォルダーにビルドしてください。

## 4. ST-02 を導入済みの受信機に接続する

この手順は、LibreSDR Rev.5 に ST-02 を導入済みの場合に限ります。未使用の SD カードや Monitor-02 の環境では実行しないでください。BS 用のフルビットストリーム、S・T・I/Q 直通用の部分ビットストリーム、HWH、Linux、Fix-01 の受信サービスの組み合わせと、別に保管した復旧用のバックアップが必要です。[実機の動作条件](../../software/st02-service/README.ja.md)

1. 受信機の使用許可を得てから、登録済みの SSH 接続先を指定し、「受信機を確認」を押します。BS 用の回路で起動していること、`TSF2`、`TSR2`、`SYM1`、DMA が解放済みであること、`idle`、`session: 0`、`drained: true` を確認します。地デジでは `ISDB-T` と `TS188` への対応も必要です。
2. 受信実績のあるチャンネルを 1 つ選び、「TVTest を開く」を押します。未登録なら[受信履歴の取り込み方](../../software/st02-windows/README.ja.md)を確認してください。テスト用の ID は使いません。
3. 受信した TS の PAT/PMT が選局先と一致するか調べてから、映像と音声を確認します。データ放送の静的な部分は操作画面で `d` キーを押すと表示されます。
4. TVTest を閉じ、自分のセッションが終了し、バッファーが空になって BS の受信待ちに戻ったことを確かめます。以前の Windows 版を使うには、新しいアプリを閉じて元のアプリを開きます。受信機本体の構成は変わりません。

| 症状 | 確認すること |
|---|---|
| 地デジが選べない | `STATUS` が `TLR1` または BS 専用を示す場合は、受信サービスの世代が違います。接続を中止してください |
| 信号をロックしても 0 バイトのまま | [データ用の接続を開く順序](architecture.md)と送信待ちの上限（4 MiB）を確認します。自動で再試行しないでください |
| TS は届くが映らない | SID、スクランブルの有無、デコーダーを確認します。まず手元で再生できるスクランブルなしの TS で切り分けます |
| 受信が止まらない | 再選局せずにログを保存し、受信機の管理者に復旧を依頼してください |
