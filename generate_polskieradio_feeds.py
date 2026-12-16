#!/usr/bin/env python3
"""Feedy RSS podcastów Polskiego Radia (Trójka, Dwójka, Czwórka), w tym samym katalogu co feedy Radia 357.

Dla każdego podcastu z oficjalnym feedem pobiera go i zapisuje jako <slug>.xml: nazwa to same małe litery
ASCII, cyfry i "_", jak przy feedach 357. Zostaje najnowszych --limit odcinków. Adresy audio są stałe (cdn6.polskieradio.pl),
więc nic nie trzeba odświeżać częściej niż raz dziennie. Lista podcastów jest za każdym razem czytana ze strony,
więc nowe podcasty pojawiają się same.

    python3 generate_polskieradio_feeds.py --output-dir /storage/radio/RSS
    python3 generate_polskieradio_feeds.py --stations dwojka --limit 100 --output-dir feeds
    python3 generate_polskieradio_feeds.py --verbose --output-dir feeds    w logu każdy plik

Błąd pobierania albo pusta odpowiedź (podcast bez RSS) nigdy nie nadpisuje poprzedniego pliku.
Pliki innych feedów (np. 357) też nie są nadpisywane: wtedy nazwa dostaje końcówkę _pr.
"""
import argparse
import concurrent.futures
import datetime
import email.utils
import json
import os
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

import polskieradio_podcasts as pp

sys.dont_write_bytecode = True

ITUNES = "http://www.itunes.com/dtds/podcast-1.0.dtd"
MARKER = "polskieradio_podcasts"
LIMIT = 200
SCRAPED = ("Muzyka", "Folk")      # categories read from the page of a podcast that has no feed
# Programmes that have recordings on their own page but no podcast. slug is the name of the feed file.
SHOWS = (
    {"slug": "w_tonacji_trojki", "title": "W tonacji Trójki", "station": "trojka",
     "page": "https://www.polskieradio.pl/trojka/audycje/w-tonacji-trojki,684"},
)
RETRIES = 2
BACKOFF = 2.0                      # seconds; doubled with every retry
ET.register_namespace("itunes", ITUNES)


def _tag(name):
    return "{%s}%s" % (ITUNES, name)


def _text(parent, name):
    return (parent.findtext(name) or "").strip()


def _render(podcast, title, description, language, image_url, author, category, episodes, limit):
    """The XML of a feed like the ones of Radio 357. episodes: dicts with when (a time stamp), title, guid,
    pub (the date as text), description, url, type, length, duration; the newest `limit` are written."""
    episodes = sorted(episodes, key=lambda e: e["when"], reverse=True)[:limit]
    page = podcast.get("page") or "%s/podcasty/%s" % (pp.BASE, podcast["slug"])
    out = ET.Element("rss", version="2.0")
    chan = ET.SubElement(out, "channel")
    ET.SubElement(chan, "title").text = title
    ET.SubElement(chan, "link").text = page
    ET.SubElement(chan, "description").text = description or title
    ET.SubElement(chan, "language").text = language or "pl"
    ET.SubElement(chan, "generator").text = MARKER
    station = pp.NAMES.get(podcast.get("station") or "")
    if station:
        ET.SubElement(chan, "category").text = station       # which station it belongs to: lists are grouped by it
    if image_url:
        picture = ET.SubElement(chan, "image")
        ET.SubElement(picture, "url").text = image_url
        ET.SubElement(picture, "title").text = title
        ET.SubElement(picture, "link").text = page
    ET.SubElement(chan, _tag("author")).text = author or "Polskie Radio"
    ET.SubElement(chan, _tag("summary")).text = description or title
    if image_url:
        ET.SubElement(chan, _tag("image"), href=image_url)
    if category:
        ET.SubElement(chan, _tag("category"), text=category)
    for episode in episodes:
        entry = ET.SubElement(chan, "item")
        ET.SubElement(entry, "title").text = episode["title"]
        ET.SubElement(entry, "link").text = page
        ET.SubElement(entry, "guid", isPermaLink="false").text = episode["guid"]
        ET.SubElement(entry, "pubDate").text = episode["pub"]
        if episode["description"]:
            ET.SubElement(entry, "description").text = episode["description"]
        ET.SubElement(entry, "enclosure", url=episode["url"], type=episode["type"] or "audio/mpeg",
                      **({"length": episode["length"]} if episode["length"] else {}))
        if episode["duration"]:
            ET.SubElement(entry, _tag("duration")).text = str(episode["duration"])
    ET.indent(out, space="  ") if hasattr(ET, "indent") else None
    return ET.tostring(out, encoding="utf-8", xml_declaration=True)


