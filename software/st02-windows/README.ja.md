# Windows 版のビルドと TVTest の設定

[English](README.md) · [受信サービス](../st02-service/README.ja.md) · [出典とライセンス](NOTICE.md)

Windows のコンソールは、ペアリング済みの LibreSDR Rev.5 を操作します。地上波では x64 BonDriver が目的の PAT/PMT を確認し、TS188 を TVTest に渡します。映像・音声の再生は TVTest、静的なデータ放送の表示はコンソール側の BML ビューアーが担当します。コンソールと BonDriver は FPGA の書き換えやカードへのコマンド送信を行いません。

## 1. Windows 版をビルドする

Windows x64、PowerShell 7.4 以降、Git、Python 3.12、Visual Studio 2022 の「C++ によるデスクトップ開発」、Windows SDK、CMake 3.20 以降を用意します。.NET 8 Windows Desktop をターゲットにできる .NET SDK が必要です。実行には .NET 8 Desktop Runtime と Evergreen WebView2 Runtime、実機との接続には Windows OpenSSH クライアントも必要です。

[LibreYuriDTV](https://github.com/sdy623/LibreYuriDTV) のコミット `5391ac63a98164078606ef97ce2c69d124cabb87` を含む Git リポジトリを用意してください。スクリプトはそのソースを作業用フォルダーへ書き出し、公開済みのパッチと ST-02 の変更を順に適用します。NuGet はロックファイルのバージョンを使います。

コマンドは LibreYuriTuner リポジトリのルートで実行します。下の例では `C:/portable` まで作成しておきます。出力先の `LibreYuriTuner-ST02` フォルダーはビルド時に作られます。すでに存在する場合は別の名前を指定してください。

```powershell
pwsh -NoProfile -File ./software/st02-windows/Build-Windows.ps1 `
  -DtvRepository C:/src/LibreYuriDTV -Output C:/portable/LibreYuriTuner-ST02
```

`cmake` が見つからない場合は Visual Studio の開発者シェルを開くか、`-CMake` で実行ファイルを指定します。信頼できるオフライン NuGet フィードは `-OfflineNuGetFeed` で選べます。

`PASS: raw TS188; TVTest CAT replaced; S/T retune and STOP` と `Application: …/LibreYuriTuner.exe` の両方が出ればビルド完了です。テストでは合成した PSI を使い、同じ PC 内で通信します。TVTest、カード、実機は使いません。

この構成で操作画面を開き、手元の TS ファイルに含まれるデータ放送を読めます。TVTest は別途用意してください。EXE だけを移動せず、フォルダーごと使ってください。

## 2. 手元の TVTest（x64 版）を組み込む

視聴する場合は、出力先を変えて次のコマンドを実行します。利用権限のある TVTest と、`sdk/TVTestPlugin.h` を含む SDK フォルダーを指定してください。

```powershell
pwsh -NoProfile -File ./software/st02-windows/Build-Windows.ps1 `
  -DtvRepository C:/src/LibreYuriDTV -Output C:/portable/LibreYuriTuner-ST02-Player `
  -LocalTvTestProfile C:/local/TVTest -TvTestTelemetrySdk C:/src/LibreYuriDTV/src/TvTestTelemetry
```

読み取るのは `TVTest.exe`、`TVTest_Image.dll`、`TVTestVideoDecoder.ax`、`TVTest.style.ini` だけです。元の INI、プラグイン、番組表、ロゴ、録画は引き継ぎません。視聴設定はローカルの x64 LAV Video Decoder と EVR を前提とします。今回ビルドした BonDriver と YuriData を組み合わせ、チャンネルを選んだ初回起動時に `receiver/TVTest-dfx-st` を作成します。既定の設定は、スクランブルのかかっていないサービス向けです。

### 限定受信を使う場合

正規に入手した手元のプロファイルに `B25.tvcas`、`Plugins/CasProcessor.tvtp`、`Plugins/LibreYuri_ViewerProbe.tvtp` がそろっている場合に限り、新規ビルドで `-ReviewedLocalCas` を指定できます。TVTest と各ファイルが検証済みの組み合わせと一致しなければ、ビルドは中止されます。検査条件を変更したり、後からプラグインを手作業で追加したりしないでください。

この構成では、選択中のサービスだけを PC 側のカードで処理するよう TVTest を設定します。起動時に `EnableContract=False` と実行ファイルの組み合わせを確認します。TVTest に渡す直前に CAT（PID 1）を同じ長さのヌルパケットに置き換えますが、解析用の TS は変更しません。

「カード挿入済み」はリーダーがカードを検出したという意味です。視聴権限の有無や、実際にスクランブルを解除できたかどうかは、この表示からはわかりません。

## 3. 受信機を確認してチャンネルを登録する

`LibreYuriTuner.exe` を起動し、「Yuri のアドレス」にペアリング済みの受信機のアドレスを入力して「受信機を確認」を押します。制限付きコマンド `libreyurituner-view` と、`libresdr-yuri` として登録済みの SSH ホスト鍵が必要です。ビルド時にペアリングや鍵の配布は行いません。[受信サービス](../st02-service/README.ja.md)はループバック接続だけを受け付けるようにしてください。

受信機が待機中で、通信方式が一致することを確認します。地デジには `ISDB-T` と `TS188` の両方に対応する受信サービスが必要です。BS 専用の受信機や旧形式の `TLR1` では地デジを視聴できません。ほかの人が使用中の場合や構成が合わない場合は、再試行や権限変更をせずに中止してください。

BS は「Yuri から同期」で、受信機に最後に保存したチャンネルを取り込みます。リストがない場合は、許可を得てから受信実績のある BS-IF の 1 周波数だけをスキャンします。

Windows 版には地デジのスキャン機能がありません。アプリを閉じてから、手元の受信履歴を次のコマンドで取り込んでください。周波数は BS では IF、地デジでは RF を Hz 単位で指定します。試験用の周波数をそのまま実機で使わないでください。

```powershell
python -B ./software/st02-windows/Import-Terrestrial.py C:/local/terrestrial.tsv C:/portable/LibreYuriTuner-ST02-Player
```

TSV は UTF-8 で保存します。先頭行は `rf_hz`、`tsid`、`sid`、`onid`、`name`、`received_at` の順にタブで区切ります。ID は 10 進数、周波数は Hz、受信日時はタイムゾーン付きの ISO 8601 形式です。ONID が不明なら空欄にしてください。

取り込み先の `initial-channels/terrestrial-history.json` がすでにある場合は上書きしません。アプリを起動して「受信機を確認」を押すと、登録した地デジのチャンネルが一覧に表示されます。現在受信できるかどうかは選局して確認してください。

## 4. 視聴を始める・終了する

チャンネルを選び、「TVTest を開く」を押します。受信機が TS を送っていることを確認したら、TVTest で実際に映像と音声が出るかを確かめます。

操作画面で `d` キーを押すと、データ放送の静的な部分を表示します。手元の TS ファイルを開いて SID を指定する方法もあります。未対応の形式やスクランブルのかかったデータは表示できません。放送局が配信するスクリプトの実行や放送局へのデータ送信は行いません。

視聴が終わったら TVTest を通常の手順で閉じ、受信機が待機状態に戻ってバッファーが空になったことを確認してから別のクライアントを使います。確認できない場合は二重起動せず、`receiver/sessions` の記録を手元に残してください。

## 以前の Windows 版に戻すには

受信が止まり、バッファーが空になったら、操作画面を閉じて以前のアプリを起動します。ST-02 は設定を `dfx-st-state` に保存するため、以前のプレーヤーのチャンネルリストは上書きしません。原因を調べる場合は、新しいフォルダーとログを残してください。この手順では受信機本体の構成は変わりません。

## オフラインで確認した範囲

指定したコミットから操作画面、x64 版 BonDriver、YuriData をビルドしました。合成 TS で BS、地デジ、同じ TS 内の別サービス、BS の順に切り替え、PSI の照合、2 種類のデータ取得 API、解析用 TS の全バイト一致、TVTest に渡す経路での CAT 置換、`STOP` の動作を確認しました。

限定受信を使う設定と使わない設定の両方で、カードを使わずに起動時の構成チェックを試しました。別の Windows PC への導入、TVTest での実放送の映像・音声、実際のカードを使った動作は未確認です。
