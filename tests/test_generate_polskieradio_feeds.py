"""Tests for generate_polskieradio_feeds.py. No network: the site is faked.

Run: python3 -m unittest tests/test_generate_polskieradio_feeds.py
"""
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import generate_polskieradio_feeds as g

ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


def official(items, title="Goście Dwójki"):
    """A feed as Polish Radio serves it: newest first."""
    body = "".join(
        '<item><title>%s</title><description><![CDATA[Opis <b>%d</b>]]></description>'
        '<link>https://cdn6.polskieradio.pl/a%d.mp3</link>'
        '<guid isPermaLink="false">%s</guid><pubDate>%s</pubDate>%s%s</item>' % (
            "Odcinek %d" % n, n, n, guid if guid is not None else "https://cdn6.polskieradio.pl/a%d.mp3" % n, date,
            ('<enclosure url="%s" length="1000" type="audio/mpeg" />' % url) if url else "",
            '<itunes:duration>891</itunes:duration>')
        for n, date, guid, url in items)
    return ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">'
            '<channel><title>%s</title><link>https://www.polskieradio.pl/podcasty/goscie-dwojki</link>'
            '<description><![CDATA[O gościach]]></description><language>pl</language>'
            '<itunes:author>Polskie Radio</itunes:author><itunes:image href="https://cdn6.polskieradio.pl/okladka.png"/>'
            '<itunes:category text="Society &amp; Culture"/>%s</channel></rss>' % (title, body)).encode("utf-8")


