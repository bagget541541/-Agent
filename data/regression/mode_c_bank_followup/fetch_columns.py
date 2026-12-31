"""Fetch source columns for bank configuration, using existing TLS adapter."""
import sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'news-analyzer/scripts'))
import website_scraper as scraper
from bs4 import BeautifulSoup

FOLDER = Path(__file__).parent
URLS = [
    ('shunde_article', 'https://www.sdebank.com/mainsite/index/ggyw/2026122917341196526/index.html'),
    ('shunde_list', 'https://www.sdebank.com/mainsite/index/ggyw/index.html'),
    ('spdb_list', 'https://www.spdbccc.com.cn/news/zxgg/'),
]

def fetch(pair):
    name, url = pair
    bank = scraper.BankConfig(name='source', list_url=url, insecure=True)
    session = scraper.create_session(bank)
    response = session.get(url, timeout=30)
    response.raise_for_status()
    scraper._set_best_encoding(response)
    (FOLDER / f'{name}.html').write_text(response.text, encoding='utf-8')
    soup = BeautifulSoup(response.text, 'html.parser')
    print(name, len(response.content), soup.get_text(' ', strip=True)[-6500:], flush=True)
    print(name, 'links:', [(a.get_text(' ',strip=True)[:90],a['href']) for a in soup.find_all('a',href=True)
                           if any(x in a['href'] for x in ['202612','ggyw','zxgg'])][-40:], flush=True)

if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    list(ThreadPoolExecutor(3).map(fetch, URLS))
