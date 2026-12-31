"""Configured lists -> scrape_bank -> Mode C merge -> report, without article injection."""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'news-analyzer/scripts'))
import website_scraper as scraper
from src.agent import step3_merge, step4_generate_md_report

FOLDER = Path(__file__).parent
NAMES = ['交通银行', '顺德农商银行', '浦发银行']

def run(name):
    bank = scraper.BANK_CONFIGS[name]
    entries = scraper.fetch_list_page(bank)
    (FOLDER / f'{name}.discovered.json').write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding='utf-8')
    print(name, 'discovered:', len(entries), flush=True)
    items = scraper.scrape_bank(bank, since=datetime(2026, 12, 28), until=datetime(2026, 12, 31, 23, 59, 59))
    (FOLDER / f'{name}.items.json').write_text(json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2), encoding='utf-8')
    print(name, 'items:', len(items), flush=True)
    return items

if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    groups = list(ThreadPoolExecutor(3).map(run, NAMES))
    batch = step3_merge([], [item for group in groups for item in group], batch_label='银行公告补充回归')
    batch.save_json(str(FOLDER / 'batch.json'))
    report = step4_generate_md_report(batch, output_dir=str(FOLDER))
    print('Report:', report, flush=True)
