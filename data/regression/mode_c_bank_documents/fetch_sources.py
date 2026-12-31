"""Download user supplied source documents for a reproducible regression."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import requests

URLS = [
    'https://creditcard.cmbc.com.cn/tyglweb/home/cn/web/customer/import/20261230/20728.shtml',
    'https://www.nbcb.com.cn/mobile/home/important_notices/202612/t20261229_1241897.shtml',
    'https://www.nbcb.com.cn/home_page/jrxx/fwsfcx/sctjj/202605/P020260518705449809015.pdf',
]

def fetch(pair):
    index, url = pair
    response = requests.get(url, timeout=45)
    response.raise_for_status()
    path = Path(__file__).parent / f'{index}{".pdf" if url.endswith(".pdf") else ".html"}'
    path.write_bytes(response.content)
    print(index, response.status_code, len(response.content), response.headers.get('Content-Type'))

if __name__ == '__main__':
    list(ThreadPoolExecutor(3).map(fetch, enumerate(URLS)))
