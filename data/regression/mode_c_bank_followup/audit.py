"""Audit configured bank announcement discovery and detail parsing."""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'news-analyzer/scripts'))
import requests
import website_scraper as scraper

SAMPLES = [
    ('交通银行', 'https://creditcard.bankcomm.com/content/api/noticeDetail?noticeId=1255'),
    ('顺德农商银行', 'https://www.sdebank.com/mainsite/index/ggyw/2026122917341196526/index.html'),
    ('浦发银行', 'https://www.spdbccc.com.cn/news/zxgg/202612/t20261230_18944082.shtml'),
]
FOLDER = Path(__file__).parent

def audit(sample):
    name, url = sample
    result = {'bank': name, 'sample_url': url, 'configured': name in scraper.BANK_CONFIGS}
    try:
        response = requests.get(url, timeout=35, headers={'User-Agent': scraper.DEFAULT_UA})
        response.encoding = response.apparent_encoding or 'utf-8'
        (FOLDER / f'{name}.response').write_bytes(response.content)
        result.update(http_status=response.status_code, content_type=response.headers.get('Content-Type'),
                      response_length=len(response.content))
        print(name, response.status_code, len(response.content), response.text[:250], flush=True)
        if result['configured']:
            bank = scraper.BANK_CONFIGS[name]
            result['detail'] = scraper.fetch_detail_page(url, bank)
            result['entries'] = scraper.fetch_list_page(bank)
            print(name, 'detail=', (result['detail'] or {}).get('title'), 'entries=', len(result['entries']), flush=True)
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
        print(name, result['error'], flush=True)
    (FOLDER / f'{name}.audit.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result

if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    results = list(ThreadPoolExecutor(3).map(audit, SAMPLES))
    (FOLDER / 'before.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
