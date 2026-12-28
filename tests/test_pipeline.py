"""Offline regression tests: python -m unittest discover tests"""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from scripts import publish, rank, run, store
from scripts.adapters import news_rss, papers
from scripts.adapters.opportunities import _parse_devpost_deadline
from scripts.schema import Item

DAY = 86400


def item(title, url, kind="news", source="A", age=0.5, **kw):
    return Item(kind=kind, source=source, title=title, url=url,
                published_ts=time.time() - age * DAY, **kw)


def response(json=None, content=b""):
    return mock.Mock(json=lambda: json, content=content, status_code=200)


class PipelineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for target, attr, value in [(store, "DB_PATH", root / "t.db"),
                                    (publish, "ARCHIVE_JSON", root / "archive.json")]:
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        store.init_db()
        self.cfg = run.load_config()

    def titles(self):
        return [d["title"] for d in publish.select_today(self.cfg)]

    # ---- adapters
    def test_openalex_null_source(self):
        work = {"display_name": "T", "primary_location": {"source": None}}
        with mock.patch.object(papers.requests, "get",
                               return_value=response({"results": [work]})):
            self.assertEqual(papers.PapersAdapter()._openalex("x", None)[0]["venue"], "")

    def test_semantic_scholar_and_europepmc_return_records(self):
        with mock.patch.object(papers, "_get", return_value=response({"data": [{"title": "S"}]})):
            self.assertEqual(len(papers.PapersAdapter()._semantic_scholar("x")), 1)
        payload = {"resultList": {"result": [{"title": "E", "doi": "1/2"}]}}
        with mock.patch.object(papers, "_get", return_value=response(payload)):
            self.assertEqual(len(papers.PapersAdapter()._europepmc("x")), 1)

    def test_google_news_uses_real_publisher(self):
        date = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime())
        rss = (f"<rss version='2.0'><channel><title>q - Google News</title><item>"
               f"<title>Big launch - The Hindu</title><link>https://n/1</link>"
               f"<pubDate>{date}</pubDate><source url='https://h'>The Hindu</source>"
               f"</item></channel></rss>").encode()
        cfg = {"news": {"google_news": {"queries": ["AI"], "country": "IN"}}}
        with mock.patch.object(news_rss.requests, "get",
                               return_value=response(content=rss)) as get:
            got = news_rss.NewsRSSAdapter().fetch(cfg, {"since_ts": 0})
        self.assertEqual((got[0].title, got[0].source), ("Big launch", "The Hindu"))
        self.assertIn("ceid=IN%3Aen", get.call_args.args[0])

    def test_devpost_same_month_range(self):
        self.assertEqual(_parse_devpost_deadline("Nov 23 - 30, 2026"),
                         _parse_devpost_deadline("Nov 01 - Nov 30, 2026"))

    def test_one_crashing_adapter_does_not_stop_the_rest(self):
        ran = []

        def fake(kind, cfg, since):
            if kind == "papers":
                raise RuntimeError("boom")
            ran.append(kind)
        with mock.patch.object(run, "run_kind", fake), \
                mock.patch.object(run, "export_items"), \
                mock.patch.object(run, "_notify_local"), \
                mock.patch.object(sys, "argv", ["run", "all"]), \
                mock.patch("traceback.print_exc"), \
                self.assertRaises(SystemExit) as exit_:
            run.main()
        self.assertIn("papers", str(exit_.exception))
        self.assertEqual(ran, [k for k in run.KINDS if k != "papers"])

    # ---- store / rank
    def test_same_story_elsewhere_counts_as_coverage(self):
        first = item("OpenAI releases GPT-9 to all free users", "https://a/1")
        self.assertTrue(store.upsert_item(first))
        for _ in range(2):  # a rerun must not double count
            self.assertFalse(store.upsert_item(
                item("OpenAI releases GPT-9 to all free users today", "https://b/1", source="B")))
        stored = store.get(first.id)
        self.assertEqual([a["source"] for a in stored.extra["also"]], ["B"])
        self.assertAlmostEqual(rank.score_item(stored, self.cfg),
                               rank.score_item(first, self.cfg) + 1, places=3)

    def test_popularity_needs_relevance(self):
        off_topic = item("A pixel map of the bay", "https://a/1", extra={"points": 900})
        self.assertLess(rank.score_item(off_topic, self.cfg), 1)
        on_topic = item("New LLM paper", "https://a/2", extra={"points": 900})
        self.assertGreater(rank.score_item(on_topic, self.cfg), 8)

    def test_sharing_one_company_name_is_not_a_duplicate(self):
        store.upsert_item(item("OpenAI is hiring for a new research team", "https://a/1"))
        self.assertTrue(store.upsert_item(
            item("OpenAI faces lawsuit from several large newspapers", "https://a/2")))

    # ---- digest selection
    def test_old_high_scorer_loses_to_fresh_item(self):
        store.upsert_item(item("stale keyword stuffed story", "https://a/1", age=160, score=99))
        store.upsert_item(item("fresh modest story", "https://a/2", score=1))
        self.assertEqual(self.titles(), ["fresh modest story"])

    def test_open_opportunity_shown_until_deadline(self):
        for title, age in [("open hackathon", -20), ("closed hackathon", 3)]:
            store.upsert_item(item(title, f"https://o/{title}", kind="opportunity", age=age,
                                   extra={"deadline": "x"}))
        self.assertEqual(self.titles(), ["open hackathon"])

    def test_not_repeated_next_day_but_stable_same_day(self):
        store.upsert_item(item("some story", "https://a/1"))
        archive = publish.merge_archive([], publish.select_today(self.cfg))
        with mock.patch.object(publish, "load_archive", return_value=archive):
            self.assertEqual(self.titles(), ["some story"])
            archive[0]["shown_on"] = "2020-01-01"
            self.assertEqual(self.titles(), [])

    def test_source_cap_is_soft(self):
        self.cfg["digest"]["limits"] = {"youtube": 4}
        for i in range(5):
            store.upsert_item(item(f"loud {i}", f"https://y/{i}", kind="youtube",
                                   source="Loud", score=50))
        store.upsert_item(item("quiet", "https://y/q", kind="youtube", source="Quiet", score=1))
        got = [d["source"] for d in publish.select_today(self.cfg)]
        self.assertEqual((got.count("Loud"), got.count("Quiet")), (3, 1))


if __name__ == "__main__":
    unittest.main()