def eps(count, start=1):
    return [(n, "%s, %02d Dec 2026 07:30:00 GMT" % (("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[(n - 1) % 7], 28 - n), None,
             "https://cdn6.polskieradio.pl/a%d.mp3" % n) for n in range(start, start + count)]


PODCAST = {"id": "be9281e7-f38a-4ad7-b1cb-4a13cc038342", "title": "Goście Dwójki", "slug": "goscie-dwojki", "station": "dwojka"}


class Build(unittest.TestCase):
    def build(self, data, limit=200):
        out = g.build_feed(data, PODCAST, limit)
        return None if out is None else ET.fromstring(out)

    def test_channel_like_the_357_feeds(self):
        root = self.build(official(eps(3)))
        channel = root.find("channel")
        self.assertEqual(channel.findtext("title"), "Goście Dwójki")
        self.assertEqual(channel.findtext("link"), "https://www.polskieradio.pl/podcasty/goscie-dwojki")
        self.assertEqual(channel.findtext("language"), "pl")
        self.assertEqual(channel.find(ITUNES + "image").get("href"), "https://cdn6.polskieradio.pl/okladka.png")
        self.assertEqual(channel.findtext(ITUNES + "author"), "Polskie Radio")
        self.assertEqual(channel.findtext("generator"), "polskieradio_podcasts")

    def test_the_station_is_named_in_the_channel(self):
        for station, name in (("trojka", "Trójka"), ("dwojka", "Dwójka"), ("czworka", "Czwórka")):
            root = ET.fromstring(g.build_feed(official(eps(1)), dict(PODCAST, station=station), 200))
            self.assertEqual(root.find("channel").findtext("category"), name)

    def test_without_a_known_station_no_category(self):
        root = ET.fromstring(g.build_feed(official(eps(1)), {"id": "x", "title": "T", "slug": "t"}, 200))
        self.assertIsNone(root.find("channel").find("category"))

    def test_items_have_what_the_player_needs(self):
        item = self.build(official(eps(2))).find("channel").findall("item")[0]
        self.assertEqual(item.findtext("title"), "Odcinek 1")
        self.assertEqual(item.find("enclosure").get("url"), "https://cdn6.polskieradio.pl/a1.mp3")
        self.assertEqual(item.find("enclosure").get("type"), "audio/mpeg")
        self.assertEqual(item.findtext("guid"), "https://cdn6.polskieradio.pl/a1.mp3")
        self.assertEqual(item.findtext(ITUNES + "duration"), "891")
        self.assertTrue(item.findtext("pubDate").endswith("GMT"))
        self.assertEqual(item.findtext("description"), "Opis <b>1</b>")

    def test_only_the_newest_episodes_up_to_the_limit(self):
        items = self.build(official(eps(10)), limit=4).find("channel").findall("item")
        self.assertEqual([i.findtext("title") for i in items], ["Odcinek 1", "Odcinek 2", "Odcinek 3", "Odcinek 4"])

    def test_oldest_last_even_when_the_site_sends_them_unordered(self):
        data = official(list(reversed(eps(5))))
        items = self.build(data, limit=3).find("channel").findall("item")
        self.assertEqual([i.findtext("title") for i in items], ["Odcinek 1", "Odcinek 2", "Odcinek 3"])

    def test_an_episode_without_audio_is_left_out_and_a_missing_guid_is_the_audio_address(self):
        data = official([(1, "Tue, 15 Dec 2026 07:30:00 GMT", None, ""), (2, "Mon, 14 Dec 2026 07:30:00 GMT", "", "https://cdn6.polskieradio.pl/a2.mp3")])
        items = self.build(data).find("channel").findall("item")
        self.assertEqual([i.findtext("title") for i in items], ["Odcinek 2"])
        self.assertEqual(items[0].findtext("guid"), "https://cdn6.polskieradio.pl/a2.mp3")

    def test_audio_that_is_not_https_is_left_out(self):
        data = official([(1, "Tue, 15 Dec 2026 07:30:00 GMT", None, "http://cdn6.polskieradio.pl/a1.mp3")])
        self.assertIsNone(self.build(data))

    def test_nothing_usable_gives_nothing(self):
        self.assertIsNone(g.build_feed(b"", PODCAST, 200))                       # a podcast without a feed answers with nothing
        self.assertIsNone(g.build_feed(b"<html>nie ma</html>", PODCAST, 200))
        self.assertIsNone(g.build_feed(b"<rss><channel>", PODCAST, 200))          # broken
        self.assertIsNone(self.build(official([])))                                # no episodes


def page_of(episodes, total=1, current=1):
    """A page of a podcast on the site: the data sits in script tags."""
    import json
    payload = "7:" + json.dumps({"currentPage": current, "totalPages": total}) + "\n8:" + json.dumps({"items": episodes}, ensure_ascii=False)
    return "<html>" + "".join('<script>self.__next_f.push([1,%s])</script>' % json.dumps(c) for c in (payload[:len(payload) // 2], payload[len(payload) // 2:])) + "</html>"


def ep(n, audio="a", day=28, seconds=8105):
    return {"id": "e0000000-0000-4000-8000-%012d" % n, "title": "Odcinek %d" % n, "description": "Opis %d" % n, "audioDuration": seconds,
            "slug": "odc-%d" % n, "publishDate": "2026-11-%02dT13:00:00+01:00" % day, "externalAudioId": "a000000%d-0000-4000-8000-000000000000" % n,
            "externalVideoId": None}


MUSIC = {"id": "f13aa167-6cb8-4a5a-b9a4-0ca86d28a055", "title": "Trójkowy Ekspres", "slug": "trojkowy-ekspres", "station": "trojka",
         "category": "Muzyka", "description": "Muzyczny magazyn", "image": "https://cdn6.polskieradio.pl/cdn/x/img.jpg"}


class Scraped(unittest.TestCase):
    def build(self, episodes, limit=200, podcast=MUSIC):
        return ET.fromstring(g.build_scraped_feed(podcast, [
            {"id": e["id"], "title": e["title"], "description": e["description"], "seconds": e["audioDuration"],
             "published": e["publishDate"], "audio": e["externalAudioId"]} for e in episodes], limit))

    def test_a_feed_like_the_others(self):
        root = self.build([ep(1, day=28), ep(2, day=21)])
        channel = root.find("channel")
        self.assertEqual(channel.findtext("title"), "Trójkowy Ekspres")
        self.assertEqual(channel.findtext("description"), "Muzyczny magazyn")
        self.assertEqual(channel.findtext("category"), "Trójka")
        self.assertEqual(channel.findtext("generator"), "polskieradio_podcasts")
        self.assertEqual(channel.find(ITUNES + "image").get("href"), "https://cdn6.polskieradio.pl/cdn/x/img.jpg")
        first = channel.findall("item")[0]
        self.assertEqual(first.findtext("title"), "Odcinek 1")
        self.assertEqual(first.find("enclosure").get("url"), "https://cdn6.polskieradio.pl/cms/dev/audio/all/a0000001-0000-4000-8000-000000000000/audio.mp3")
        self.assertEqual(first.findtext("guid"), first.find("enclosure").get("url"))
        self.assertEqual(first.findtext(ITUNES + "duration"), "8105")
        self.assertEqual(first.findtext("pubDate"), "Sat, 28 Nov 2026 12:00:00 GMT")

    def test_newest_first_and_limited(self):
        items = self.build([ep(1, day=10), ep(2, day=28), ep(3, day=20)], limit=2).find("channel").findall("item")
        self.assertEqual([i.findtext("title") for i in items], ["Odcinek 2", "Odcinek 3"])

    def test_no_episodes_gives_nothing(self):
        self.assertIsNone(g.build_scraped_feed(MUSIC, [], 200))


class UpdateScraped(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        g.BACKOFF = 0
        self.pages = {MUSIC["slug"]: [page_of([ep(1, day=28), ep(2, day=21)], total=2, current=1), page_of([ep(3, day=14)], total=2, current=2)]}
        self.empty_feed = {MUSIC["id"]: b""}

    def fetch(self, url, limit=None):
        if "/podcasty/" in url:
            slug = url.split("/podcasty/")[1].split("?")[0]
            number = int(url.split("page=")[1]) if "page=" in url else 1
            if slug not in self.pages:
                raise IOError("404")
            return 200, self.pages[slug][number - 1].encode("utf-8")
        return 200, self.empty_feed.get(url.rsplit("/", 1)[1], b"")

    def run_update(self, podcasts=None, **options):
        options.setdefault("exists", lambda url: True)
        return g.update(self.out, podcasts or [MUSIC], self.fetch, 200, pause=0, log=lambda text: None, **options)

    def test_a_music_podcast_without_a_feed_is_read_from_its_pages(self):
        stats = self.run_update()
        self.assertEqual((stats["scraped"], stats["nofeed"], stats["failed"]), (1, 0, 0))
        items = ET.parse(self.out / "trojkowy_ekspres.xml").getroot().find("channel").findall("item")
        self.assertEqual(len(items), 3)                      # from both pages

    def test_another_category_without_a_feed_stays_without(self):
        stats = self.run_update([dict(MUSIC, category="Kultura")])
        self.assertEqual((stats["scraped"], stats["nofeed"]), (0, 1))
        self.assertEqual(list(self.out.iterdir()), [])

    def test_the_official_feed_wins_when_there_is_one(self):
        official_feed = official(eps(2), title="Trójkowy Ekspres")
        self.empty_feed[MUSIC["id"]] = official_feed
        stats = self.run_update()
        self.assertEqual((stats["written"], stats["scraped"]), (1, 0))

    def test_scraping_can_be_switched_off(self):
        stats = self.run_update(scrape=())
        self.assertEqual((stats["scraped"], stats["nofeed"]), (0, 1))

    def test_a_failure_keeps_the_previous_file(self):
        self.run_update()
        old = (self.out / "trojkowy_ekspres.xml").read_bytes()
        del self.pages[MUSIC["slug"]]                       # the page is gone
        stats = self.run_update()
        self.assertEqual((stats["failed"], stats["scraped"]), (1, 0))
        self.assertEqual((self.out / "trojkowy_ekspres.xml").read_bytes(), old)

    def test_a_page_without_episodes_keeps_the_previous_file(self):
        self.run_update()
        old = (self.out / "trojkowy_ekspres.xml").read_bytes()
        self.pages[MUSIC["slug"]] = [page_of([])]
        stats = self.run_update()
        self.assertEqual((stats["failed"], (self.out / "trojkowy_ekspres.xml").read_bytes()), (1, old))

    def test_a_second_run_changes_nothing(self):
        self.run_update()
        stats = self.run_update()
        self.assertEqual((stats["written"], stats["scraped"], stats["same"]), (0, 0, 1))

    def test_episodes_whose_audio_is_gone_from_the_server_are_left_out(self):
        gone = "a0000002"                                   # the audio of episode 2
        stats = self.run_update(exists=lambda url: gone not in url)
        titles = [i.findtext("title") for i in ET.parse(self.out / "trojkowy_ekspres.xml").getroot().find("channel").findall("item")]
        self.assertEqual((stats["scraped"], titles), (1, ["Odcinek 1", "Odcinek 3"]))

    def test_when_no_audio_is_left_the_previous_file_stays(self):
        self.run_update()
        old = (self.out / "trojkowy_ekspres.xml").read_bytes()
        stats = self.run_update(exists=lambda url: False)
        self.assertEqual((stats["failed"], (self.out / "trojkowy_ekspres.xml").read_bytes()), (1, old))

    def test_only_the_newest_episodes_are_checked(self):
        asked = []
        g.update(self.out, [MUSIC], self.fetch, 2, pause=0, log=lambda text: None, exists=lambda url: asked.append(url) or True)
        self.assertEqual(len(asked), 2)


class Names(unittest.TestCase):
    def test_letters_digits_and_underscores_only(self):
        self.assertEqual(g.feed_name({"slug": "goscie-dwojki", "title": "x", "station": "dwojka"}, set()), "goscie_dwojki")
        self.assertEqual(g.feed_name({"slug": "zrodla-1", "title": "x", "station": "dwojka"}, set()), "zrodla_1")
        self.assertEqual(g.feed_name({"slug": "", "title": "Żółć gęślą", "station": "dwojka"}, set()), "zolc_gesla")

    def test_the_same_name_twice_gets_the_station(self):
        taken = {"bistro"}
        self.assertEqual(g.feed_name({"slug": "bistro", "title": "x", "station": "czworka"}, taken), "bistro_czworka")


class Update(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.feeds = {PODCAST["id"]: official(eps(5))}
        self.log = []
        g.BACKOFF = 0

    def fetch(self, url, limit=None):
        pid = url.rsplit("/", 1)[1]
        if pid not in self.feeds or isinstance(self.feeds[pid], Exception):
            raise self.feeds.get(pid) or IOError("404")
        return 200, self.feeds[pid]

    def run_update(self, podcasts=None, limit=200):
        return g.update(self.out, podcasts or [PODCAST], self.fetch, limit, pause=0, log=self.log.append)

    def test_a_file_per_podcast(self):
        stats = self.run_update()
        self.assertEqual((self.out / "goscie_dwojki.xml").exists(), True)
        self.assertEqual((stats["written"], stats["failed"], stats["nofeed"]), (1, 0, 0))
        self.assertEqual([p.name for p in self.out.iterdir()], ["goscie_dwojki.xml"])

    def test_a_second_run_with_nothing_new_changes_nothing(self):
        self.run_update()
        before = (self.out / "goscie_dwojki.xml").stat().st_mtime_ns
        stats = self.run_update()
        self.assertEqual((stats["written"], stats["same"]), (0, 1))
        self.assertEqual((self.out / "goscie_dwojki.xml").stat().st_mtime_ns, before)

    def test_new_episodes_replace_the_file(self):
        self.run_update()
        self.feeds[PODCAST["id"]] = official(eps(6))
        stats = self.run_update()
        self.assertEqual(stats["written"], 1)
        self.assertEqual(len(ET.parse(self.out / "goscie_dwojki.xml").getroot().find("channel").findall("item")), 6)

    def test_a_failure_keeps_the_previous_file(self):
        self.run_update()
        old = (self.out / "goscie_dwojki.xml").read_bytes()
        self.feeds[PODCAST["id"]] = IOError("sieć")
        stats = self.run_update()
        self.assertEqual((stats["failed"], stats["written"]), (1, 0))
        self.assertEqual((self.out / "goscie_dwojki.xml").read_bytes(), old)

    def test_an_empty_answer_is_a_podcast_without_a_feed_and_keeps_the_previous_file(self):
        self.run_update()
        old = (self.out / "goscie_dwojki.xml").read_bytes()
        self.feeds[PODCAST["id"]] = b""
        stats = self.run_update()
        self.assertEqual((stats["nofeed"], stats["written"]), (1, 0))
        self.assertEqual((self.out / "goscie_dwojki.xml").read_bytes(), old)

    def test_a_file_of_another_feed_is_never_overwritten(self):
        (self.out / "goscie_dwojki.xml").write_text("<rss><channel><title>Radio 357</title></channel></rss>")
        self.run_update()
        self.assertIn("Radio 357", (self.out / "goscie_dwojki.xml").read_text())
        self.assertTrue((self.out / "goscie_dwojki_pr.xml").exists())

    def test_no_half_written_files_are_left(self):
        self.run_update()
        self.assertEqual([p.name for p in self.out.iterdir() if p.name.startswith(".") or p.suffix != ".xml"], [])

    def test_the_directory_is_made_when_missing(self):
        target = self.out / "nowy"
        g.update(target, [PODCAST], self.fetch, 200, pause=0, log=self.log.append)
        self.assertTrue((target / "goscie_dwojki.xml").exists())


import datetime
import json

SHOW = {"slug": "w_tonacji_trojki", "title": "W tonacji Trójki", "station": "trojka",
        "page": "https://www.polskieradio.pl/trojka/audycje/w-tonacji-trojki,684"}


def show_page(listed, loading=True):
    """The page of a programme: the list of recordings is in its data, first once empty while loading."""
    payload = ""
    if loading:
        payload += '"showEpisodes":[],"variant":"radioShow",'
    payload += '"showEpisodes":%s,"variant":"radioShow"' % json.dumps(
        [{"articleId": n, "title": t, "station": "Trójka", "date": d, "sounds": [u]} for n, (t, d, u) in enumerate(listed)])
    chunk = "1:[" + payload + "]"
    return ('<html><head><meta property="og:image" content="https://static.prsa.pl/images/a.file?format=700"/></head>'
            '<script>self.__next_f.push([1,%s])</script></html>' % json.dumps(chunk)).encode("utf-8")


def rec(day, hour=15, minute=9):
    return ("W tonacji Trójki %d grudnia" % day, "2026-12-%02dT%02d:%02d:00" % (day, hour, minute),
            "http://static.prsa.pl/%08d-0000-0000-0000-000000000000.mp3" % day)


class Shows(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp())
        self.pages = {SHOW["page"]: show_page([rec(15), rec(14)])}
        self.gone = set()
        self.log = []

    def run_shows(self):
        return g.update_shows(self.out, [SHOW], lambda url: (200, self.pages[url]), 200, log=self.log.append,
                              size=lambda url: None if url in self.gone else 1234)

    def items(self):
        root = ET.parse(self.out / "w_tonacji_trojki.xml").getroot()
        return [i.findtext("title") for i in root.iterfind("channel/item")]

    def test_the_listed_recordings_become_a_feed_newest_first(self):
        self.assertEqual(self.run_shows()["written"], 1)
        self.assertEqual(self.items(), ["W tonacji Trójki 15 grudnia", "W tonacji Trójki 14 grudnia"])

    def test_audio_is_served_over_https_with_its_size_and_the_picture_of_the_page(self):
        self.run_shows()
        root = ET.parse(self.out / "w_tonacji_trojki.xml").getroot()
        enclosure = root.find("channel/item/enclosure")
        self.assertTrue(enclosure.get("url").startswith("https://static.prsa.pl/"))
        self.assertEqual(enclosure.get("length"), "1234")
        self.assertEqual(root.find("channel/" + ITUNES + "image").get("href"), "https://static.prsa.pl/images/a.file?format=700")

    def test_a_second_run_changes_nothing(self):
        self.run_shows()
        self.assertEqual(self.run_shows()["same"], 1)

    def test_recordings_that_fell_off_the_page_stay_in_the_feed(self):
        self.run_shows()
        self.pages[SHOW["page"]] = show_page([rec(16), rec(15)])
        self.run_shows()
        self.assertEqual(len(self.items()), 3)
        self.assertEqual(self.items()[0], "W tonacji Trójki 16 grudnia")

    def test_a_recording_without_audio_is_left_out(self):
        self.gone.add(rec(15)[2].replace("http://", "https://"))
        self.run_shows()
        self.assertEqual(self.items(), ["W tonacji Trójki 14 grudnia"])

    def test_a_page_without_recordings_keeps_the_previous_file(self):
        self.run_shows()
        old = (self.out / "w_tonacji_trojki.xml").read_bytes()
        self.pages[SHOW["page"]] = show_page([], loading=True)
        self.assertEqual(self.run_shows()["failed"], 1)
        self.assertEqual((self.out / "w_tonacji_trojki.xml").read_bytes(), old)

    def test_a_file_of_another_feed_is_not_overwritten(self):
        (self.out / "w_tonacji_trojki.xml").write_text("<rss><channel><title>cudzy</title></channel></rss>")
        self.assertEqual(self.run_shows()["failed"], 1)
        self.assertIn("cudzy", (self.out / "w_tonacji_trojki.xml").read_text())

    def test_times_are_Warsaw_time_in_winter_and_in_summer(self):
        winter = g.warsaw(datetime.datetime(2026, 12, 15, 15, 9)).astimezone(datetime.timezone.utc)
        summer = g.warsaw(datetime.datetime(2026, 7, 15, 15, 9)).astimezone(datetime.timezone.utc)
        self.assertEqual((winter.hour, summer.hour), (14, 13))
        self.assertEqual(g.warsaw(datetime.datetime(2026, 3, 29, 1, 59)).utcoffset(), datetime.timedelta(hours=1))
        self.assertEqual(g.warsaw(datetime.datetime(2026, 3, 29, 3, 0)).utcoffset(), datetime.timedelta(hours=2))
        self.assertEqual(g.warsaw(datetime.datetime(2026, 10, 25, 2, 59)).utcoffset(), datetime.timedelta(hours=2))
        self.assertEqual(g.warsaw(datetime.datetime(2026, 10, 25, 3, 0)).utcoffset(), datetime.timedelta(hours=1))


if __name__ == "__main__":
    unittest.main()
