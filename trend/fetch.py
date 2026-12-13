#!/usr/bin/env python3
"""トレンドレポート用の素材を各ソースから取得し、共通形式のJSONに正規化する。

GitHub Actions上で動かす前提(Claudeのクラウド実行環境からは各サイトへ直接接続できないため)。
標準ライブラリのみ使用。1ソースの失敗は記録して続行する。

使い方: python3 trend/fetch.py [--raw-dir data/raw]   → data/raw/YYYY-MM-DD.json(日付はAsia/Tokyo)
"""

import argparse
import hashlib
import html
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

JST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (compatible; daily-news-trend/1.0; +https://github.com/TadahiroYamamura/daily-news)"
TIMEOUT = 20

HATENA_CATEGORIES = [
    "",  # IT総合
    "プログラミング",
    "AI・機械学習",
    "はてなブログ（テクノロジー）",
    "セキュリティ技術",
    "エンジニア",
]
ZENN_URL = "https://zenn.dev/api/articles?order=daily"
ZENN_LIMIT = 20
HN_TOP_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{}.json"
HN_LIMIT = 30
GH_TRENDING_URL = "https://github.com/trending"
SECURITY_FEEDS = {
    "aikido": "https://www.aikido.dev/blog/rss.xml",
    "wiz": "https://www.wiz.io/feed/rss.xml",
}
# 前回の取得記録がないときに「新着」とみなす範囲
SECURITY_FALLBACK_WINDOW = timedelta(hours=48)


def item_id(source, key):
    return f"{source}-{hashlib.sha1(key.encode('utf-8')).hexdigest()[:10]}"


def http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read()


def http_json(url):
    return json.loads(http_get(url))


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _child(elem, name):
    for c in elem:
        if _local(c.tag) == name:
            return c
    return None


def _text(elem, name):
    c = _child(elem, name)
    return (c.text or "").strip() if c is not None and c.text else ""


def _link(elem):
    for c in elem:
        if _local(c.tag) == "link":
            if c.get("href") and c.get("rel") in (None, "alternate"):
                return c.get("href")
            if c.text and c.text.strip():
                return c.text.strip()
    return ""


def _strip_tags(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _parse_date(s):
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)  # RSS 2.0 (RFC 822)
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))  # Atom / RSS 1.0 dc:date
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def parse_feed(raw):
    """RSS 1.0 / 2.0 / Atom の各エントリーを辞書にする。"""
    root = ET.fromstring(raw)
    out = []
    for e in root.iter():
        if _local(e.tag) not in ("item", "entry"):
            continue
        date = _parse_date(_text(e, "pubDate") or _text(e, "date") or _text(e, "published") or _text(e, "updated"))
        count = _text(e, "bookmarkcount")
        out.append(
            {
                "title": _strip_tags(_text(e, "title")),
                "url": _link(e),
                "description": _strip_tags(_text(e, "description") or _text(e, "summary"))[:300],
                "published_at": date.isoformat() if date else None,
                "bookmarkcount": int(count) if count.isdigit() else None,
            }
        )
    return out


# ---------- はてなブックマーク ----------

def hatena_url(category, rss):
    path = "https://b.hatena.ne.jp/hotentry/it" + (f"/{quote(category)}" if category else "")
    return path + (".rss" if rss else "")


