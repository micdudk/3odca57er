#!/usr/bin/env python3
"""Podcasty Polskiego Radia (domyślnie Trójka, Dwójka i Czwórka): które mają oficjalny feed RSS.

Strona https://www.polskieradio.pl/podcasty/<stacja> podaje listę podcastów, a każdy podcast z włączonym
RSS ma feed pod adresem https://www.polskieradio.pl/rss/<id>. Podcast bez RSS odpowiada na ten adres
pustą odpowiedzią. Skrypt czyta wszystkie strony listy, sprawdza feedy i pokazuje tabelę.

    python3 polskieradio_podcasts.py                    tabela dla Trójki, Dwójki i Czwórki
    python3 polskieradio_podcasts.py --stations dwojka  wybrane stacje (trojka, dwojka, czworka, jedynka)
    python3 polskieradio_podcasts.py --only-feeds       tylko podcasty z feedem
    python3 polskieradio_podcasts.py --config > polskieradio.txt   lista ID do konfiguracji
    python3 polskieradio_podcasts.py --csv              CSV (np. do arkusza)

Lista jest brana z danych zapisanych w kodzie strony, więc zmiana strony może ją zepsuć: wtedy skrypt mówi
o tym wprost, zamiast pokazać pustą tabelę.
"""
import argparse
import csv
import io
import json
import re
import sys
import time
import urllib.error
import urllib.request

sys.dont_write_bytecode = True

BASE = "https://www.polskieradio.pl"
CDN = "https://cdn6.polskieradio.pl"
STATIONS = ("trojka", "dwojka", "czworka")
NAMES = {"trojka": "Trójka", "dwojka": "Dwójka", "czworka": "Czwórka", "jedynka": "Jedynka"}
MAX_PAGES = 30
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


class SiteChanged(Exception):
    """The page does not look like it used to."""


def feed_url(podcast_id):
    return "%s/rss/%s" % (BASE, podcast_id)


def get(url, limit=None):
    """(status, body). With a limit only the beginning of the answer is read."""
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (podcasty-pr)"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.status, (response.read(limit) if limit else response.read())


