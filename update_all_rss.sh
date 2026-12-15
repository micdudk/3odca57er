#!/bin/bash
# Odświeża feedy RSS audycji Radia 357 (lista w config.txt).
# Dodatkowe argumenty idą do generatora, np. --refresh-urls (pełne odświeżenie adresów audio).
cd /root/3odca57er
python3 generate_all_feeds.py \
  --config config.txt \
  --output-dir /storage/radio/RSS \
  --all "$@"
echo "$(date): Zaktualizowano ${*:+($*)}" >> ~/rss_update.log
