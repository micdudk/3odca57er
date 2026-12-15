"""Tests for polskieradio_podcasts.py. No network: the site is faked.

Run: python3 -m unittest tests/test_polskieradio_podcasts.py
"""
import json
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import polskieradio_podcasts as pp

ID1 = "be9281e7-f38a-4ad7-b1cb-4a13cc038342"
ID2 = "893cb3bf-540c-4604-8baa-472497423713"
ID3 = "3f286293-79d0-4164-8592-368eaa41992c"


def podcast(pid, title, slug, brand="dwojka", category="Kultura", latest="2026-12-15T08:30:00+01:00"):
    return {"id": pid, "title": title, "slug": slug, "description": "Opis, z \"cudzysłowem\" i ąę",
            "category": {"id": "c1", "name": category, "slug": category.lower()},
            "brand": {"id": "b1", "name": brand.title(), "slug": brand},
            "authors": [{"id": "a1", "firstName": "Jan", "lastName": "Kowalski", "order": 1}],
            "latestEpisodePublishedAt": latest, "generateRss": None}


def page(podcasts, total=1, current=1):
    """A page of the site: the data sits in script tags, as JavaScript strings."""
    payload = "7:" + json.dumps({"currentPage": current, "totalPages": total}) + "\n8:" + json.dumps({"items": podcasts}, ensure_ascii=False)
    half = len(payload) // 2
    chunks = [payload[:half], payload[half:]]
    scripts = "".join('<script>self.__next_f.push([1,%s])</script>' % json.dumps(c, ensure_ascii=True) for c in chunks)
    return "<html><body>" + scripts + "<footer>bez danych</footer></body></html>"


class Parsing(unittest.TestCase):
    def test_the_script_strings_are_put_back_together(self):
        text = pp.decode_payload(page([podcast(ID1, "Goście Dwójki", "goscie-dwojki")]))
        self.assertIn('"title": "Goście Dwójki"', text)
        self.assertIn('\\"cudzysłowem\\"', text)       # a quote inside a description stays escaped JSON

    def test_podcasts_with_their_data(self):
        text = pp.decode_payload(page([podcast(ID1, "Goście Dwójki ", "goscie-dwojki"), podcast(ID2, "Nowa Polska", "nowa-polska", category="Publicystyka")]))
        found = pp.parse_podcasts(text)
        self.assertEqual([(p["id"], p["title"], p["slug"], p["brand"], p["category"]) for p in found],
                         [(ID1, "Goście Dwójki", "goscie-dwojki", "dwojka", "Kultura"),
                          (ID2, "Nowa Polska", "nowa-polska", "dwojka", "Publicystyka")])
        self.assertEqual(found[0]["latest"], "2026-12-15")

    def test_a_title_with_quotes_and_backslashes(self):
        text = pp.decode_payload(page([podcast(ID1, 'Audycja "Ą" i \\ ukośnik', "x")]))
        self.assertEqual(pp.parse_podcasts(text)[0]["title"], 'Audycja "Ą" i \\ ukośnik')

    def test_other_objects_with_an_id_are_not_podcasts_and_repeats_count_once(self):
        text = pp.decode_payload(page([podcast(ID1, "A", "a"), podcast(ID1, "A", "a"), {"id": ID3, "firstName": "Jan", "lastName": "K"}]))
        self.assertEqual([p["id"] for p in pp.parse_podcasts(text)], [ID1])

    def test_number_of_pages(self):
        self.assertEqual(pp.total_pages(pp.decode_payload(page([podcast(ID1, "A", "a")], total=3))), 3)
        self.assertEqual(pp.total_pages("nic"), 1)


def episode(eid, audio, title, date, seconds=8105, slug=None):
    return {"id": eid, "title": title, "description": "Opis \"%s\"" % title, "audioDuration": seconds, "videoDuration": None,
            "slug": slug or "odc-" + eid[:4], "publishDate": date, "externalAudioId": audio, "externalVideoId": None,
            "mainImage": {"uri": "https://cdn6.polskieradio.pl/cdn/x/img.jpg"}, "authors": []}