class _HatenaListParser(HTMLParser):
    """カテゴリ別ホットエントリーのHTML一覧から 元記事URL・タイトル・ブクマ数 を抜き出す。

    詳細カテゴリにはRSSがない(404)ため、HTMLの entrylist-contents-* クラスを手がかりにする。
    """

    def __init__(self):
        super().__init__()
        self.entries = []
        self._in_title = False
        self._in_users = False
        self._users_buf = ""
        self._in_desc = False
        self._desc_buf = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag == "h3" and "entrylist-contents-title" in cls:
            self._in_title = True
        elif tag == "a" and self._in_title and a.get("href", "").startswith("http"):
            self.entries.append({"url": a["href"], "title": a.get("title") or "", "bookmarkcount": None})
            self._in_title = False
        elif "entrylist-contents-description" in cls and self.entries:
            self._in_desc = True
            self._desc_buf = ""
        elif "entrylist-contents-users" in cls and self.entries:
            self._in_users = True
            self._users_buf = ""

    def handle_data(self, data):
        if self._in_users:
            self._users_buf += data
        if self._in_desc:
            self._desc_buf += data

    def handle_endtag(self, tag):
        if self._in_desc and tag in ("p", "div"):
            if not self.entries[-1].get("description"):
                self.entries[-1]["description"] = re.sub(r"\s+", " ", self._desc_buf).strip()[:300]
            self._in_desc = False
        if self._in_users and tag == "a":
            m = re.search(r"(\d[\d,]*)", self._users_buf)
            if m and self.entries[-1]["bookmarkcount"] is None:
                self.entries[-1]["bookmarkcount"] = int(m.group(1).replace(",", ""))
            self._in_users = False


def parse_hatena_html(raw):
    p = _HatenaListParser()
    p.feed(raw.decode("utf-8", "replace"))
    return [e for e in p.entries if e["title"]]


def fetch_hatena(_ctx):
    merged = {}
    errors = []
    for cat in HATENA_CATEGORIES:
        label = cat or "IT総合"
        try:
            if cat:
                entries = parse_hatena_html(http_get(hatena_url(cat, rss=False)))
            else:
                entries = parse_feed(http_get(hatena_url(cat, rss=True)))
            if not entries:
                raise ValueError("0件")
        except Exception as ex:  # noqa: BLE001  1カテゴリの失敗で全体を止めない
            errors.append(f"{label}: {ex}")
            continue
        for e in entries:
            cur = merged.get(e["url"])
            if cur is None:
                merged[e["url"]] = {
                    "id": item_id("hatena", e["url"]),
                    "source": "hatena",
                    "title": e["title"],
                    "url": e["url"],
                    "score": e["bookmarkcount"],
                    "description": e.get("description", ""),
                    "hatena_categories": [label],
                }
            else:
                cur["hatena_categories"].append(label)
                if e["bookmarkcount"] and (cur["score"] or 0) < e["bookmarkcount"]:
                    cur["score"] = e["bookmarkcount"]
                if not cur["description"] and e.get("description"):
                    cur["description"] = e["description"]
    if not merged:
        raise RuntimeError("; ".join(errors) or "0件")
    return list(merged.values()), errors


# ---------- Zenn ----------

def fetch_zenn(_ctx):
    data = http_json(ZENN_URL)
    items = []
    for a in data.get("articles", [])[:ZENN_LIMIT]:
        url = "https://zenn.dev" + a["path"]
        items.append(
            {
                "id": item_id("zenn", url),
                "source": "zenn",
                "title": a.get("title", ""),
                "url": url,
                "score": a.get("liked_count"),
                "description": "",
                "author": (a.get("user") or {}).get("username", ""),
                "published_at": a.get("published_at"),
            }
        )
    return items, []


# ---------- Hacker News ----------

def fetch_hn(_ctx):
    ids = http_json(HN_TOP_URL)[:HN_LIMIT]
    with ThreadPoolExecutor(max_workers=8) as ex:
        raw_items = list(ex.map(lambda i: http_json(HN_ITEM_URL.format(i)), ids))
    items = []
    for it in raw_items:
        if not it or it.get("type") != "story" or it.get("dead") or it.get("deleted"):
            continue
        url = f"https://news.ycombinator.com/item?id={it['id']}"
        items.append(
            {
                "id": item_id("hn", url),
                "source": "hn",
                "title": it.get("title", ""),
                "url": url,
                "score": it.get("score"),
                "description": "",
                "article_url": it.get("url", ""),
                "comments": it.get("descendants", 0),
            }
        )
    return items, []


# ---------- GitHub Trending ----------

