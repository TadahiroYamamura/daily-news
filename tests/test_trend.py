import json
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "trend"))

import fetch  # noqa: E402
import report  # noqa: E402

HATENA_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
 xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:hatena="http://www.hatena.ne.jp/info/xmlns#">
<item rdf:about="https://example.com/a"><title>記事A</title><link>https://example.com/a</link>
<description>説明A</description><dc:date>2026-12-12T10:00:00+09:00</dc:date>
<hatena:bookmarkcount>312</hatena:bookmarkcount></item>
<item rdf:about="https://zenn.dev/u/articles/x"><title>Zenn記事</title><link>https://zenn.dev/u/articles/x</link>
<hatena:bookmarkcount>50</hatena:bookmarkcount></item>
</rdf:RDF>""".encode()

HATENA_HTML = """<div class="entrylist-contents-main">
<h3 class="entrylist-contents-title"><a href="https://example.com/a" title="記事A" class="js-keyboard-openable">記事A</a></h3>
<p class="entrylist-contents-description">説明 <b>A</b></p>
<span class="entrylist-contents-users"><a href="/entry/s/example.com/a"><span>400</span> users</a></span>
</div>
<div class="entrylist-contents-main">
<h3 class="entrylist-contents-title"><a href="https://example.com/c" title="記事C">記事C</a></h3>
<span class="entrylist-contents-users"><a href="/entry/s/example.com/c"><span>1,234</span> users</a></span>
</div>""".encode()

RSS2 = """<rss version="2.0"><channel>
<item><title>New vuln</title><link>https://sec.example/new</link><pubDate>Sat, 12 Dec 2026 20:00:00 GMT</pubDate></item>
<item><title>Old post</title><link>https://sec.example/old</link><pubDate>Mon, 07 Dec 2026 10:00:00 GMT</pubDate></item>
</channel></rss>""".encode()

GH_HTML = """<article class="Box-row">
<h2 class="h3 lh-condensed">
<svg></svg>
<a data-view-component="true" href="/octo/tool" class="Link">octo / tool</a></h2>
<p class="col-9 color-fg-muted my-1 tmp-pr-4">A &amp; B tool</p>
<span itemprop="programmingLanguage">TypeScript</span>
<a href="/octo/tool/stargazers" class="Link"> <svg></svg> 12,345 </a>
<span class="d-inline-block float-sm-right"><svg></svg> 1,024 stars today </span>
</article>""".encode()


class FetchTest(unittest.TestCase):
    def test_parse_hatena_rss(self):
        e = fetch.parse_feed(HATENA_RSS)
        self.assertEqual(e[0]["bookmarkcount"], 312)
        self.assertEqual(e[0]["url"], "https://example.com/a")
        self.assertTrue(e[0]["published_at"].startswith("2026-12-12T10:00"))

    def test_parse_hatena_html(self):
        e = fetch.parse_hatena_html(HATENA_HTML)
        self.assertEqual([(x["url"], x["bookmarkcount"]) for x in e], [("https://example.com/a", 400), ("https://example.com/c", 1234)])
        self.assertEqual(e[0]["description"], "説明 A")

    def test_hatena_merges_categories_and_keeps_max(self):
        def get(url):
            return HATENA_RSS if url.endswith(".rss") else HATENA_HTML
        with mock.patch.object(fetch, "http_get", get):
            items, errors = fetch.fetch_hatena({})
        a = next(i for i in items if i["url"] == "https://example.com/a")
        self.assertEqual(a["score"], 400)
        self.assertEqual(len(a["hatena_categories"]), 6)
        self.assertEqual(errors, [])

    def test_github_trending(self):
        [r] = fetch.parse_github_trending(GH_HTML)
        self.assertEqual((r["title"], r["score"], r["language"], r["stars_total"], r["description"]),
                         ("octo/tool", 1024, "TypeScript", 12345, "A & B tool"))

    def test_security_only_new_since_previous(self):
        ctx = {"since": datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc)}
        with mock.patch.object(fetch, "http_get", lambda url: RSS2):
            items, _ = fetch.fetch_security(ctx)
        self.assertEqual({i["url"] for i in items}, {"https://sec.example/new"})

    def test_one_failing_source_is_recorded(self):
        def boom(_ctx):
            raise OSError("blocked")
        with mock.patch.dict(fetch.FETCHERS, {"hatena": boom, "zenn": lambda c: ([], []), "hn": lambda c: ([], []),
                                             "github": lambda c: ([], []), "security": lambda c: ([], [])}, clear=True):
            r = fetch.run(now=datetime(2026, 12, 12, 21, 0, tzinfo=timezone.utc))
        self.assertFalse(r["sources"]["hatena"]["ok"])
        self.assertTrue(r["sources"]["zenn"]["ok"])
        self.assertEqual(r["date"], "2026-12-13")

    def test_previous_file_skips_today(self):
        d = Path("/tmp/trend_prev"); d.mkdir(exist_ok=True)
        for n in ["2026-12-11", "2026-12-12", "2026-12-13"]:
            (d / f"{n}.json").write_text("{}")
        self.assertEqual(fetch.previous_file(d, "2026-12-13").stem, "2026-12-12")
        self.assertIsNone(fetch.previous_file(d, "2026-12-11"))


def raw_fixture():
    items = [
        {"id": "hatena-1", "source": "hatena", "title": "記事A", "url": "https://example.com/a", "score": 400, "description": "説明A"},
        {"id": "hatena-2", "source": "hatena", "title": "Zenn記事", "url": "https://zenn.dev/u/articles/x", "score": 50, "description": ""},
        {"id": "zenn-1", "source": "zenn", "title": "Zenn記事", "url": "https://zenn.dev/u/articles/x", "score": 90, "description": ""},
        {"id": "zenn-2", "source": "zenn", "title": "別の記事", "url": "https://zenn.dev/u/articles/y", "score": 10, "description": ""},
        {"id": "hn-1", "source": "hn", "title": "Show HN: x|y", "url": "https://news.ycombinator.com/item?id=1", "score": 300, "description": ""},
        {"id": "github-1", "source": "github", "title": "octo/tool", "url": "https://github.com/octo/tool", "score": 1024, "description": "A tool", "language": "TypeScript"},
        {"id": "sec-1", "source": "security", "blog": "aikido", "title": "npm worm", "url": "https://sec.example/new", "score": None, "description": "", "published_at": "2026-12-12T20:00:00+00:00"},
    ]
    sources = {s: {"ok": True, "count": 1, "warnings": []} for s in ["hatena", "zenn", "hn", "github", "security"]}
    sources["hatena"]["warnings"] = ["エンジニア: HTTP Error 503"]
    return {"date": "2026-12-13", "fetched_at": "2026-12-12T21:20:00+00:00", "sources": sources, "items": items}


def scores_fixture():
    return {"scores": {
        "hatena-1": {"interest": 3, "category": "AI", "memo": "メモA"},
        "hatena-2": {"interest": 1, "category": "技術一般", "memo": ""},
        "zenn-2": {"interest": 2, "category": "OSS", "memo": "メモZ"},
        "hn-1": {"interest": 2, "category": "OSS", "memo": "メモ|HN", "title_ja": "HNで紹介: x|y"},
        "github-1": {"interest": 3, "category": "JS/TS", "memo": "メモG", "title_ja": "octo/tool", "desc_ja": "道具"},
        "sec-1": {"interest": 3, "category": "セキュリティ", "memo": "サプライチェーン", "title_ja": "npmワーム"},
    }}


class ReportTest(unittest.TestCase):
    def test_render(self):
        prev = {"items": [{"url": "https://example.com/a"}]}
        files = report.render(raw_fixture(), scores_fixture()["scores"], prev)
        self.assertEqual(set(files), {"trend.md", "hatena.md", "zenn.md", "hn.md", "github.md", "security.md"})
        summary, hatena = files["trend.md"], files["hatena.md"]
        self.assertIn("1. [記事A](https://example.com/a) (400 users) (継続) ★★★ - 説明A", hatena)
        self.assertIn("(Zennでも人気)", hatena)
        self.assertNotIn("zenn.dev/u/articles/x", files["zenn.md"])
        self.assertIn("| [HNで紹介: x\\|y](https://news.ycombinator.com/item?id=1) | 300pt | ★★ | OSS | メモ\\|HN |", summary)
        self.assertIn("| [octo/tool](https://github.com/octo/tool) | +1024 stars | TypeScript | ★★★ | メモG |", summary)
        self.assertIn("- [npmワーム](https://sec.example/new) (aikido, 2026-12-12) - サプライチェーン", summary)
        self.assertIn("全2件: hatena.md", summary)
        self.assertIn("はてブIT（一部）: エンジニア: HTTP Error 503", summary)
        self.assertNotIn("説明A", summary)
        self.assertTrue(summary.startswith("---\ndate: 2026-12-13\nkind: summary\n"))

    def test_validate_reports_problems(self):
        items, _ = report.visible_items(raw_fixture())
        bad = scores_fixture()["scores"]
        del bad["hn-1"]["title_ja"]
        bad["zenn-2"]["interest"] = 5
        bad["ghost"] = {}
        errs = report.validate(items, bad)
        self.assertEqual(len(errs), 3, errs)

    def test_cli_roundtrip(self):
        tmp = Path(self.id().replace(".", "_"))
        tmp = Path("/tmp") / tmp
        tmp.mkdir(exist_ok=True)
        (tmp / "raw.json").write_text(json.dumps(raw_fixture()), encoding="utf-8")
        (tmp / "scores.json").write_text(json.dumps(scores_fixture()), encoding="utf-8")
        todo = json.loads(subprocess.check_output([sys.executable, str(ROOT / "trend/report.py"), "todo", str(tmp / "raw.json")]))
        self.assertEqual(len(todo["items"]), 6)
        subprocess.check_call([sys.executable, str(ROOT / "trend/report.py"), "render", str(tmp / "raw.json"), str(tmp / "scores.json"), "--out-dir", str(tmp / "out")])
        self.assertIn("# トレンドネタ: 2026-12-13", (tmp / "out" / "trend.md").read_text(encoding="utf-8"))
        self.assertTrue((tmp / "out" / "security.md").exists())


if __name__ == "__main__":
    unittest.main()
