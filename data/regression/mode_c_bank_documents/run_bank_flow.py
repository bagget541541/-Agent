"""Live regression: configured bank lists -> scrape_bank -> Mode C merge/report.

No article URL is injected into discovery. Older reference PDFs are recorded
by list discovery, and tested separately with their publication date window.
"""
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'news-analyzer' / 'scripts'))
import website_scraper as scraper
from src.agent import step3_merge, step4_generate_md_report

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
folder = Path(__file__).parent
all_items = []
discovered = {}
for name in ['民生银行', '宁波银行']:
    bank = scraper.BANK_CONFIGS[name]
    entries = scraper.fetch_list_page(bank)
    discovered[name] = entries
    print(name, 'discovered', len(entries), flush=True)
    (folder / 'discovered.json').write_text(json.dumps(discovered, ensure_ascii=False, indent=2), encoding='utf-8')
    items = scraper.scrape_bank(bank, since=datetime(2026, 12, 28), until=datetime(2026, 12, 31, 23, 59, 59))
    all_items.extend(items)
    (folder / 'bank_items.json').write_text(json.dumps([i.to_dict() for i in all_items], ensure_ascii=False, indent=2), encoding='utf-8')
batch = step3_merge([], all_items, batch_label='银行公告流程回归')
batch.save_json(str(folder / 'bank_batch.json'))
step4_generate_md_report(batch, output_dir=str(folder))