def build_feed(data, podcast, limit):
    """A feed like the ones of Radio 357, from the feed of Polish Radio. None when there is nothing usable."""
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError):
        return None
    channel = root.find("channel") if root.tag == "rss" else None
    if channel is None:
        return None
    episodes = []
    for item in channel.findall("item"):
        enclosure = item.find("enclosure")
        url = (enclosure.get("url") if enclosure is not None else "") or ""
        if not url.startswith("https://"):
            continue
        try:
            when = email.utils.parsedate_to_datetime(_text(item, "pubDate")).timestamp()
        except (TypeError, ValueError, IndexError):
            when = 0
        episodes.append({"when": when, "title": _text(item, "title"), "guid": _text(item, "guid") or url,
                         "pub": _text(item, "pubDate"), "description": _text(item, "description"), "url": url,
                         "type": enclosure.get("type"), "length": enclosure.get("length"),
                         "duration": _text(item, _tag("duration"))})
    if not episodes:
        return None
    # equal dates keep the order of the site: sorted() is stable and the list is reversed afterwards
    image = channel.find(_tag("image"))
    image_url = (image.get("href") if image is not None else "") or _text(channel, "image/url")
    category = channel.find(_tag("category"))
    title = _text(channel, "title") or podcast["title"]
    return _render(podcast, title, _text(channel, "description"), _text(channel, "language"), image_url,
                   _text(channel, _tag("author")), category.get("text") if category is not None else "", episodes, limit)


def build_scraped_feed(podcast, episodes, limit):
    """A feed from the episodes read from the page of a podcast that has no feed. None without episodes."""
    items = []
    for episode in episodes:
        try:
            moment = datetime.datetime.fromisoformat(episode["published"])
        except ValueError:
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=datetime.timezone.utc)
        url = pp.audio_url(episode["audio"])
        items.append({"when": moment.timestamp(), "title": episode["title"], "guid": url,
                      "pub": email.utils.format_datetime(moment.astimezone(datetime.timezone.utc), usegmt=True),
                      "description": episode["description"], "url": url, "type": "audio/mpeg", "length": None,
                      "duration": episode["seconds"] or ""})
    if not items:
        return None
    return _render(podcast, podcast["title"], podcast.get("description", ""), "pl", podcast.get("image", ""), "", "", items, limit)


def _last_sunday(year, month):
    day = datetime.date(year, month, 31)
    return day - datetime.timedelta(days=(day.weekday() + 1) % 7)


def warsaw(moment):
    """A time as the site writes it (Warsaw, no zone) with its zone. Done by hand: zoneinfo is not in Python 3.8."""
    summer = (datetime.datetime.combine(_last_sunday(moment.year, 3), datetime.time(3))
              <= moment < datetime.datetime.combine(_last_sunday(moment.year, 10), datetime.time(3)))
    return moment.replace(tzinfo=datetime.timezone(datetime.timedelta(hours=2 if summer else 1)))


def parse_show(text):
    """The latest recordings listed on the page of a programme: title, date and audio address."""
    listed = []
    for match in re.finditer(r'"showEpisodes":\s*\[', text):          # the first one may still be empty ("loading")
        try:
            listed, _ = json.JSONDecoder().raw_decode(text, match.end() - 1)
        except ValueError:
            continue
        if listed:
            break
    found = []
    for item in listed:
        if not isinstance(item, dict):
            continue
        sounds = item.get("sounds")
        if not (isinstance(item.get("title"), str) and isinstance(item.get("date"), str) and sounds
                and isinstance(sounds[0], str) and sounds[0].startswith(("http://", "https://"))):
            continue
        try:
            moment = warsaw(datetime.datetime.fromisoformat(item["date"]))
        except ValueError:
            continue
        found.append({"title": item["title"].strip(), "when": moment.timestamp(),
                      "url": sounds[0].replace("http://", "https://", 1)})
    return found


