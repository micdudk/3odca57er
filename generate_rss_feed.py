#!/usr/bin/env python3
"""
Generator RSS dla podcastów z Radia 357
Pozwala stworzyć własny plik RSS do subskrypcji w aplikacjach podcastowych
"""

import requests
import json
import time
import xml.etree.ElementTree as ET
from datetime import datetime
import argparse
import getpass
import os
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, tostring
from xml.dom import minidom

API_BASE = "https://static.radio357.pl/api/content/v1"
GATEWAY_BASE = "https://gateway.r357.eu/api"
AUTH_BASE = "https://auth.r357.eu/api"
TOKEN_FILE = Path.home() / ".radio357_token"

# Adresy audio starszych odcinków są brane z poprzedniego pliku RSS, a nie pytane od nowa.
# Odcinki młodsze niż tyle dni (np. zmieniające dostęp z patronów na wszystkich) pytamy zawsze.
FRESH_DAYS = 21

def get_program_info(program_id):
    """Pobierz informacje o programie"""
    url = f"{API_BASE}/programs/{program_id}"
    resp = requests.get(url, timeout=10)
    resp.raise_for_status()
    return resp.json()

def get_program_episodes(program_id, page=0):
    """Pobierz listę odcinków programu"""
    url = f"{API_BASE}/programs/{program_id}/podcasts"
    params = {"page": page}
    resp = requests.get(url, params=params, timeout=10)
    resp.raise_for_status()
    return resp.json()

class Auth:
    """Klasa do zarządzania autoryzacją"""
    def __init__(self, token_file=TOKEN_FILE):
        self.token_file = token_file
        self.access_token = None
        self.refresh_token = None
        self.load_tokens()
    
    def load_tokens(self):
        if self.token_file.exists():
            try:
                with open(self.token_file, 'r') as f:
                    data = json.load(f)
                    self.access_token = data.get('accessToken')
                    self.refresh_token = data.get('refreshToken')
            except:
                pass
    
    def save_tokens(self, access_token, refresh_token):
        self.access_token = access_token
        self.refresh_token = refresh_token
        try:
            with open(self.token_file, 'w') as f:
                json.dump({'accessToken': access_token, 'refreshToken': refresh_token}, f)
            os.chmod(self.token_file, 0o600)
        except:
            pass
    
    def login(self, email, password):
        url = f"{AUTH_BASE}/auth/login"
        try:
            resp = requests.post(url, json={"email": email, "password": password}, timeout=10)
            if resp.status_code == 200:
                result = resp.json()
                self.save_tokens(result.get('accessToken'), result.get('refreshToken'))
                return True
        except:
            pass
        return False
    
    def refresh(self):
        if not self.refresh_token:
            return False
        url = f"{AUTH_BASE}/auth/refresh"
        try:
            resp = requests.post(url, json={"refreshToken": self.refresh_token}, timeout=10)
            if resp.status_code == 200:
                result = resp.json()
                self.save_tokens(result.get('accessToken'), result.get('refreshToken'))
                return True
        except:
            pass
        return False
    
    def get_headers(self):
        if self.access_token:
            return {"Authorization": f"Bearer {self.access_token}"}
        return {}
    
    def is_authenticated(self):
        return self.access_token is not None