def parse_github_trending(raw):
    text = raw.decode("utf-8", "replace")
    items = []
    for block in re.split(r'<article class="Box-row', text)[1:]:
        m = re.search(r'<h2[^>]*>.*?href="/([^"/?#]+/[^"/?#]+)"', block, re.S)
        if not m:
            continue
        repo = m.group(1)
        desc = re.search(r'<p class="col-9[^"]*">(.*?)</p>', block, re.S)
        lang = re.search(r'itemprop="programmingLanguage">([^<]+)<', block)
        today = re.search(r"([\d,]+)\s+stars?\s+(today|this week|this month)", block)
        total = re.search(r'href="/' + re.escape(repo) + r'/stargazers"[^>]*>.*?([\d,]+)\s*</a>', block, re.S)
        items.append(
            {
                "id": item_id("github", repo),
                "source": "github",
                "title": repo,
                "url": f"https://github.com/{repo}",
                "score": int(today.group(1).replace(",", "")) if today else None,
                "description": _strip_tags(desc.group(1)) if desc else "",
                "language": lang.group(1).strip() if lang else "",
                "stars_total": int(total.group(1).replace(",", "")) if total else None,
            }
        )
    return items


def fetch_github(_ctx):
    raw = http_get(GH_TRENDING_URL)
    items = parse_github_trending(raw)
    if not items:
        raise RuntimeError("0件(ページ構造が変わった可能性)")
    blocks = raw.decode("utf-8", "replace").count('<article class="Box-row')
    warnings = [f"{blocks}件中{len(items)}件しか読めなかった"] if blocks != len(items) else []
    return items, warnings


# ---------- セキュリティブログ ----------

def fetch_security(ctx):
    since = ctx["since"]
    items, errors = [], []
    for name, url in SECURITY_FEEDS.items():
        try:
            entries = parse_feed(http_get(url))
        except Exception as ex:  # noqa: BLE001
            errors.append(f"{name}: {ex}")
            continue
        for e in entries:
            d = _parse_date(e["published_at"])
            if d is None or d <= since:
                continue
            items.append(
                {
                    "id": item_id(f"security_{name}", e["url"]),
                    "source": "security",
                    "blog": name,
                    "title": e["title"],
                    "url": e["url"],
                    "score": None,
                    "description": e["description"],
                    "published_at": e["published_at"],
                }
            )
    if len(errors) == len(SECURITY_FEEDS):
        raise RuntimeError("; ".join(errors))
    return items, errors


FETCHERS = {
    "hatena": fetch_hatena,
    "zenn": fetch_zenn,
    "hn": fetch_hn,
    "github": fetch_github,
    "security": fetch_security,
}


def run(prev_path=None, now=None):
    now = now or datetime.now(timezone.utc)
    since = now - SECURITY_FALLBACK_WINDOW
    if prev_path and Path(prev_path).exists():
        prev = json.loads(Path(prev_path).read_text(encoding="utf-8"))
        since = datetime.fromisoformat(prev["fetched_at"])
    ctx = {"since": since}
    result = {
        "date": now.astimezone(JST).date().isoformat(),
        "fetched_at": now.isoformat(),
        "security_since": since.isoformat(),
        "sources": {},
        "items": [],
    }
    for name, fn in FETCHERS.items():
        try:
            items, warnings = fn(ctx)
            result["sources"][name] = {"ok": True, "count": len(items), "warnings": warnings}
            result["items"].extend(items)
        except Exception as ex:  # noqa: BLE001
            result["sources"][name] = {"ok": False, "count": 0, "error": f"{type(ex).__name__}: {ex}"}
    return result


def previous_file(raw_dir, date):
    """date より前の日付で最新の取得結果。"""
    files = sorted(p for p in Path(raw_dir).glob("*.json") if p.stem < date)
    return files[-1] if files else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default="data/raw", help="取得結果JSONの置き場所(YYYY-MM-DD.json)")
    args = ap.parse_args()
    now = datetime.now(timezone.utc)
    date = now.astimezone(JST).date().isoformat()
    result = run(previous_file(args.raw_dir, date), now)
    out = Path(args.raw_dir) / f"{date}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for name, s in result["sources"].items():
        print(f"{name}: {'ok' if s['ok'] else 'NG'} {s.get('count', 0)} {s.get('error', '')} {s.get('warnings', '')}", file=sys.stderr)
    if not any(s["ok"] for s in result["sources"].values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