class Episodes(unittest.TestCase):
    A1, A2 = "7ece4eee-8bdf-48c4-85b3-7cfc63bed1c6", "1111aaaa-2222-4333-8444-555566667777"
    E1, E2, E3 = "c99a3351-0c6c-4a23-a681-4356b605e158", "d0000000-0000-4000-8000-000000000002", "d0000000-0000-4000-8000-000000000003"

    def text(self, items, total=1):
        return pp.decode_payload(page(items, total=total))

    def test_episodes_with_audio(self):
        text = self.text([episode(self.E1, self.A1, "Ekspresowa klasyka", "2026-11-28T13:00:00+01:00"),
                          episode(self.E2, self.A2, 'Z "cudzysłowem" i ą', "2026-11-21T13:00:00+01:00", seconds=7000)])
        found = pp.parse_episodes(text)
        self.assertEqual([(e["id"], e["audio"], e["title"], e["seconds"], e["published"]) for e in found], [
            (self.E1, self.A1, "Ekspresowa klasyka", 8105, "2026-11-28T13:00:00+01:00"),
            (self.E2, self.A2, 'Z "cudzysłowem" i ą', 7000, "2026-11-21T13:00:00+01:00")])
        self.assertEqual(found[0]["description"], 'Opis "Ekspresowa klasyka"')

    def test_an_episode_listed_several_times_counts_once_and_one_without_audio_not_at_all(self):
        a = episode(self.E1, self.A1, "A", "2026-11-28T13:00:00+01:00")
        video = episode(self.E3, None, "Tylko wideo", "2026-11-20T13:00:00+01:00")
        text = self.text([a, a, a, video, podcast(ID1, "Podcast", "p")])
        self.assertEqual([e["id"] for e in pp.parse_episodes(text)], [self.E1])

    def test_the_podcast_carries_its_description_and_picture(self):
        item = podcast(ID1, "Aksamit", "aksamit")
        item["description"] = "O muzyce"
        item["mainImage"] = {"uri": "https://cdn6.polskieradio.pl/cdn/a/img.jpg"}
        found = pp.parse_podcasts(self.text([item]))[0]
        self.assertEqual((found["description"], found["image"]), ("O muzyce", "https://cdn6.polskieradio.pl/cdn/a/img.jpg"))

    def test_all_pages_of_a_podcast(self):
        pages = [page([episode(self.E1, self.A1, "A", "2026-11-28T13:00:00+01:00")], total=2, current=1),
                 page([episode(self.E2, self.A2, "B", "2026-11-21T13:00:00+01:00")], total=2, current=2)]
        asked = []

        def fetch(url, limit=None):
            asked.append(url)
            return 200, pages[int(url.split("page=")[1]) - 1 if "page=" in url else 0].encode("utf-8")
        found = pp.episodes("aksamit", fetch)
        self.assertEqual([e["title"] for e in found], ["A", "B"])
        self.assertEqual(len(asked), 2)

    def test_the_audio_address(self):
        self.assertEqual(pp.audio_url(self.A1), "https://cdn6.polskieradio.pl/cms/dev/audio/all/%s/audio.mp3" % self.A1)


class AudioExists(unittest.TestCase):
    def test_gone_only_when_the_server_says_so(self):
        import urllib.error
        import urllib.request
        real = urllib.request.urlopen

        class Answer:
            def __init__(self, status, kind):
                self.status, self.headers = status, {"Content-Type": kind}

        def fake(code):
            def opener(request, timeout=None):
                if isinstance(code, Exception):
                    raise code
                return code
            return opener

        try:
            for answer, expected in [(Answer(200, "audio/mpeg"), True),
                                     (urllib.error.HTTPError("u", 404, "nie ma", {}, None), False),
                                     (urllib.error.HTTPError("u", 403, "nie wolno", {}, None), False),
                                     (urllib.error.HTTPError("u", 500, "blad", {}, None), True),     # unknown: not a reason to drop
                                     (OSError("sieć"), True)]:
                urllib.request.urlopen = fake(answer)
                self.assertEqual(pp.audio_exists("https://cdn6.polskieradio.pl/x.mp3"), expected, answer)
        finally:
            urllib.request.urlopen = real


