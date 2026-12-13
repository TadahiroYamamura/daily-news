#!/usr/bin/env python3
"""取得結果JSON + AIの採点JSON から、トレンドレポートのMarkdownを組み立てる。

AIが判断するのは採点JSONの中身(興味度・カテゴリ・メモ・翻訳)だけで、
並び順・重複判定・前日との継続判定・書式はすべてこのスクリプトが決める。

  python3 trend/report.py todo   RAW.json [--prev PREV.json]           > todo.json
  python3 trend/report.py render RAW.json SCORES.json [--prev PREV.json] --out-dir DIR
      → DIR/trend.md(全情報源の注目トピック) と DIR/{hatena,zenn,hn,github,security}.md(全エントリー)
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

CATEGORIES = ["AI", "セキュリティ", "OSS", "個人開発・SaaS", "キャリア", "JS/TS", "技術一般", "その他"]
SUMMARY_LEN = 80  # 全エントリーの概要は一目で読める長さに切る
STARS = {3: "★★★", 2: "★★", 1: "★"}
TRANSLATE_TITLE = {"hn", "security"}  # GitHubはリポジトリ名なので訳さない
SECTION_SOURCES = ["hatena", "zenn", "hn", "github", "security"]
SOURCE_NAMES = {
    "hatena": "はてブIT",
    "zenn": "Zenn",
    "hn": "Hacker News",
    "github": "GitHub Trending",
    "security": "セキュリティブログ",
}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def prev_urls(prev):
    return {it["url"] for it in prev.get("items", [])} if prev else set()


def visible_items(raw):
    """レポートに載せる項目。はてブと同じURLのZenn記事はZenn側から外す。"""
    items = raw["items"]
    hatena_urls = {it["url"] for it in items if it["source"] == "hatena"}
    out = []
    for it in items:
        if it["source"] == "zenn" and it["url"] in hatena_urls:
            continue
        out.append(it)
    return out, hatena_urls


def cmd_todo(args):
    raw = load(args.raw)
    items, _ = visible_items(raw)
    todo = []
    for it in items:
        entry = {"id": it["id"], "source": it["source"], "title": it["title"]}
        if it.get("description"):
            entry["description"] = it["description"]
        needs = (["title_ja"] if it["source"] in TRANSLATE_TITLE else []) + (
            ["desc_ja"] if it["source"] == "github" and it.get("description") else []
        )
        if needs:
            entry["needs"] = needs
        todo.append(entry)
    json.dump({"categories": CATEGORIES, "items": todo}, sys.stdout, ensure_ascii=False, indent=1)
    print()


def validate(items, scores):
    errors = []
    ids = {it["id"] for it in items}
    for it in items:
        s = scores.get(it["id"])
        if s is None:
            errors.append(f"{it['id']}: 採点がない")
            continue
        if s.get("interest") not in (1, 2, 3):
            errors.append(f"{it['id']}: interest は 1〜3 の整数")
        if s.get("category") not in CATEGORIES:
            errors.append(f"{it['id']}: category は {CATEGORIES} のどれか")
        if s.get("interest") in (2, 3) and not (s.get("memo") or "").strip():
            errors.append(f"{it['id']}: ★★以上は memo が必須")
        if it["source"] in TRANSLATE_TITLE and not (s.get("title_ja") or "").strip():
            errors.append(f"{it['id']}: title_ja が必須")
        if it["source"] == "github" and it.get("description") and not (s.get("desc_ja") or "").strip():
            errors.append(f"{it['id']}: desc_ja が必須")
    for extra in sorted(set(scores) - ids):
        errors.append(f"{extra}: 取得結果にないid")
    return errors


def cell(text):
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def link_text(text):
    return (text or "").replace("[", "［").replace("]", "］").replace("\n", " ").strip()


def score_label(it):
    v = it.get("score")
    if v is None:
        return ""
    return {"hatena": f"{v} users", "zenn": f"{v} likes", "hn": f"{v}pt", "github": f"+{v} stars"}.get(it["source"], str(v))


def sort_key(it):
    return -(it.get("score") or 0)


FILE_NAMES = {
    "summary": "trend.md",
    "hatena": "hatena.md",
    "zenn": "zenn.md",
    "hn": "hn.md",
    "github": "github.md",
    "security": "security.md",
}


def render(raw, scores, prev):
    """ファイル名 → Markdown の辞書を返す。

    trend.md は全情報源の注目トピック(★★以上)をまとめた概要、
    それ以外は情報源ごとの全エントリー。
    """
    items, _ = visible_items(raw)
    zenn_urls = {it["url"] for it in raw["items"] if it["source"] == "zenn"}
    seen_before = prev_urls(prev)
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    by_source = {s: sorted([i for i in items if i["source"] == s], key=sort_key) for s in SECTION_SOURCES}
    by_source["security"].sort(key=lambda i: i.get("published_at") or "", reverse=True)

    def ok(src):
        return raw["sources"].get(src, {}).get("ok")

    def title(it):
        if it["source"] == "github":
            return it["title"]
        return scores[it["id"]].get("title_ja") or it["title"]

    def tags(it):
        t = []
        if it["url"] in seen_before:
            t.append("(継続)")
        if it["source"] == "hatena" and it["url"] in zenn_urls:
            t.append("(Zennでも人気)")
        return (" " + " ".join(t)) if t else ""

    def summary(it):
        text = scores[it["id"]].get("desc_ja") if it["source"] == "github" else it.get("description")
        text = " ".join((text or "").split())
        return text if len(text) <= SUMMARY_LEN else text[:SUMMARY_LEN] + "…"

    def front(kind, extra=None):
        lines = ["---", f"date: {raw['date']}", f"kind: {kind}", f"fetched_at: {raw['fetched_at']}", f"generated_at: {generated_at}"]
        lines += extra or []
        return lines + ["---", ""]

    def meta(it):
        if it["source"] == "github":
            return ", ".join(x for x in [score_label(it), it.get("language")] if x)
        if it["source"] == "security":
            return f"{it['blog']}, {(it.get('published_at') or '')[:10]}"
        return score_label(it)

    files = {}

    # --- 情報源ごとの全エントリー ---
    for src in SECTION_SOURCES:
        group = by_source[src]
        out = front(src, [f"count: {len(group)}"])
        out += [f"# {SOURCE_NAMES[src]} 全エントリー: {raw['date']}", ""]
        if not ok(src):
            out.append("取得できませんでした。")
        elif not group:
            out.append("前回以降の新着はありません。" if src == "security" else "該当なし")
        for n, i in enumerate(group, 1):
            m = meta(i)
            line = f"{n}. [{link_text(title(i))}]({i['url']})" + (f" ({m})" if m else "") + tags(i)
            line += f" {STARS[scores[i['id']]['interest']]}"
            if summary(i):
                line += f" - {summary(i)}"
            out.append(line)
        files[FILE_NAMES[src]] = "\n".join(out).rstrip() + "\n"

    # --- 概要(注目トピック) ---
    out = front("summary") + [f"# トレンドネタ: {raw['date']}", ""]
    for src in ["hatena", "zenn", "hn", "github"]:
        group = by_source[src]
        out += [f"## {SOURCE_NAMES[src]}", ""]
        if not ok(src):
            out += ["取得できませんでした。", ""]
            continue
        out += [f"全{len(group)}件: {FILE_NAMES[src]}", ""]
        picks = sorted(
            [i for i in group if scores[i["id"]]["interest"] >= 2],
            key=lambda i: (-scores[i["id"]]["interest"], sort_key(i)),
        )
        if not picks:
            out += ["★★以上の記事はありません。", ""]
            continue
        if src == "github":
            out += ["| リポジトリ | 今日のスター | 言語 | 興味度 | メモ |", "|---|---|---|---|---|"]
        else:
            head = {"hatena": "ブクマ数", "zenn": "いいね", "hn": "ポイント"}[src]
            out += [f"| タイトル | {head} | 興味度 | カテゴリ | メモ |", "|---|---|---|---|---|"]
        for i in picks:
            s = scores[i["id"]]
            name = f"[{cell(link_text(title(i)))}]({i['url']}){tags(i)}"
            if src == "github":
                row = [name, score_label(i), cell(i.get("language")), STARS[s["interest"]], cell(s.get("memo"))]
            else:
                row = [name, score_label(i), STARS[s["interest"]], s["category"], cell(s.get("memo"))]
            out.append("| " + " | ".join(row) + " |")
        out.append("")

    out += ["## セキュリティブログ", ""]
    sec = [i for i in by_source["security"] if scores[i["id"]]["interest"] == 3]
    if not ok("security"):
        out.append("取得できませんでした。")
    else:
        out += [f"前回以降の新着{len(by_source['security'])}件: {FILE_NAMES['security']}", ""]
        if sec:
            for i in sec:
                out.append(f"- [{link_text(title(i))}]({i['url']}) ({meta(i)}) - {cell(scores[i['id']].get('memo'))}")
        else:
            out.append("★★★の記事はありません。")
    out.append("")

    failed = []
    for src, st in raw["sources"].items():
        if not st.get("ok"):
            failed.append(f"- {SOURCE_NAMES.get(src, src)}: {st.get('error', '')}")
        for w in st.get("warnings") or []:
            failed.append(f"- {SOURCE_NAMES.get(src, src)}（一部）: {w}")
    if failed:
        out += ["## 取得できなかったソース", ""] + failed + [""]
    files[FILE_NAMES["summary"]] = "\n".join(out).rstrip() + "\n"
    return files


def cmd_render(args):
    raw = load(args.raw)
    scores = load(args.scores).get("scores", {})
    prev = load(args.prev) if args.prev and Path(args.prev).exists() else None
    items, _ = visible_items(raw)
    errors = validate(items, scores)
    if errors:
        print("採点JSONに問題があります:", file=sys.stderr)
        for e in errors:
            print("  " + e, file=sys.stderr)
        sys.exit(2)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, text in render(raw, scores, prev).items():
        (out_dir / name).write_text(text, encoding="utf-8")
        print(f"{name}\t{len(text.encode('utf-8'))} bytes", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("todo")
    t.add_argument("raw")
    t.set_defaults(fn=cmd_todo)
    r = sub.add_parser("render")
    r.add_argument("raw")
    r.add_argument("scores")
    r.add_argument("--prev")
    r.add_argument("--out-dir", required=True, help="trend.md と情報源ごとの全エントリーを書き出す先")
    r.set_defaults(fn=cmd_render)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
