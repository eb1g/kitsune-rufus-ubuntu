# きつねRufus for Ubuntu

Ubuntu / きつねOSで使えるUSB書き込みツールです（RufusのUbuntu版相当）。
引数なしでGUI、CLIでも使えます。Python標準ライブラリのみ。

## できること

- デバイス一覧（システムディスクには印を表示）
- ISO/IMGのDD書き込み（進捗％表示）
- USBのFAT32 GPTフォーマット
- macOSインストールUSB作成（Apple公式からrecoveryをダウンロードし、
  EFIフォルダと一緒にコピー。High Sierra〜Tahoe対応）

## 安全策（重要）

破壊的操作は必ず次の2つを通過した場合のみ実行します。

1. **システムディスク（`/` を含むディスク）は拒否**します
2. 明示的な確認が必要です（CLIでは `--yes`、GUIでは `YES` 入力）

それでも、選ぶデバイスを間違えればデータは消えます。
容量とモデル名をよく確認してください。

## できないこと・注意

- WindowsインストールUSBの特殊処理（Rufusのカスタマイズ機能）はありません
- 実機USBでの動作は未検証です（テストはモック／ファイルのみ）
- フォーマットとマウントには sudo が必要です

## 使い方

```bash
python3 kitsune_rufus_ubuntu.py          # GUI
python3 kitsune_rufus_ubuntu.py list
python3 kitsune_rufus_ubuntu.py write image.iso --device /dev/sdX --yes
python3 kitsune_rufus_ubuntu.py format --device /dev/sdX --yes
python3 kitsune_rufus_ubuntu.py macos-usb --macos sonoma \
  --efi /path/to/EFI --device /dev/sdX --yes
```

## クレジット

オリジナル実装です。

- Rufus: https://rufus.ie/ja/
- macrecovery は公式OpenCorePkgのものを利用します:
  https://github.com/acidanthera/OpenCorePkg

## ライセンス

MIT（LICENSE参照）