class Site(unittest.TestCase):
    def fake(self, pages, feeds):
        """get(url, limit): the listing pages by number, feeds by id."""
        self.asked = []

        def get(url, limit=None):
            self.asked.append(url)
            if "/podcasty/" in url:
                number = int(url.split("page=")[1]) if "page=" in url else 1
                if number > len(pages):
                    raise IOError("404")
                return 200, pages[number - 1].encode("utf-8")
            pid = url.rsplit("/", 1)[1]
            body = feeds.get(pid)
            if body is None:
                raise IOError("500")
            return 200, body
        return get

    def test_all_pages_of_a_station_are_read(self):
        pages = [page([podcast(ID1, "A", "a")], total=2, current=1), page([podcast(ID2, "B", "b")], total=2, current=2)]
        found = pp.listing("dwojka", self.fake(pages, {}))
        self.assertEqual([p["title"] for p in found], ["A", "B"])
        self.assertEqual(len([u for u in self.asked if "/podcasty/" in u]), 2)

    def test_a_site_that_gave_nothing_is_said_clearly(self):
        with self.assertRaises(pp.SiteChanged):
            pp.listing("dwojka", self.fake([page([])], {}))

    def test_a_feed_exists_only_when_the_answer_is_xml(self):
        get = self.fake([], {ID1: b'<?xml version="1.0"?><rss version="2.0"><channel/></rss>', ID2: b"", ID3: b"<html>nie ma</html>"})
        self.assertTrue(pp.has_feed(ID1, get))
        self.assertFalse(pp.has_feed(ID2, get))          # an empty answer: the podcast has no feed
        self.assertFalse(pp.has_feed(ID3, get))
        self.assertFalse(pp.has_feed("brak", get))        # an error is not a feed either


class Output(unittest.TestCase):
    ROWS = [
        {"station": "dwojka", "id": ID1, "title": "Goście Dwójki", "slug": "goscie-dwojki", "category": "Kultura", "latest": "2026-12-15", "feed": True},
        {"station": "dwojka", "id": ID2, "title": "Nowa Polska", "slug": "nowa-polska", "category": "Publicystyka", "latest": "2026-12-14", "feed": False},
        {"station": "czworka", "id": ID3, "title": "Czwórkowe Rozmowy", "slug": "x", "category": "Muzyka", "latest": "2026-12-10", "feed": True},
    ]

    def test_table_says_which_have_a_feed(self):
        text = pp.table(self.ROWS)
        self.assertIn("Goście Dwójki", text)
        lines = {l.split("  ")[0].strip(): l for l in text.splitlines()}
        self.assertRegex(text, r"Goście Dwójki.*tak")
        self.assertRegex(text, r"Nowa Polska.*nie")
        self.assertIn("2026-12-15", text)

    def test_config_has_only_podcasts_with_a_feed_and_names_them(self):
        text = pp.config_lines(self.ROWS)
        self.assertIn(ID1, text)
        self.assertIn(ID3, text)
        self.assertNotIn(ID2, text)
        self.assertIn("# Goście Dwójki (dwojka)", text)
        self.assertTrue(text.index(ID3) < text.index(ID1) or text.index(ID1) < text.index(ID3))
        for line in text.splitlines():
            self.assertTrue(line.startswith("#") or line == ID1 or line == ID3 or not line.strip(), line)

    def test_feed_address(self):
        self.assertEqual(pp.feed_url(ID1), "https://www.polskieradio.pl/rss/" + ID1)


if __name__ == "__main__":
    unittest.main()
