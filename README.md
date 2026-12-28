# daily-news: 毎朝のトレンドレポート

取得は決定論的にスクリプトで、AIの判断は採点JSONだけに限る構成。

| 時刻(JST) | 実行場所 | やること |
|---|---|---|
| 6:30 | Claudeの定期実行(このリポジトリを接続済み)が GitHub Actions (`.github/workflows/fetch-trend.yml`) を手動実行で起動 | `trend/fetch.py` で全ソースを取得し `data/raw/YYYY-MM-DD.json` をコミット |
| 7:00 | Claudeの定期実行(指示文は `trend/ROUTINE.md`) | clone → `report.py todo` → AIが `PROFILE.md` を基準に `scores.json` を書く → `report.py render` → Dropbox `/daily-news/YYYYMMDD/` に6ファイル |

Claudeのクラウド実行環境からは各サイトに直接接続できない(ネットワーク設定で拒否される)ため、取得だけをActionsに分けている。GitHubの `schedule` は毎日数時間遅れたため使わず、起動はClaudeの定期実行が行う。7:00の定期実行はリポジトリへの書き込み権限がないため、起動は6:30の定期実行に分けている。

## ソース

| source | 取得方法 | score |
|---|---|---|
| hatena | IT総合はRSS(`hatena:bookmarkcount`)、詳細カテゴリ5つはHTML(RSSがないため) | ブクマ数(カテゴリ間で最大値) |
| zenn | `https://zenn.dev/api/articles?order=daily` 上位20件 | liked_count |
| hn | Firebase API topstories 上位30件。URLはコメントページ | points |
| github | `https://github.com/trending` のHTML | 今日のスター数 |
| security | aikido / wiz のRSS。前回取得以降に公開された記事をすべて(前回がなければ48時間) | なし |

## 採点JSON(AIが書く)

```json
{"scores": {"<id>": {"interest": 3, "category": "AI", "memo": "発信に使えるポイント", "title_ja": "英語ソースのみ", "desc_ja": "GitHubの説明文のみ"}}}
```

`report.py render --out-dir DIR` は概要 `trend.md` と情報源ごとの全エントリー `hatena.md` `zenn.md` `hn.md` `github.md` `security.md` を書き出す。欠け・範囲外・未知のidを検出したら終了コード2で止まる。並び順・重複(はてブと同じURLのZenn記事はZenn側から外す)・書式はスクリプト側で決める。

## テスト

`python3 -m unittest tests/test_trend.py`

## ファイル構成

```
PROFILE.md                         # 興味領域と★の基準(採点で参照)
trend/fetch.py                     # 取得(標準ライブラリのみ)
trend/report.py                    # todo / render
trend/ROUTINE.md                   # 7:00の定期実行の指示文
data/raw/YYYY-MM-DD.json           # 取得結果(Actionsがコミット)
tests/test_trend.py
.github/workflows/fetch-trend.yml
```
