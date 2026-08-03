# Mac Studio Watch

国内の Mac Studio 価格・在庫を自動収集し、静的HTMLと Discord 通知で見守るツールです。

## ダッシュボード（Web）

公開ページ: https://mizuyot.github.io/mac-studio-watch/

ローカル控え: `~/Documents/yotabot/成果物/mac_studio_watch/index.html`  
（収集のたびに両方更新されます。Web側は GitHub へ推したあと反映）

- Apple整備済品 / 公式定価 / 価格.com / メルカリ から取得
- スペック正規化（`chip/cores/ram/ssd`）
- ダッシュボード生成（`~/Documents/yotabot/成果物/mac_studio_watch/index.html`）
- 狙いスペック（M3/M4 Ultra × RAM 96GB以上）の即時通知

## セットアップ

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env   # DB / Discord / LiteLLM を設定
python collect.py --once
```

認証情報は `.env` のみ（コード直書き禁止）。未設定時は Royal Pop 側の環境変数を流用できます。

## 主なコマンド

| コマンド | 内容 |
|---|---|
| `python collect.py --once` | 全ソース収集 + HTML生成 |
| `python collect.py --refurb-only` | 整備済品のみ（毎時想定） |
| `python collect.py --test-alert` | Discord テスト送信 |
| `python dashboard.py` | HTMLだけ再生成 |
| `bash scripts/install_launchd.sh` | macOS 自動実行を登録 |

## 原則

- L0（読み取り）+ L1（通知）のみ。購入・ログイン操作はしない
- 価格の推定・補完はしない。欠測は欠測のまま
- AI（qwen3）はタイトルの構造化抽出のみ