def get_audio_url(podcast_id, auth=None):
    """Pobierz URL do pliku audio dla danego odcinka"""
    url = f"{GATEWAY_BASE}/content/podcast/{podcast_id}/url"
    headers = auth.get_headers() if auth else {}
    
    try:
        resp = requests.get(url, headers=headers, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            return data.get("url")
        elif resp.status_code == 401 and auth and auth.is_authenticated():
            if auth.refresh():
                headers = auth.get_headers()
                resp = requests.get(url, headers=headers, timeout=10)
                if resp.status_code == 200:
                    data = resp.json()
                    return data.get("url")
        return None
    except:
        return None

def fetch_all_episodes_checked(program_id, max_episodes=100):
    """Pobierz odcinki programu (z limitem): (lista, czy_kompletna).
    Lista jest niekompletna, gdy pobranie którejś strony się nie udało."""
    all_episodes = []
    page = 0
    complete = True
    
    while len(all_episodes) < max_episodes:
        try:
            data = get_program_episodes(program_id, page)
            
            if "_embedded" in data and "podcasts" in data["_embedded"]:
                episodes = data["_embedded"]["podcasts"]
                if not episodes:
                    break
                    
                all_episodes.extend(episodes)
                
                if len(episodes) < 250:
                    break
                    
                page += 1
            else:
                break
                
        except Exception as e:
            print(f"Błąd pobierania strony {page}: {e}")
            complete = False
            break
    
    return all_episodes[:max_episodes], complete

def fetch_all_episodes(program_id, max_episodes=100):
    """Pobierz wszystkie odcinki programu (z limitem)"""
    return fetch_all_episodes_checked(program_id, max_episodes)[0]

def load_cached_urls(path, program_id):
    """Adresy audio z poprzedniego pliku RSS: {id odcinka: adres}. Pusty słownik, gdy pliku nie ma
    albo jest uszkodzony (wtedy po prostu pytamy o wszystko)."""
    try:
        root = ET.parse(path).getroot()
    except Exception:
        return {}
    prefix = f"radio357-{program_id}-"
    cached = {}
    for item in root.iter('item'):
        guid = item.find('guid')
        enclosure = item.find('enclosure')
        if guid is None or enclosure is None or not guid.text or not guid.text.startswith(prefix):
            continue
        url = enclosure.get('url')
        if url:
            cached[guid.text[len(prefix):]] = url
    return cached

def needs_lookup(episode_id, published_at, cached, now_ms, refresh=False):
    """Czy trzeba zapytać o adres audio: nowy odcinek, świeży albo wymuszone odświeżenie."""
    if refresh or episode_id not in cached:
        return True
    if not isinstance(published_at, (int, float)):
        return True
    return now_ms - published_at < FRESH_DAYS * 86400 * 1000

def generate_rss_feed(program_id, output_file, max_episodes=50, include_exclusive=False, auth=None,
                      refresh_urls=False, throttle=0.0):
    """Generuj plik RSS dla danego programu.

    Adresy audio starszych odcinków są brane z poprzedniego pliku (refresh_urls=True pyta o wszystkie),
    throttle to przerwa w sekundach po każdym zapytaniu do bramki."""
    
    print(f"Generowanie RSS feed dla programu ID: {program_id}")
    
    # Pobierz informacje o programie
    try:
        program_info = get_program_info(program_id)
        program_name = program_info.get("name", "3odca57er")
        program_desc = program_info.get("desc", "")
        program_image = program_info.get("image", "")
    except Exception as e:
        print(f"✗ Błąd pobierania informacji o programie: {e}")
        return False
    
    print(f"Program: {program_name}")
    
    # Pobierz odcinki
    if max_episodes >= 99999:
        print(f"Pobieranie wszystkich dostępnych odcinków...")
    else:
        print(f"Pobieranie odcinków (maksymalnie {max_episodes})...")
    episodes, complete = fetch_all_episodes_checked(program_id, max_episodes)
    print(f"Znaleziono: {len(episodes)} odcinków")
    
    # Niepełna lista nie może zastąpić dobrego pliku (ani zacząć nowego)
    if not complete:
        print("✗ Lista odcinków jest niekompletna, zostawiam poprzedni plik bez zmian")
        return False
    if not episodes and os.path.exists(output_file):
        print("✗ API nie zwróciło żadnych odcinków, a plik już istnieje: zostawiam go bez zmian")
        return False
    
    cached = {} if refresh_urls else load_cached_urls(output_file, program_id)
    now_ms = time.time() * 1000
    asked_count = 0
    reused_count = 0
    
    # Utwórz RSS feed
    rss = Element('rss', {
        'version': '2.0',
        'xmlns:itunes': 'http://www.itunes.com/dtds/podcast-1.0.dtd',
        'xmlns:content': 'http://purl.org/rss/1.0/modules/content/'
    })
    
    channel = SubElement(rss, 'channel')
    
    # Metadane kanału
    title = SubElement(channel, 'title')
    title.text = program_name
    
    link = SubElement(channel, 'link')
    link.text = f"https://radio357.pl/podcasty/audycje/"
    
    description = SubElement(channel, 'description')
    description.text = program_desc or f"Podcast {program_name} z Radia 357"
    
    language = SubElement(channel, 'language')
    language.text = 'pl-PL'
    
    if program_image:
        image = SubElement(channel, 'image')
        image_url = SubElement(image, 'url')
        image_url.text = program_image
        image_title = SubElement(image, 'title')
        image_title.text = program_name
        image_link = SubElement(image, 'link')
        image_link.text = f"https://radio357.pl/"
    
    # iTunes specific
    itunes_author = SubElement(channel, 'itunes:author')
    itunes_author.text = "Radia 357"
    
    itunes_summary = SubElement(channel, 'itunes:summary')
    itunes_summary.text = program_desc or f"Podcast {program_name}"
    
    if program_image:
        itunes_image = SubElement(channel, 'itunes:image', {'href': program_image})
    
    itunes_category = SubElement(channel, 'itunes:category', {'text': 'Arts'})
    
    # Dodaj odcinki
    added_count = 0
    skipped_count = 0
    
    for episode in episodes:
        episode_id = episode.get("id")
        episode_title = episode.get("title", f"Odcinek {episode_id}")
        episode_subtitle = episode.get("subTitle", "")
        episode_desc = episode.get("description", "")
        episode_desc_rich = episode.get("descriptionRich", "")
        published_at = episode.get("publishedAt", 0)
        is_free = episode.get("isFree", True)
        duration = episode.get("duration", 0)
        episode_image = episode.get("image", program_image)
        
        # Autorzy/prowadzący
        team = episode.get("team") or []
        authors = [member.get("name", "") for member in team if member.get("name")]
        author_emails = [member.get("email", "") for member in team if member.get("email")]
        
        # Kategorie
        categories = episode.get("categories") or []
        category_names = [cat.get("name", "") for cat in categories if cat.get("name")]
        
        # Pomiń treści dla patronów jeśli nie chcemy ich includować
        if not is_free and not include_exclusive:
            skipped_count += 1
            continue
        
        # Pobierz URL audio: starsze odcinki z poprzedniego pliku, o nowe i świeże pytamy
        if needs_lookup(episode_id, published_at, cached, now_ms, refresh_urls):
            audio_url = get_audio_url(episode_id, auth)
            asked_count += 1
            if throttle:
                time.sleep(throttle)
            if not audio_url and episode_id in cached:
                audio_url = cached[episode_id]          # bramka zawiodła: zostaje to, co było
                print(f"  ↺ Zostawiono poprzedni adres: {episode_title}")
        else:
            audio_url = cached[episode_id]
            reused_count += 1
        # API potrafi zwrócić adres ze spacją na początku: czytniki RSS mogą go nie przyjąć
        audio_url = audio_url.strip() if audio_url else audio_url
        
        if not audio_url:
            if not is_free:
                print(f"  ⊘ Pominięto (tylko dla patronów): {episode_title}")
            else:
                print(f"  ✗ Brak URL audio: {episode_title}")
            skipped_count += 1
            continue
        
        # Konwertuj timestamp na RFC 2822 format
        if isinstance(published_at, int):
            pub_date = datetime.fromtimestamp(published_at / 1000)
        else:
            pub_date = datetime.now()
        
        pub_date_str = pub_date.strftime('%a, %d %b %Y %H:%M:%S +0000')
        
        # Dodaj item do RSS
        item = SubElement(channel, 'item')
        
        item_title = SubElement(item, 'title')
        item_title.text = episode_title
        
        # Dodaj podtytuł jeśli istnieje
        if episode_subtitle:
            full_title = f"{episode_title} {episode_subtitle}"
            item_title.text = full_title
        
        item_link = SubElement(item, 'link')
        item_link.text = f"https://radio357.pl/podcasty/audycje/odcinek/{episode_id}/"
        
        item_guid = SubElement(item, 'guid', {'isPermaLink': 'false'})
        item_guid.text = f"radio357-{program_id}-{episode_id}"
        
        item_pubDate = SubElement(item, 'pubDate')
        item_pubDate.text = pub_date_str
        
        # Autor(zy)
        if authors:
            # RSS 2.0 author (wymaga email)
            if author_emails:
                item_author = SubElement(item, 'author')
                item_author.text = f"{author_emails[0]} ({authors[0]})"
            
            # iTunes author (może być samo imię)
            itunes_author = SubElement(item, 'itunes:author')
            itunes_author.text = ", ".join(authors)
        
        # Kategorie
        for cat_name in category_names:
            item_category = SubElement(item, 'category')
            item_category.text = cat_name
        
        # Opis - użyj HTML jeśli dostępny, w przeciwnym razie zwykły tekst
        description_text = episode_desc_rich if episode_desc_rich else (episode_desc or episode_title)
        
        item_description = SubElement(item, 'description')
        item_description.text = description_text
        
        # Content:encoded dla bogatszego HTML (jeśli dostępny)
        if episode_desc_rich:
            content_encoded = SubElement(item, 'content:encoded')
            content_encoded.text = episode_desc_rich
        
        item_enclosure = SubElement(item, 'enclosure', {
            'url': audio_url,
            'type': 'audio/mpeg'
        })
        
        # iTunes specific
        if duration > 0:
            hours = duration // 3600
            minutes = (duration % 3600) // 60
            seconds = duration % 60
            duration_str = f"{hours}:{minutes:02d}:{seconds:02d}" if hours > 0 else f"{minutes}:{seconds:02d}"
            
            itunes_duration = SubElement(item, 'itunes:duration')
            itunes_duration.text = duration_str
        
        # iTunes subtitle (krótki opis)
        if episode_subtitle or episode_desc:
            itunes_subtitle = SubElement(item, 'itunes:subtitle')
            itunes_subtitle.text = episode_subtitle if episode_subtitle else (episode_desc[:250] if episode_desc else "")
        
        # iTunes summary (pełny opis)
        itunes_summary = SubElement(item, 'itunes:summary')
        itunes_summary.text = episode_desc or episode_title
        
        if episode_image:
            itunes_item_image = SubElement(item, 'itunes:image', {'href': episode_image})
        
        added_count += 1
        print(f"  ✓ Dodano: {episode_title}")
    
    # Zapisz do pliku
    xml_str = minidom.parseString(tostring(rss, encoding='utf-8')).toprettyxml(indent="  ", encoding='utf-8')
    
    # Zapis atomowy: najpierw plik tymczasowy, potem podmiana (przerwanie nie ucina feedu)
    temp_file = f"{output_file}.tmp"
    try:
        with open(temp_file, 'wb') as f:
            f.write(xml_str)
        os.replace(temp_file, output_file)
    except BaseException:
        if os.path.exists(temp_file):
            os.remove(temp_file)
        raise
    
    print(f"\n{'='*60}")
    print(f"✓ RSS feed zapisany: {output_file}")
    print(f"  Dodano odcinków: {added_count}")
    print(f"  Pominięto: {skipped_count}")
    print(f"  Zapytań o adres audio: {asked_count}, z poprzedniego pliku: {reused_count}")
    print(f"{'='*60}")
    
    return True

def main():
    parser = argparse.ArgumentParser(
        description='Generowanie RSS feed dla podcastów Radia 357'
    )
    parser.add_argument('program_id', help='ID programu')
    parser.add_argument('-o', '--output', default='radio357_feed.xml', help='Nazwa pliku wyjściowego (domyślnie: radio357_feed.xml)')
    parser.add_argument('-n', '--max-episodes', type=int, default=50, help='Maksymalna liczba odcinków (domyślnie: 50)')
    parser.add_argument('--all', action='store_true', help='Pobierz wszystkie dostępne odcinki (ignoruje -n)')
    parser.add_argument('--free-only', action='store_true', help='Pobierz tylko darmowe odcinki (bez treści dla patronów)')
    parser.add_argument('--login', action='store_true', help='Zaloguj się (dla treści tylko dla patronów)')
    parser.add_argument('--login-email', help='Email do logowania (dla treści patronów)')
    parser.add_argument('--login-password', help='Hasło do logowania (dla treści patronów)')
    parser.add_argument('--token-file', help=f'Plik z tokenami (domyślnie: {TOKEN_FILE})')
    parser.add_argument('--refresh-urls', action='store_true', help='Zapytaj o adres audio każdego odcinka (domyślnie starsze są brane z poprzedniego pliku)')
    parser.add_argument('--throttle', type=float, default=0.0, help='Przerwa w sekundach po każdym zapytaniu o adres audio')
    
    args = parser.parse_args()
    
    # Inicjalizuj autoryzację
    token_file = Path(args.token_file) if args.token_file else TOKEN_FILE
    auth = Auth(token_file)
    
    # Jeśli --all, ustaw bardzo dużą liczbę odcinków
    if args.all:
        args.max_episodes = 99999
    
    # Logowanie
    if args.login:
        email = args.login_email or input("Email: ")
        password = args.login_password or getpass.getpass("Hasło: ")
        
        if auth.login(email, password):
            print("✓ Zalogowano pomyślnie\n")
        else:
            print("✗ Logowanie nie powiodło się\n")
            auth = None
    
    generate_rss_feed(
        args.program_id,
        args.output,
        max_episodes=args.max_episodes,
        include_exclusive=not args.free_only,  # Domyślnie True, chyba że --free-only
        auth=auth,
        refresh_urls=args.refresh_urls,
        throttle=args.throttle
    )

if __name__ == "__main__":
    main()
