"""Check reference discovery and PDF parsing through the bank scraper.

The old user-supplied PDF is an archived fixture, not an injected news entry.
The current reference is discovered from the configured fee column.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'news-analyzer' / 'scripts'))
import website_scraper as scraper
from fetch_sources import URLS

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
folder = Path(__file__).parent
bank = scraper.BANK_CONFIGS['宁波银行']
entries = scraper.fetch_list_page(bank)
(folder / 'ningbo_discovered_with_references.json').write_text(
    json.dumps(entries, ensure_ascii=False, indent=2), encoding='utf-8')
references = [e for e in entries if e.get('reference_document')]
print('Reference documents discovered:', len(references), flush=True)
results = []
for reference in references:
    # Select the bank-card section for this regression only, after discovery.
    if '/yhkfw/' not in reference['url']:
        continue
    detail = scraper.fetch_detail_page(reference['url'], bank)
    results.append({'discovered_entry': reference, 'detail': detail})
    print('Current bank-card reference:', reference['url'],
          (detail or {}).get('extraction_status'),
          len((detail or {}).get('content', '')), flush=True)
archive = folder / 'reference.pdf'
if archive.exists():
    data = archive.read_bytes()
    response = SimpleNamespace(content=data, raise_for_status=lambda: None)
    detail = scraper.fetch_detail_page(URLS[2], bank,
        SimpleNamespace(get=lambda *a, **k: response))
    results.append({'archived_fixture': True, 'detail': detail})
    print('Archived bank-card reference:', detail['document_type'],
          len(detail['content_blocks']), detail['extraction_status'], flush=True)
(folder / 'reference_results.json').write_text(
    json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
