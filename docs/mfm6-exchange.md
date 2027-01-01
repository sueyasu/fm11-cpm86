# MFM-6: CP/M間の2HDデータディスク交換

CP/M-80、CP/M 3、CP/M-86の全MFM 2HDデータディスク形式を検証する。
各OSのIPL、システム領域、実行形式（COM/CMD）は異なるので、共通なのは
**データディスクのファイルシステム**であり、起動ディスクの互換性ではない。

## 共通仕様

- 77シリンダ、2面、8セクタ/面、1024バイト/セクタ、全トラックMFM
- RAW 1,261,568バイト、D88 1,281,968バイト
- 予約領域2シリンダ（0x8000バイト）、CP/M-80/3: SPT=128/OFF=2、
  CP/M-86: SPT=64/OFF=4（いずれも128バイト論理レコード）
- BSH=5、BLM=31、EXM=1、DSM=299、DRM=127、AL0=80h、AL1=0
- 4KiBブロック、16ビット割当番号、128ディレクトリエントリ
- データ容量299ブロック（1196KiB）

## ホスト側テスト

現行の3リポジトリを同じ親ディレクトリに置き、fm11-cpm86で以下を実行する。

```sh
make test-mfm6
# 別の場所に置いている場合
make test-mfm6 CPM80_REPO=/path/to/fm11-cpm80 CPM3_REPO=/path/to/fm11-cpm3
```

Python 3以外のツールは不要。4種類のDPB（CP/M 3はローダーとランタイム）、
diskdefs、9600論理レコード、3種類のイメージ生成ツールのディレクトリとデータ
全バイト、各D88の構造、CP/M 3のRAW/D88変換、ファイル長・容量の境界、
異常データの拒否を検証する。これはホスト側テストであり、各OSのBDOSを
実行する交換試験の代用ではない。

## エミュレータでの交換試験

fm11-cpm86のディレクトリでデータ専用テストイメージを新規作成する。

```sh
python3 tests/mfm6_exchange.py create mfm6-forward.d88
python3 tests/mfm6_exchange.py verify mfm6-forward.d88
```

既存ファイルは上書きしない。以下のテストファイルが入る。

| ファイル | サイズ | 割当ブロック |
|---|---:|---|
| FILLER.BIN | 1000 KiB | 1–250 |
| SMALL.BIN | 4 KiB | 251 |
| CHAIN.BIN | 36 KiB | 252–260 |

CHAIN.BINは32KiBの物理エクステント境界とブロック255/256の境界をまたぐ。
複数エクステント、16ビットの割当番号およびバイナリの内容を検証できる。
初期の空き容量は156KiB、4つの36KiBファイルを追加した後は12KiBとなる。
データ専用でありIPLは含まない。FORMATは行わないこと。

### 正方向（CP/M-80 → CP/M 3 → CP/M-86 → CP/M-80）

各OSは別の最新起動ディスクから起動し、同じテストイメージをF:（2HD FDD 1）
に読み書き可能で装着する。カレントドライブは起動ディスクとし、ユーザー0を
使用する。F:から起動しない。

1. CP/M-80: `DIR F:`、`PIP F:C80.BIN=F:CHAIN.BIN[OV]`
2. CP/M 3: `DIR F:`、`PIP F:C3.BIN=F:C80.BIN[OV]`
3. CP/M-86: `DIR F:`、`PIP F:C86.BIN=F:C3.BIN[OV]`
4. CP/M-80: `DIR F:`、`PIP F:BACK80.BIN=F:C86.BIN[OV]`

Oはオブジェクト（バイナリ）転送、Vは書き込み検証。各段階でプロンプトに戻り、
Ctrl-Cでキャッシュを書き戻してからディスクを取り外すかエミュレータを正常終了
する。書き戻しエラーが出た場合は次に進まない。次のOSでイメージを装着した
後、アクセス前にCtrl-Cでディスク管理情報を更新する。

ホスト側で途中のイメージを確認する場合、例えば最初のCP/M-80から取り外した
直後に、以下を実行できる。

```sh
python3 tests/mfm6_exchange.py verify mfm6-forward.d88 --expect C80.BIN
```

全手順実行後（イメージを取り外した状態）:

```sh
python3 tests/mfm6_exchange.py verify mfm6-forward.d88 --complete
```

4つのコピー、元の3ファイル、レコード長、全内容、SHA-256、全割当番号と
重複・欠落エクステントを確認する。検証コマンドはイメージを変更しない。
PIPの成功表示だけではなく、この検証結果を交換試験の合格条件とする。

### 逆方向（CP/M-80 → CP/M-86 → CP/M 3 → CP/M-80）

必要なら独立したテストディスクで逆向きも試験する（正方向のディスクを再利用
しない）。

```sh
python3 tests/mfm6_exchange.py create mfm6-reverse.d88
```

1. CP/M-80: `PIP F:C80.BIN=F:CHAIN.BIN[OV]`
2. CP/M-86: `PIP F:C86.BIN=F:C80.BIN[OV]`
3. CP/M 3: `PIP F:C3.BIN=F:C86.BIN[OV]`
4. CP/M-80: `PIP F:BACK80.BIN=F:C3.BIN[OV]`

各OS間で同様に書き戻しと取り外しを行い、最後に以下を実行する。

```sh
python3 tests/mfm6_exchange.py verify mfm6-reverse.d88 --complete
```

両方向を試験することで、3種類のOS間の相互読み書き6方向をカバーする。
V20、バンクメモリー版、厳密ディスク動作モードでの再試験にも同じ手順を使用できる。