def decode_payload(html):
    """The data of the page: the JavaScript strings that its scripts push, joined."""
    chunks = re.findall(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', html)
    return "".join(json.loads(chunk) for chunk in chunks)


def parse_podcasts(text):
    """Podcasts found in the data of the page: id, title, slug, station, category, latest episode day."""
    decoder = json.JSONDecoder()
    found = {}
    for match in re.finditer(r'\{\s*"id"\s*:\s*"(%s)"' % UUID, text):
        try:
            item, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if not (isinstance(item.get("title"), str) and isinstance(item.get("slug"), str) and isinstance(item.get("brand"), dict)):
            continue                                    # an author, an episode, something else
        category = item.get("category")
        picture = item.get("mainImage")
        found.setdefault(item["id"], {
            "description": item["description"].strip() if isinstance(item.get("description"), str) else "",
            "image": picture.get("uri", "") if isinstance(picture, dict) else "",
            "id": item["id"],
            "title": item["title"].strip(),
            "slug": item["slug"],
            "brand": item["brand"].get("slug", ""),
            "category": category.get("name", "") if isinstance(category, dict) else "",
            "latest": (item.get("latestEpisodePublishedAt") or "")[:10],
        })
    return list(found.values())


def parse_episodes(text):
    """Episodes with audio found in the data of a podcast's page: id, title, description, seconds, published, audio."""
    decoder = json.JSONDecoder()
    found = {}
    for match in re.finditer(r'\{\s*"id"\s*:\s*"(%s)"' % UUID, text):
        try:
            item, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        audio = item.get("externalAudioId")
        if not (isinstance(audio, str) and re.fullmatch(UUID, audio) and isinstance(item.get("title"), str)
                and isinstance(item.get("publishDate"), str)):
            continue                                    # a podcast, an author, an episode of video only
        found.setdefault(item["id"], {
            "id": item["id"],
            "title": item["title"].strip(),
            "description": item["description"].strip() if isinstance(item.get("description"), str) else "",
            "seconds": item["audioDuration"] if isinstance(item.get("audioDuration"), int) else 0,
            "published": item["publishDate"],
            "audio": audio,
        })
    return list(found.values())


def audio_exists(url):
    """Is the audio still on the server? Only a clear 'no' (not found, forbidden, gone) says it is not;
    a network error or a server error is not a reason to drop an episode."""
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0 (podcasty-pr)"})
    try:
        with urllib.request.urlopen(request, timeout=30):
            return True
    except urllib.error.HTTPError as error:
        return error.code not in (403, 404, 410)
    except Exception:
        return True


def audio_size(url):
    """Size of the audio in bytes (0 if the server does not say), or None if it is not there."""
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0 (podcasty-pr)"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return int(response.headers.get("Content-Length") or 0)
    except urllib.error.HTTPError as error:
        return None if error.code in (403, 404, 410) else 0
    except Exception:
        return 0


def audio_url(audio_id):
    return "%s/cms/dev/audio/all/%s/audio.mp3" % (CDN, audio_id)


def episodes(slug, fetch=get):
    """All episodes with audio of a podcast, from every page of it."""
    url = "%s/podcasty/%s" % (BASE, slug)
    status, body = fetch(url)
    text = decode_payload(body.decode("utf-8", "replace"))
    found = parse_episodes(text)
    for number in range(2, min(total_pages(text), MAX_PAGES) + 1):
        status, body = fetch("%s?page=%d" % (url, number))
        known = {e["id"] for e in found}
        found += [e for e in parse_episodes(decode_payload(body.decode("utf-8", "replace"))) if e["id"] not in known]
    return found


def total_pages(text):
    found = re.search(r'"totalPages"\s*:\s*(\d+)', text)
    return int(found.group(1)) if found else 1


def listing(station, fetch=get):
    """All podcasts of a station, from every page of its list."""
    url = "%s/podcasty/%s" % (BASE, station)
    status, body = fetch(url)
    text = decode_payload(body.decode("utf-8", "replace"))
    found = parse_podcasts(text)
    if not found:
        raise SiteChanged("Nie znalazłem podcastów na stronie %s: strona mogła się zmienić." % url)
    for number in range(2, min(total_pages(text), MAX_PAGES) + 1):
        status, body = fetch("%s?page=%d" % (url, number))
        more = parse_podcasts(decode_payload(body.decode("utf-8", "replace")))
        known = {p["id"] for p in found}
        found += [p for p in more if p["id"] not in known]
    return found


def has_feed(podcast_id, fetch=get):
    """A podcast has a feed when its address answers with XML. Podcasts without RSS answer with nothing."""
    try:
        status, body = fetch(feed_url(podcast_id), 4096)
    except Exception:
        return False
    body = body.lstrip()
    return status == 200 and (body.startswith(b"<?xml") or b"<rss" in body[:2000])


def table(rows):
    head = ("Stacja", "Tytuł", "Kategoria", "Ostatni odcinek", "RSS")
    lines = [(NAMES.get(r["station"], r["station"]), r["title"], r["category"], r["latest"], "tak" if r["feed"] else "nie") for r in rows]
    widths = [max(len(str(x[i])) for x in [head] + lines) for i in range(len(head))]
    format_ = lambda cells: "  ".join(str(c).ljust(w) for c, w in zip(cells, widths)).rstrip()
    return "\n".join([format_(head), format_(["-" * w for w in widths])] + [format_(line) for line in lines])


def config_lines(rows):
    out = ["# Podcasty Polskiego Radia z feedem RSS. Adres feedu: %s/rss/<id>" % BASE,
           "# Zostaw te, które chcesz mieć; resztę usuń albo zakomentuj.", ""]
    for r in rows:
        if r["feed"]:
            out += ["# %s (%s)" % (r["title"], r["station"]), r["id"], ""]
    return "\n".join(out)


def to_csv(rows):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(("stacja", "id", "tytul", "slug", "kategoria", "ostatni_odcinek", "rss", "adres_rss"))
    for r in rows:
        writer.writerow((r["station"], r["id"], r["title"], r["slug"], r["category"], r["latest"],
                         "tak" if r["feed"] else "nie", feed_url(r["id"]) if r["feed"] else ""))
    return out.getvalue()


def collect(stations, check=True, pause=0.1, fetch=get, progress=lambda text: None):
    rows = []
    for station in stations:
        progress("%s: czytam listę…" % NAMES.get(station, station))
        podcasts = sorted(listing(station, fetch), key=lambda p: p["title"].casefold())
        for podcast in podcasts:
            feed = has_feed(podcast["id"], fetch) if check else False
            if check and pause:
                time.sleep(pause)
            rows.append(dict(podcast, station=station, feed=feed))
        progress("%s: %d podcastów, z feedem %d" % (NAMES.get(station, station), len(podcasts), sum(r["feed"] for r in rows if r["station"] == station)))
    return rows


def main():
    parser = argparse.ArgumentParser(description="Podcasty Polskiego Radia: które mają feed RSS")
    parser.add_argument("--stations", default=",".join(STATIONS), help="np. trojka,dwojka (domyślnie: trojka,dwojka,czworka)")
    parser.add_argument("--only-feeds", action="store_true", help="tylko podcasty z feedem")
    parser.add_argument("--config", action="store_true", help="wypisz ID podcastów z feedem (do pliku konfiguracji)")
    parser.add_argument("--csv", action="store_true", help="wypisz CSV")
    parser.add_argument("--pause", type=float, default=0.1, help="przerwa między zapytaniami o feed (s)")
    args = parser.parse_args()
    stations = [s.strip() for s in args.stations.split(",") if s.strip()]
    try:
        rows = collect(stations, pause=args.pause, progress=lambda text: print(text, file=sys.stderr))
    except SiteChanged as error:
        sys.exit(str(error))
    except OSError as error:
        sys.exit("Nie udało się pobrać strony: %s" % error)
    if args.only_feeds or args.config:
        rows = [r for r in rows if r["feed"]]
    print(config_lines(rows) if args.config else to_csv(rows) if args.csv else table(rows))


if __name__ == "__main__":
    main()
