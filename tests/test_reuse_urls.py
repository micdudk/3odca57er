"""Tests for reusing audio addresses from the previous feed. No network: the API is faked.

Run: python3 -m unittest tests/test_reuse_urls.py
"""
import os
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    import requests  # noqa: F401
except ImportError:                      # the tests never touch the network
    import types
    sys.modules["requests"] = types.ModuleType("requests")
import generate_rss_feed as g

DAY = 86400 * 1000
NOW = int(time.time() * 1000)


def episode(number, days_ago, free=True):
    return {"id": str(1000 + number), "title": "Show", "subTitle": f"#{number}", "description": f"opis {number}",
            "descriptionRich": "", "publishedAt": NOW - days_ago * DAY, "isFree": free, "duration": 1800,
            "team": [], "categories": [], "image": ""}


class Fake:
    """The program, its episodes and the gateway, all pretend."""

    def __init__(self):
        self.episodes = [episode(1, 100), episode(2, 50), episode(3, 30), episode(4, 10), episode(5, 1)]
        self.lookups = []
        self.broken = set()          # episode ids the gateway cannot give
        self.listing_ok = True

    def info(self, program_id):
        return {"name": "Show", "desc": "opis", "image": ""}

    def fetch(self, program_id, max_episodes):
        return list(self.episodes), self.listing_ok

    def audio(self, episode_id, auth=None):
        self.lookups.append(episode_id)
        return None if episode_id in self.broken else f"https://cdn.example/{episode_id}.mp3?key=abc"


