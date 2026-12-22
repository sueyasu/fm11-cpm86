# 開発者向け資料

通常の利用方法や起動イメージ作成手順は [README.md](../README.md) および [BUILD.md](../BUILD.md) を参照してください。

このディレクトリには内部仕様と開発・診断用の情報をまとめています。

- [architecture.md](architecture.md) — CBIOSの内部設計、RAM検出、キャッシュ、I/O
- [boot-d88.md](boot-d88.md) — 2DディスクIPLとディスクレイアウト
- [boot-2hd.md](boot-2hd.md) — 2HDディスクレイアウト
- [boot-hdd.md](boot-hdd.md) — HDD IPL、MDC、ディスクレイアウト
- [cbios-selftest.md](cbios-selftest.md) — 内蔵診断と開発時の調査記録
- [diagnostics.md](diagnostics.md) — ビルド検査と診断ROMの使い方
- [ansi8086.md](ansi8086.md) — ローカルコンソールのANSI/VT100エスケープシーケンス処理
- [fm11-console-interrupts.md](fm11-console-interrupts.md) — コンソール割り込みと互換サブシステムROMの調査記録