def _old_items(path):
    """Recordings already in our file: the page lists only the latest ones, older ones are kept from before."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return []
    items = []
    for entry in root.iterfind("channel/item"):
        enclosure = entry.find("enclosure")
        pub = _text(entry, "pubDate")
        if enclosure is None or not pub:
            continue
        items.append({"when": email.utils.parsedate_to_datetime(pub).timestamp(), "title": _text(entry, "title"),
                      "guid": _text(entry, "guid"), "pub": pub, "description": _text(entry, "description"),
                      "url": enclosure.get("url"), "type": enclosure.get("type"),
                      "length": enclosure.get("length"), "duration": _text(entry, _tag("duration"))})
    return items


def _show_image(text):
    match = re.search(r'<meta property="og:image" content="([^"]+)"', text)
    return match.group(1) if match else ""


def update_shows(out_dir, shows, fetch=pp.get, limit=LIMIT, log=lambda text: None, retries=RETRIES, size=pp.audio_size):
    """One feed file per programme, from its page. New recordings are added to those already in the file.
    Returns counts like update(): written, same, failed."""
    out_dir = Path(out_dir)
    stats = dict(written=0, same=0, failed=0)
    for show in shows:
        path = out_dir / (show["slug"] + ".xml")
        if path.exists() and not _ours(path):
            log("BŁĄD %s: plik %s jest cudzy" % (show["title"], path.name))
            stats["failed"] += 1
            continue
        try:
            body = _download(fetch, show["page"], retries, log)
            html = body.decode("utf-8", "replace")
            listed = parse_show(pp.decode_payload(html))
        except Exception as error:
            log("BŁĄD %s: %s" % (show["title"], error))
            stats["failed"] += 1
            continue
        if not listed:
            log("BŁĄD %s: strona bez nagrań, mogła się zmienić" % show["title"])
            stats["failed"] += 1
            continue
        items = _old_items(path)
        known = {item["guid"] for item in items}
        for episode in listed:
            if episode["url"] in known:
                continue
            length = size(episode["url"])
            if length is None:                              # not on the server (yet or any more)
                continue
            moment = datetime.datetime.fromtimestamp(episode["when"], datetime.timezone.utc)
            items.append({"when": episode["when"], "title": episode["title"], "guid": episode["url"],
                          "pub": email.utils.format_datetime(moment, usegmt=True), "description": episode["title"],
                          "url": episode["url"], "type": "audio/mpeg", "length": str(length) if length else None, "duration": ""})
        if not items:
            log("BŁĄD %s: żadnego nagrania z działającym audio" % show["title"])
            stats["failed"] += 1
            continue
        data = _render(show, show["title"], "Nagrania audycji %s, ze strony Polskiego Radia." % show["title"], "pl",
                       _show_image(html), "Polskie Radio", "Music", items, limit)
        if path.exists() and path.read_bytes() == data:
            stats["same"] += 1
            continue
        part = out_dir / ("." + show["slug"] + ".xml.new")
        part.write_bytes(data)
        os.chmod(part, 0o644)
        os.replace(part, path)
        stats["written"] += 1
        log("zapisano %s (z nagrań audycji)" % path.name)
    return stats


def _ascii(text):
    text = text.lower().replace("ł", "l")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def feed_name(podcast, taken):
    """File name without the extension: lower case ASCII letters, digits and underscores."""
    name = _ascii(podcast.get("slug") or "") or _ascii(podcast.get("title") or "") or "podcast"
    if name in taken:
        name = "%s_%s" % (name, podcast.get("station") or "pr")
    counter = 2
    base = name
    while name in taken:
        name = "%s_%d" % (base, counter)
        counter += 1
    return name


def _ours(path):
    try:
        return ("<generator>%s</generator>" % MARKER) in path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _download(fetch, url, retries, log):
    for attempt in range(retries + 1):
        try:
            status, body = fetch(url)
            return body
        except Exception as error:
            if attempt == retries:
                raise
            time.sleep(BACKOFF * (2 ** attempt))
    return b""


def _download_episodes(fetch, slug, retries):
    for attempt in range(retries + 1):
        try:
            return pp.episodes(slug, fetch)
        except Exception:
            if attempt == retries:
                raise
            time.sleep(BACKOFF * (2 ** attempt))


def _with_audio(episodes, limit, exists):
    """The newest `limit` episodes whose audio is still on the server (older ones are often gone)."""
    newest = sorted(episodes, key=lambda e: e["published"], reverse=True)[:limit]
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        present = list(pool.map(lambda e: exists(pp.audio_url(e["audio"])), newest))
    return [e for e, ok in zip(newest, present) if ok]


def update(out_dir, podcasts, fetch=pp.get, limit=LIMIT, pause=0.2, log=lambda text: None, retries=RETRIES, scrape=SCRAPED,
           exists=pp.audio_exists):
    """Writes a feed file per podcast. Returns counts: written (from an official feed), scraped (made from the
    page of a podcast that has no feed, in the categories of `scrape`), same, nofeed, failed."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stats = dict(written=0, scraped=0, same=0, nofeed=0, failed=0)
    taken = set()
    for podcast in podcasts:
        name = feed_name(podcast, taken)
        path = out_dir / (name + ".xml")
        while path.exists() and not _ours(path):          # a feed of something else (Radio 357): not ours to replace
            name += "_pr"
            path = out_dir / (name + ".xml")
        taken.add(name)
        try:
            body = _download(fetch, pp.feed_url(podcast["id"]), retries, log)
        except Exception as error:
            stats["failed"] += 1
            log("BŁĄD %s: %s" % (podcast["title"], error))
            continue
        finally:
            if pause:
                time.sleep(pause)
        scraped = False
        if not body.strip():
            if (podcast.get("category") or "").strip() not in scrape:
                stats["nofeed"] += 1
                log("bez feedu: %s" % podcast["title"])
                continue
            try:
                found = _download_episodes(fetch, podcast["slug"], retries)
                data = build_scraped_feed(podcast, _with_audio(found, limit, exists), limit)
            except Exception as error:
                data = None
                log("BŁĄD %s: nie udało się odczytać strony: %s" % (podcast["title"], error))
            scraped = True
            if data is None:
                stats["failed"] += 1
                log("BŁĄD %s: strona bez odcinków z działającym audio" % podcast["title"])
                continue
        else:
            data = build_feed(body, podcast, limit)
            if data is None:
                stats["failed"] += 1
                log("BŁĄD %s: feed bez odcinków albo uszkodzony" % podcast["title"])
                continue
        if path.exists() and path.read_bytes() == data:
            stats["same"] += 1
            continue
        part = out_dir / ("." + name + ".xml.new")
        part.write_bytes(data)
        os.chmod(part, 0o644)
        os.replace(part, path)
        stats["scraped" if scraped else "written"] += 1
        log("zapisano %s%s" % (path.name, " (ze strony)" if scraped else ""))
    return stats


