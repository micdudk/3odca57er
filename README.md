# Radio 357 Podcast Tools 📻

Narzędzia do pobierania podcastów i generowania feedów RSS z [Radia 357](https://radio357.pl).

## 🚀 Instalacja

```bash
pip install -r requirements.txt
```

## 📥 Pobieranie podcastów

```bash
# Interaktywnie (poleci)
python3 podcaster357.py

# Konkretny program
python3 podcaster357.py --id 100064080 --last 5
```

## 📡 Generowanie feedów RSS

### Według audycji
```bash
# Pojedyncza audycja
python3 generate_rss_feed.py 100064080

# Wiele audycji (z config.txt)
python3 generate_all_feeds.py
```

Przy kolejnych uruchomieniach generator **pyta bramkę Radia 357 o adres audio tylko dla nowych
i świeżych odcinków** (młodszych niż 21 dni). Adresy starszych bierze z poprzedniego pliku RSS,
więc odświeżenie feedu z setkami odcinków trwa sekundy, a nie minuty.

```bash
python3 generate_all_feeds.py --refresh-urls   # zapytaj o adres każdego odcinka (np. raz w tygodniu)
python3 generate_all_feeds.py --throttle 0.05  # przerwa 0,05 s po każdym zapytaniu (pierwsze budowanie dużych feedów)
```

W `config.txt` można ograniczyć feed dużej audycji do N najnowszych odcinków komentarzem nad ID
(dla starszego kodu to zwykły komentarz, więc audycja nie znika z listy):

```
# limit 150
# Ranek
26
```

Plik RSS jest zapisywany atomowo, a niepełna lista odcinków z API (błąd strony albo pusta odpowiedź przy
istniejącym feedzie) **nie nadpisuje** poprzedniego pliku. Nazwy plików to same litery ASCII, cyfry i `_`.

### Według autora
```bash
# Interaktywnie - wybierz z listy
python3 generate_author_feed_by_id.py

# Lub podaj ID autora
python3 generate_author_feed_by_id.py piotr.stelmach@radio357.pl

# Feedy dla WSZYSTKICH autorów (batch)
python3 generate_author_feed_by_id.py --all-authors --min-episodes 10

# Zobacz listę autorów
python3 list_authors.py --details
```

## 📥 Pobieranie z feedów

```bash
# Pobierz wszystkie odcinki z feeda
python3 download_from_feed.py feeds/piotr_stelmach.xml

# Do konkretnego katalogu
python3 download_from_feed.py feeds/369.xml -o ~/Podcasts/369
```

## 📻 Podcasty Polskiego Radia (Trójka, Dwójka, Czwórka)

Polskie Radio ma oficjalne feedy RSS (`https://www.polskieradio.pl/rss/<id>`), ale tylko dla podcastów
z włączonym RSS. Skrypt czyta wszystkie strony listy podcastów stacji i sprawdza, które feedy działają:

```bash
python3 polskieradio_podcasts.py                    # tabela: Trójka, Dwójka i Czwórka
python3 polskieradio_podcasts.py --only-feeds       # tylko z feedem
python3 polskieradio_podcasts.py --config > polskieradio.txt   # lista ID do konfiguracji
python3 polskieradio_podcasts.py --stations dwojka  # wybrane stacje
```

Lista pochodzi z danych w kodzie strony, więc zmiana strony może ją zepsuć (skrypt powie to wprost).

### Feedy RSS w katalogu `/storage/radio/RSS` (jak dla Radia 357)

```bash
python3 generate_polskieradio_feeds.py --output-dir /storage/radio/RSS
```

**Podcasty bez oficjalnego RSS** w kategoriach muzycznych (domyślnie `Muzyka` i `Folk`, np. Aksamit, Trójkowy Ekspres,
Jazzowy Klub Dwójki) są czytane ze strony podcastu (odcinki są w jej kodzie, audio pod stałym adresem
`cdn6.polskieradio.pl/cms/dev/audio/all/<id>/audio.mp3`) i zapisywane jako zwykłe feedy. Odcinki, których audio zniknęło
z serwera (starsze odcinki bywają usuwane), są pomijane. Kategorie zmienisz opcją `--scrape-categories` (pusty tekst wyłącza).
Ten tryb zależy od układu strony: przy zmianie skrypt zgłasza błąd i zostawia poprzedni plik. Przebieg trwa kilka minut.

Dla każdego podcastu z oficjalnym feedem zapisuje `<slug>.xml` (małe litery ASCII, cyfry i `_`; nazwa nie
koliduje z feedami 357: obcego pliku nie nadpisuje) z najnowszymi `--limit` odcinków (domyślnie 200). Błąd
pobierania albo pusta odpowiedź nigdy nie kasują poprzedniego pliku. Pełny przebieg trwa około minuty; wystarczy
uruchamiać go raz dziennie (cron). Lista podcastów jest czytana za każdym razem, więc nowe pojawiają się same.

Audycje, które mają nagrania tylko na własnej stronie, a nie podcast (np. „W tonacji Trójki”), są na liście `SHOWS`
w `generate_polskieradio_feeds.py`. Ze strony audycji czytamy najnowsze nagrania (ok. 10) i dopisujemy je do istniejącego
pliku, więc feed z czasem rośnie (do `--limit`). Nowa audycja to jeden wpis: `slug` (nazwa pliku), `title`, `station`, `page`.

## 📂 Pliki

```
podcaster357.py                 # Pobieranie podcastów
generate_rss_feed.py            # Feed (audycja)
generate_all_feeds.py           # Feedy (wiele audycji)
generate_author_feed_by_id.py   # Feed (autor/autorzy)
list_authors.py                 # Lista autorów
download_from_feed.py           # Pobieranie z RSS
config.txt                      # ID programów (po jednym na linię)
update_all_rss.sh              # Odświeżanie feedów 357 (wołane z crona na serwerze)
polskieradio_podcasts.py        # Podcasty Polskiego Radia z feedem RSS
generate_polskieradio_feeds.py  # Feedy RSS Polskiego Radia do /storage/radio/RSS
```

## 💡 Wskazówki

- Tokeny zapisywane w `~/.radio357_token` (automatyczny refresh)
- Użyj `--help` dla pełnej listy opcji
- Wymaga `ffmpeg` dla nowszych odcinków (format HLS)

## ⚠️ Disclaimer

Narzędzie do osobistego użytku. Szanuj prawa autorskie i regulamin Radia 357.
