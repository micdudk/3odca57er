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
import email.utils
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
RETRIES = 2
BACKOFF = 2.0                      # seconds; doubled with every retry
ET.register_namespace("itunes", ITUNES)


def _tag(name):
    return "{%s}%s" % (ITUNES, name)


def _text(parent, name):
    return (parent.findtext(name) or "").strip()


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
    for index, item in enumerate(channel.findall("item")):
        enclosure = item.find("enclosure")
        url = (enclosure.get("url") if enclosure is not None else "") or ""
        if not url.startswith("https://"):
            continue
        try:
            when = email.utils.parsedate_to_datetime(_text(item, "pubDate")).timestamp()
        except (TypeError, ValueError, IndexError):
            when = 0
        episodes.append((when, -index, item, enclosure, url))
    if not episodes:
        return None
    episodes.sort(key=lambda e: (e[0], e[1]), reverse=True)

    page = "%s/podcasty/%s" % (pp.BASE, podcast["slug"])
    title = _text(channel, "title") or podcast["title"]
    image = channel.find(_tag("image"))
    image_url = (image.get("href") if image is not None else "") or _text(channel, "image/url")

    out = ET.Element("rss", version="2.0")
    chan = ET.SubElement(out, "channel")
    ET.SubElement(chan, "title").text = title
    ET.SubElement(chan, "link").text = page
    ET.SubElement(chan, "description").text = _text(channel, "description") or title
    ET.SubElement(chan, "language").text = _text(channel, "language") or "pl"
    ET.SubElement(chan, "generator").text = MARKER
    station = pp.NAMES.get(podcast.get("station") or "")
    if station:
        ET.SubElement(chan, "category").text = station       # which station it belongs to: lists are grouped by it
    if image_url:
        picture = ET.SubElement(chan, "image")
        ET.SubElement(picture, "url").text = image_url
        ET.SubElement(picture, "title").text = title
        ET.SubElement(picture, "link").text = page
    ET.SubElement(chan, _tag("author")).text = _text(channel, _tag("author")) or "Polskie Radio"
    ET.SubElement(chan, _tag("summary")).text = _text(channel, "description") or title
    if image_url:
        ET.SubElement(chan, _tag("image"), href=image_url)
    category = channel.find(_tag("category"))
    if category is not None and category.get("text"):
        ET.SubElement(chan, _tag("category"), text=category.get("text"))

    for when, _, item, enclosure, url in episodes[:limit]:
        entry = ET.SubElement(chan, "item")
        ET.SubElement(entry, "title").text = _text(item, "title")
        ET.SubElement(entry, "link").text = page
        ET.SubElement(entry, "guid", isPermaLink="false").text = _text(item, "guid") or url
        ET.SubElement(entry, "pubDate").text = _text(item, "pubDate")
        description = _text(item, "description")
        if description:
            ET.SubElement(entry, "description").text = description
        ET.SubElement(entry, "enclosure", url=url, type=enclosure.get("type") or "audio/mpeg",
                      **({"length": enclosure.get("length")} if enclosure.get("length") else {}))
        duration = _text(item, _tag("duration"))
        if duration:
            ET.SubElement(entry, _tag("duration")).text = duration
    ET.indent(out, space="  ") if hasattr(ET, "indent") else None
    return ET.tostring(out, encoding="utf-8", xml_declaration=True)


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


def update(out_dir, podcasts, fetch=pp.get, limit=LIMIT, pause=0.2, log=lambda text: None, retries=RETRIES):
    """Writes a feed file per podcast. Returns counts: written, same, nofeed, failed."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stats = dict(written=0, same=0, nofeed=0, failed=0)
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
        if not body.strip():
            stats["nofeed"] += 1
            log("bez feedu: %s" % podcast["title"])
            continue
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
        stats["written"] += 1
        log("zapisano %s" % path.name)
    return stats


def main():
    parser = argparse.ArgumentParser(description="Feedy RSS podcastów Polskiego Radia")
    parser.add_argument("--output-dir", default="feeds", help="katalog na pliki .xml (na serwerze: /storage/radio/RSS)")
    parser.add_argument("--stations", default=",".join(pp.STATIONS), help="np. trojka,dwojka,czworka")
    parser.add_argument("--limit", type=int, default=LIMIT, help="ile najnowszych odcinków w feedzie (domyślnie %d)" % LIMIT)
    parser.add_argument("--pause", type=float, default=0.2, help="przerwa między podcastami (s)")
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
    stats = update(args.output_dir, rows, limit=args.limit, pause=args.pause, log=say if args.verbose else quiet)
    say("podcastów %d: zapisano %d, bez zmian %d, bez feedu %d, błędy %d" % (
        len(rows), stats["written"], stats["same"], stats["nofeed"], stats["failed"]))


if __name__ == "__main__":
    main()
