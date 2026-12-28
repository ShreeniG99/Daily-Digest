"""Offline regression tests: python -m unittest discover tests"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from scripts import editor, publish, rank, run, store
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
                                    (publish, "ARCHIVE_JSON", root / "archive.json"),
                                    (publish, "DAYS_DIR", root / "days"),
                                    (publish, "ROOT", root),
                                    (publish, "VOTES_JSON", root / "votes.json")]:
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

    # ---- editor
    def editor(self, *replies):
        """An Editor whose model returns the given replies in order."""
        out = [r if isinstance(r, (str, Exception)) else json.dumps(r) for r in replies]
        client = mock.Mock()
        client.models.generate_content.side_effect = [
            r if isinstance(r, Exception) else mock.Mock(text=r) for r in out]
        p = mock.patch.object(editor.time, "sleep")
        p.start()
        self.addCleanup(p.stop)
        return editor.Editor(client, "owner")

    def test_rubric_score_beats_keywords_and_drops_weak_items(self):
        self.cfg["digest"]["limits"] = {"news": 3}
        for i, title in enumerate(["keyword stuffed gossip", "solid engineering story",
                                   "same engineering story elsewhere"]):
            store.upsert_item(item(title, f"https://n/{i}", source=f"S{i}", score=9 - i))
        ed = self.editor({"scores": {"0": {"score": 2}, "1": {"score": 8, "reason": "r"},
                                     "2": {"score": 7}, "99": {"score": 9}, "x": 1},
                          "duplicates": [[1, 2], [0, "a"], "junk"]})
        stats = {}
        got = publish.select_today(self.cfg, ed, stats)
        self.assertEqual([d["title"] for d in got], ["solid engineering story"])
        self.assertEqual([a["source"] for a in got[0]["also"]], ["S2"])
        self.assertEqual(stats["considered"], 3)

    def test_failed_judging_falls_back_to_keyword_order(self):
        self.cfg["digest"]["limits"] = {"news": 3}
        store.upsert_item(item("first story", "https://n/1", score=2))
        store.upsert_item(item("second story", "https://n/2", score=1))
        got = publish.select_today(self.cfg, self.editor(*["not json"] * 4))
        self.assertEqual([d["title"] for d in got], ["first story", "second story"])

    def test_pinned_repo_appears_once_when_judged(self):
        self.cfg["digest"]["limits"] = {"repo": 3}
        store.upsert_item(item("INCF/tool", "https://g/1", kind="repo", author="INCF"))
        got = publish.select_today(self.cfg, self.editor({"scores": {"0": {"score": 1}}}))
        self.assertEqual([d.get("ai_score") for d in got], [1])

    def test_quota_exhaustion_stops_calling(self):
        ed = self.editor(*[RuntimeError("429 RESOURCE_EXHAUSTED")] * 4)
        self.assertIsNone(ed.ask("a"))
        self.assertIsNone(ed.ask("b"))
        self.assertEqual(ed.client.models.generate_content.call_count, 4)

    def test_writer_reads_article_and_retries_missing_items(self):
        a, b = ({"id": x, "kind": "news", "title": x, "source": "S", "url": f"https://n/{x}",
                 "raw_text": ""} for x in "ab")
        ed = self.editor({"0": {"summary": "A.", "try": "t", "background": ["bad type"]}},
                         {"0": {"summary": "B."}})
        with mock.patch.object(editor, "article_text", return_value="FULL ARTICLE"):
            self.assertEqual(ed.write([a, b], []), 2)
        self.assertEqual((a["summary"], a["try"], b["summary"]), ("A.", "t", "B."))
        self.assertNotIn("background", a)
        prompt = ed.client.models.generate_content.call_args_list[0].kwargs["contents"]
        self.assertIn("FULL ARTICLE", prompt)

    def test_archive_items_without_shown_on_do_not_crash_the_writer(self):
        old = {"id": "old", "title": "Nvidia ships Blackwell chips"}
        got = editor.earlier_coverage({"id": "new", "title": "Nvidia delays Blackwell"}, [old])
        self.assertEqual(got, [{"shown_on": "", "title": old["title"]}])

    def test_brief_links_resolve_to_item_ids(self):
        ed = self.editor({"headline": "H", "text": "See [x](#0) and [y](#7).", "todo": "T"})
        out = ed.brief([{"id": "abc", "kind": "news", "title": "t"}])
        self.assertEqual(out["text"], "See [x](#abc) and y.")

    # ---- votes, permanent days
    def test_votes_reach_the_judge_as_titles(self):
        a, b = item("Liked story", "https://n/1"), item("Disliked story", "https://n/2")
        publish.save_day({"items": [publish._to_dict(a), publish._to_dict(b)]})
        publish.VOTES_JSON.write_text(json.dumps({"votes": {
            a.id: {"v": 1, "ts": 1}, b.id: {"v": -1, "ts": 2}, "0" * 16: {"v": 1, "ts": 3}}}))
        taste = publish.load_taste()
        self.assertEqual(taste, {"liked": ["Liked story (news, A)"],
                                 "disliked": ["Disliked story (news, A)"]})
        ed = self.editor({"scores": {}})
        ed.taste = taste
        ed.judge("news", [publish._to_dict(item("New", "https://n/3"))])
        self.assertIn("Disliked story", ed.client.models.generate_content.call_args.kwargs["contents"])

    def test_unreadable_votes_do_not_break_the_build(self):
        self.assertEqual(publish.load_taste(), {})
        for bad in ("nope", "[]", '{"votes": {"a": 1}}'):
            publish.VOTES_JSON.write_text(bad)
            self.assertEqual(publish.load_taste(), {}, bad)

    def test_kept_day_drops_audio_and_covered_source_text(self):
        full = {"id": "a", "title": "t", "summary": "s", "raw_text": "long", "audio": "x.mp3"}
        bare = {"id": "b", "title": "t", "raw_text": "only text"}
        self.assertEqual(publish.save_day({"items": [full, bare]}), [publish._today()])
        kept = json.loads((publish.DAYS_DIR / f"{publish._today()}.json").read_text())["items"]
        self.assertEqual(kept, [{"id": "a", "title": "t", "summary": "s"}, bare])
        self.assertIn("audio", full)

    def test_found_time_replaces_misleading_dates(self):
        due = item("Hack", "https://h/1", kind="opportunity", extra={"deadline": "2027-01-20"})
        due.fetched_ts = 123.0
        self.assertEqual(publish._to_dict(due)["found_ts"], 123.0)
        self.assertNotIn("found_ts", publish._to_dict(item("N", "https://n/1")))

    def test_every_published_kind_has_a_policy(self):
        for kind in self.cfg["digest"]["limits"]:
            self.assertTrue(all(editor._policy(kind)), kind)


if __name__ == "__main__":
    unittest.main()