def main():
    parser = argparse.ArgumentParser(description="Feedy RSS podcastów Polskiego Radia")
    parser.add_argument("--output-dir", default="feeds", help="katalog na pliki .xml (na serwerze: /storage/radio/RSS)")
    parser.add_argument("--stations", default=",".join(pp.STATIONS), help="np. trojka,dwojka,czworka")
    parser.add_argument("--limit", type=int, default=LIMIT, help="ile najnowszych odcinków w feedzie (domyślnie %d)" % LIMIT)
    parser.add_argument("--pause", type=float, default=0.2, help="przerwa między podcastami (s)")
    parser.add_argument("--scrape-categories", default=",".join(SCRAPED),
                        help="kategorie podcastów bez RSS, które czytamy ze strony (domyślnie: %s; pusty tekst wyłącza)" % ",".join(SCRAPED))
    parser.add_argument("--verbose", action="store_true", help="w logu także każdy zapisany plik i podcast bez feedu")
    args = parser.parse_args()
    stations = [s.strip() for s in args.stations.split(",") if s.strip()]
    say = lambda text: print("%s %s" % (time.strftime("%F %T"), text), flush=True)
    try:
        rows = pp.collect(stations, check=False, pause=0, progress=lambda text: None)
    except pp.SiteChanged as error:
        say("BŁĄD: %s Poprzednie pliki zostają." % error)
        sys.exit(1)
    except OSError as error:
        say("BŁĄD: nie udało się pobrać listy podcastów: %s. Poprzednie pliki zostają." % error)
        sys.exit(1)
    quiet = lambda text: say(text) if text.startswith("BŁĄD") else None
    scrape = tuple(c.strip() for c in args.scrape_categories.split(",") if c.strip())
    stats = update(args.output_dir, rows, limit=args.limit, pause=args.pause, log=say if args.verbose else quiet, scrape=scrape)
    shows = update_shows(args.output_dir, SHOWS, limit=args.limit, log=say if args.verbose else quiet)
    say("audycji ze strony %d: zapisano %d, bez zmian %d, błędy %d" % (len(SHOWS), shows["written"], shows["same"], shows["failed"]))
    say("podcastów %d: zapisano %d (ze strony %d), bez zmian %d, bez feedu %d, błędy %d" % (
        len(rows), stats["written"] + stats["scraped"], stats["scraped"], stats["same"], stats["nofeed"], stats["failed"]))


if __name__ == "__main__":
    main()