class Base(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()
        for name, fn in (("get_program_info", self.fake.info), ("fetch_all_episodes_checked", self.fake.fetch), ("get_audio_url", self.fake.audio)):
            old = getattr(g, name)
            setattr(g, name, fn)
            self.addCleanup(setattr, g, name, old)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.out = os.path.join(self.dir.name, "feed.xml")

    def run_once(self, **kwargs):
        self.fake.lookups.clear()
        return g.generate_rss_feed("7", self.out, max_episodes=99999, include_exclusive=kwargs.pop("include_exclusive", True), **kwargs)

    def read(self):
        return open(self.out, "rb").read()

    def urls(self):
        root = ET.parse(self.out).getroot()
        return {i.find("guid").text.split("-")[-1]: i.find("enclosure").get("url") for i in root.iter("item")}


class ReuseTests(Base):
    def test_first_run_asks_for_every_episode(self):
        self.assertTrue(self.run_once())
        self.assertEqual(len(self.fake.lookups), 5)
        self.assertEqual(len(self.urls()), 5)

    def test_second_run_asks_only_for_recent_ones(self):
        self.run_once()
        self.run_once()
        self.assertEqual(sorted(self.fake.lookups), ["1004", "1005"])     # 10 and 1 day old

    def test_the_second_run_gives_exactly_the_same_feed(self):
        self.run_once()
        first = self.read()
        self.run_once()
        self.assertEqual(self.read(), first)

    def test_a_full_refresh_asks_for_all_and_changes_nothing(self):
        self.run_once()
        first = self.read()
        self.run_once(refresh_urls=True)
        self.assertEqual(len(self.fake.lookups), 5)
        self.assertEqual(self.read(), first)

    def test_a_new_episode_is_asked_for_and_added(self):
        self.run_once()
        self.fake.episodes.insert(0, episode(6, 0))
        self.run_once()
        self.assertIn("1006", self.fake.lookups)
        self.assertEqual(len(self.urls()), 6)
        self.assertNotIn("1001", self.fake.lookups)

    def test_old_episodes_come_from_the_old_feed_even_if_the_gateway_is_down(self):
        self.run_once()
        self.fake.broken = {"1001", "1002", "1003", "1004", "1005"}
        self.assertTrue(self.run_once())
        self.assertEqual(len(self.urls()), 5)

    def test_a_recent_episode_the_gateway_fails_for_keeps_its_old_address(self):
        self.run_once()
        before = self.urls()["1005"]
        self.fake.broken = {"1005"}
        self.run_once()
        self.assertEqual(self.urls()["1005"], before)

    def test_an_episode_never_resolved_is_skipped_as_before(self):
        self.fake.broken = {"1005"}
        self.run_once()
        self.assertEqual(sorted(self.urls()), ["1001", "1002", "1003", "1004"])

    def test_an_address_that_changed_for_a_recent_episode_is_taken_over(self):
        self.run_once()
        self.fake.audio_old = self.fake.audio
        self.fake.audio = lambda i, auth=None: (self.fake.lookups.append(i) or f"https://cdn.example/{i}.mp3?key=NEW")
        g.get_audio_url = self.fake.audio
        self.run_once()
        self.assertIn("key=NEW", self.urls()["1005"])
        self.assertIn("key=abc", self.urls()["1001"])         # old ones are left alone

    def test_an_episode_removed_from_the_api_is_dropped_as_before(self):
        self.run_once()
        self.fake.episodes = self.fake.episodes[1:]
        self.run_once()
        self.assertNotIn("1001", self.urls())
        self.assertEqual(len(self.urls()), 4)

    def test_patron_only_episodes_are_still_skipped_when_asked_to(self):
        self.fake.episodes.append(episode(7, 5, free=False))
        self.run_once(include_exclusive=False)
        self.assertNotIn("1007", self.urls())

    def test_a_broken_old_feed_is_just_ignored(self):
        open(self.out, "w").write("<rss><channel><item>")
        self.assertTrue(self.run_once())
        self.assertEqual(len(self.urls()), 5)
        self.assertEqual(len(self.fake.lookups), 5)

    def test_the_cache_is_per_program(self):
        self.run_once()
        self.fake.lookups.clear()
        g.generate_rss_feed("8", self.out, max_episodes=99999, include_exclusive=True)
        self.assertEqual(len(self.fake.lookups), 5)            # another program's old feed gives nothing


class SafetyTests(Base):
    def test_an_incomplete_listing_does_not_overwrite_the_feed(self):
        self.run_once()
        before = self.read()
        self.fake.listing_ok = False
        self.fake.episodes = self.fake.episodes[:2]
        self.assertFalse(self.run_once())
        self.assertEqual(self.read(), before)

    def test_an_empty_listing_does_not_wipe_an_existing_feed(self):
        self.run_once()
        before = self.read()
        self.fake.episodes = []
        self.assertFalse(self.run_once())
        self.assertEqual(self.read(), before)

    def test_no_file_is_made_from_an_incomplete_listing(self):
        self.fake.listing_ok = False
        self.assertFalse(self.run_once())
        self.assertFalse(os.path.exists(self.out))

    def test_a_failed_write_leaves_the_old_feed_and_no_leftovers(self):
        self.run_once()
        before = self.read()
        real = os.replace
        os.replace = lambda *a, **k: (_ for _ in ()).throw(OSError("disk"))
        self.addCleanup(setattr, os, "replace", real)
        with self.assertRaises(OSError):
            self.run_once()
        os.replace = real
        self.assertEqual(self.read(), before)
        self.assertEqual(os.listdir(self.dir.name), ["feed.xml"])


class WhitespaceTests(Base):
    """The API once gave an address with a space at the start (a few old episodes)."""

    def test_spaces_around_an_address_are_removed(self):
        self.fake.audio = lambda i, auth=None: f"  https://cdn.example/{i}.mp3 "
        g.get_audio_url = self.fake.audio
        self.run_once()
        self.assertTrue(all(u == u.strip() and u.startswith("https://") for u in self.urls().values()))

    def test_an_old_feed_with_such_an_address_is_cleaned_when_reused(self):
        self.run_once()
        dirty = self.read().replace(b'url="https://cdn.example/1001.mp3', b'url=" https://cdn.example/1001.mp3')
        open(self.out, "wb").write(dirty)
        self.assertIn(b'url=" https://cdn.example/1001', self.read())
        self.run_once()                                                 # 1001 is old: it comes from the file
        self.assertNotIn(b'url=" https', self.read())
        self.assertTrue(self.urls()["1001"].startswith("https://"))

    def test_an_address_of_only_spaces_counts_as_missing(self):
        self.fake.audio = lambda i, auth=None: "   " if i == "1005" else f"https://cdn.example/{i}.mp3"
        g.get_audio_url = self.fake.audio
        self.run_once()
        self.assertNotIn("1005", self.urls())


class ConfigTests(unittest.TestCase):
    """config.txt: ids, with an optional "# limit N" comment above an id."""

    def load(self, text):
        import generate_all_feeds as a
        path = os.path.join(tempfile.mkdtemp(), "config.txt")
        open(path, "w", encoding="utf-8").write(text)
        self.addCleanup(os.remove, path)
        return a.load_programs(path), a.load_program_ids(path)

    def test_plain_ids_have_no_limit(self):
        programs, ids = self.load("# Gruzja\n185086\n\n# Pikselowe marzenia\n100064080\n")
        self.assertEqual(programs, [("185086", None), ("100064080", None)])
        self.assertEqual(ids, ["185086", "100064080"])

    def test_a_limit_comment_applies_to_the_next_id_only(self):
        programs, _ = self.load("# limit 150\n# Ranek\n26\n\n# Gruzja\n185086\n")
        self.assertEqual(programs, [("26", 150), ("185086", None)])

    def test_the_limit_survives_blank_lines_and_other_comments(self):
        programs, _ = self.load("#limit=150\n\n\n# jakiś komentarz\n26\n")
        self.assertEqual(programs, [("26", 150)])

    def test_nonsense_limits_are_ignored_not_fatal(self):
        programs, _ = self.load("# limit abc\n26\n# limit 0\n27\n# limit -5\n28\n# limit\n29\n")
        self.assertEqual(programs, [("26", None), ("27", None), ("28", None), ("29", None)])

    def test_a_limit_at_the_end_with_no_id_is_ignored(self):
        programs, _ = self.load("26\n# limit 150\n")
        self.assertEqual(programs, [("26", None)])

    def test_the_old_reader_would_still_see_every_id(self):
        # the limit is only a comment: what reads ids line by line and keeps the digits loses nothing
        _, ids = self.load("# limit 150\n26\n# limit 150\n27\n185086\n")
        self.assertEqual(ids, ["26", "27", "185086"])

    def test_a_trailing_comment_after_an_id_does_not_break_it(self):
        programs, _ = self.load("26   \n  27\t\n")
        self.assertEqual(programs, [("26", None), ("27", None)])


class LimitTests(Base):
    def test_a_limited_feed_has_the_newest_episodes_as_the_api_lists_them(self):
        self.fake.episodes = list(reversed(self.fake.episodes))          # the API: newest first
        self.fake.fetch = lambda program_id, max_episodes: (list(self.fake.episodes)[:max_episodes], True)
        g.fetch_all_episodes_checked = self.fake.fetch
        self.assertTrue(g.generate_rss_feed("7", self.out, max_episodes=3, include_exclusive=True))
        self.assertEqual(sorted(self.urls()), ["1003", "1004", "1005"])

    def test_the_older_ones_of_an_earlier_longer_feed_drop_out_and_cost_nothing(self):
        self.fake.episodes = list(reversed(self.fake.episodes))
        self.fake.fetch = lambda program_id, max_episodes: (list(self.fake.episodes)[:max_episodes], True)
        g.fetch_all_episodes_checked = self.fake.fetch
        g.generate_rss_feed("7", self.out, max_episodes=99999, include_exclusive=True)
        self.fake.lookups.clear()
        g.generate_rss_feed("7", self.out, max_episodes=3, include_exclusive=True)
        self.assertEqual(len(self.urls()), 3)
        self.assertEqual(sorted(self.fake.lookups), ["1004", "1005"])        # only the recent ones are asked again

    def test_the_limit_to_use_is_the_smaller_one(self):
        import generate_all_feeds as a
        self.assertEqual(a.episodes_to_fetch(99999, 150), 150)
        self.assertEqual(a.episodes_to_fetch(99999, None), 99999)
        self.assertEqual(a.episodes_to_fetch(50, 150), 50)
        self.assertEqual(a.episodes_to_fetch(50, None), 50)


class SlugTests(unittest.TestCase):
    """File names of feeds: Radio 2.0 only takes letters, digits, _ and -."""

    def setUp(self):
        import generate_all_feeds as a
        self.slugify = a.slugify

    def test_names_of_the_feeds_that_exist_do_not_change(self):
        for name, slug in [("Chore sąsiadów sny", "chore_sasiadow_sny"), ("Zielony Żoliborz", "zielony_zoliborz"),
                           ("Life guru - otwórz oczy", "life_guru_otworz_oczy"), ("Plac na rozdrożu", "plac_na_rozdrozu"),
                           ("Wierność w stereo", "wiernosc_w_stereo"), ("369", "369"), ("RecordStore", "recordstore"),
                           ("Pewnego razu... w Łodzi", "pewnego_razu_w_lodzi"), ("Spiskowa teoria wszystkiego", "spiskowa_teoria_wszystkiego")]:
            self.assertEqual(self.slugify(name), slug, name)

    def test_other_accents_become_plain_letters(self):
        self.assertEqual(self.slugify("Caffè Matte"), "caffe_matte")
        self.assertEqual(self.slugify("Café Münster"), "cafe_munster")

    def test_the_result_is_always_ascii_letters_digits_and_underscores(self):
        for name in ["3-5-7 Start!", "Merde! Znowu Francja", 'Radiowy dom wypoczynkowy "Czarna Helena"', "Głośni jak miłość", "Cool Kid of Jazz"]:
            self.assertRegex(self.slugify(name), r"^[a-z0-9_]+$", name)


if __name__ == "__main__":
    unittest.main()
