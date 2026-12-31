"""Generic HTML/PDF extraction for supplied URLs, with explicit incomplete states.

DOM order, table cells, image sources and PDF page numbers are evidence. HTTP
success alone never establishes extraction success. No bank-specific routing.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit, unquote

from bs4 import BeautifulSoup, Comment

from common.config import DATA_DIR
from common.extraction import extract_url_meta, build_field_evidence
from common.extraction_gate import scan_key_facts


def blocked_html(html: str) -> bool:
    soup = BeautifulSoup(html, 'html.parser')
    text = soup.get_text(' ', strip=True)
    title = soup.title.get_text(' ', strip=True).lower() if soup.title else ''
    return bool(
        (len(text) < 1500 and re.search(
            r'访问异常|访问被拒绝|访问验证|安全验证|人机验证|access denied|request rejected|'
            r'checking your browser|incident ID', text, re.I))
        or (title in {'error', '403 forbidden', '404 not found', '502 bad gateway'})
        or (not text and not soup.find(['img', 'iframe', 'embed', 'object']))
    )


def _result(url: str, title: str, blocks: list[dict], reasons: list[str], **extra) -> dict:
    evidence = []
    for block in blocks:
        for fact in scan_key_facts(block['text']):
            evidence.append(build_field_evidence(
                fact['match'], fact['field'],
                'ocr' if block['type'] == 'ocr_fact' else 'page_text',
                image_id=block.get('image_id', ''), quote=block['text'],
                confidence=block.get('confidence', .95),
            ))
    return dict(url=url, title=title, content='\n'.join(b['text'] for b in blocks),
                content_blocks=blocks, field_evidence=evidence,
                extraction_status='NEEDS_REVIEW' if reasons else 'SUCCESS',
                review_reasons=reasons, fetch_status='ok',
                evidence_coverage=0.0 if reasons else 1.0,
                **{k: v for k, v in extract_url_meta(url).items() if k != 'source_url'},
                source_url=url, **extra)


def _table_text(table) -> str:
    """Expand row/column spans so a row retains its identifying labels."""
    grid = {}
    rows = table.find_all('tr')
    for row_index, row in enumerate(rows):
        col = 0
        for cell in row.find_all(['td', 'th'], recursive=False):
            while (row_index, col) in grid:
                col += 1
            text = cell.get_text(' ', strip=True)
            try:
                rowspan = max(1, min(100, int(cell.get('rowspan', 1))))
                colspan = max(1, min(100, int(cell.get('colspan', 1))))
            except ValueError:
                rowspan = colspan = 1
            for dr in range(rowspan):
                for dc in range(colspan):
                    grid[row_index + dr, col + dc] = text
            col += colspan
    width = max((c for _, c in grid), default=-1) + 1
    return '\n'.join(' | '.join(grid.get((r, c), '') for c in range(width))
                     for r in range(len(rows)))


def _ocr_image(source: str, url: str, index: int) -> dict:
    from common.ocr import OCRModule
    workdir = DATA_DIR / 'temp' / 'web_documents' / extract_url_meta(url)['url_hash']
    engine = OCRModule(workdir=workdir, config={
        'skip_leading': 0, 'skip_trailing': 0,
        'filter_qt_code': False, 'filter_small_images': False,
    })
    item = {'image_id': f'web-image-{index}', 'url': source,
            'local_path': source if not source.startswith(('http://', 'https://')) and Path(source).is_file() else ''}
    try:
        if not item['local_path']:
            from PIL import Image
            local = workdir / f'image-{index}.img'
            downloaded = engine.download_image(source, local)
            try:
                if not downloaded:
                    raise ValueError('image download failed')
                with Image.open(downloaded) as image:
                    image.verify()
            except Exception:
                data, _ = browser_document(source)
                local.write_bytes(data)
                with Image.open(local) as image:
                    image.verify()
            item['local_path'] = str(local)
        results = engine.ocr_images([item], force=True)
        result = results[0] if results else {}
        return {'type': 'ocr_fact', 'text': '\n'.join(result.get('texts', [])),
                'image_id': item['image_id'], 'source_url': source,
                'confidence': result.get('confidence', 0),
                'status': result.get('status', 'failed')}
    except Exception as exc:
        return dict(type='ocr_fact', text='', image_id=item['image_id'],
                    source_url=source, confidence=0, status='failed', error=str(exc))


def extract_html(html: str, url: str, *, ocr_image=None) -> dict:
    if blocked_html(html):
        raise ValueError('访问异常或浏览器校验页，未取得正文')
    soup = BeautifulSoup(html, 'html.parser')
    meta_title = soup.select_one('meta[property="og:title"], meta[name="ArticleTitle"]')
    heading = soup.select_one('h1, .article-title, .article_title, .title, .p1')
    title = (meta_title.get('content', '') if meta_title else '') or (
        heading.get_text(' ', strip=True) if heading else '') or (
        soup.title.get_text(' ', strip=True) if soup.title else '无标题')
    date = soup.select_one('meta[name="PubDate"], meta[name="publishdate"], time, .datetime, .publish-time')
    publish_time = (date.get('content') or date.get('datetime') or date.get_text(' ', strip=True)) if date else ''
    root = soup.select_one('.TRS_Editor, .cmscont, .article-content, .article_content, '
                           '.detail-content, .detail_content, .main_con, article, main, #content')
    if root is None:
        # A CMS without semantic attributes: paragraphs and tables identify the
        # narrowest useful ancestor; readability remains optional.
        candidates = soup.find_all(['div', 'section', 'body'])
        root = max(candidates, key=lambda n: sum(len(p.get_text(strip=True)) for p in n.find_all('p'))
                   / max(1, len(n.find_all('a')) + 1), default=soup)
    for node in list(root.select('script, style, nav, header, footer, aside, noscript')):
        node.decompose()
    blocks, reasons, images, attachments = [], [], [], []
    ocr_image = ocr_image or _ocr_image

    def walk(node):
        if isinstance(node, Comment):
            return
        if not getattr(node, 'name', None):
            text = str(node).strip()
            if text:
                blocks.append({'type': 'article_text', 'text': text, 'confidence': .95})
            return
        if node.name == 'table':
            if node.find('table') or any(
                not str(cell.get(span, 1)).isdigit() or not 1 <= int(cell.get(span, 1)) <= 100
                for cell in node.find_all(['td', 'th']) for span in ['rowspan', 'colspan']
            ):
                reasons.append('html_table_structure_requires_review')
            blocks.append({'type': 'article_text', 'text': _table_text(node),
                           'format': 'table', 'confidence': .95})
            for image in node.find_all('img'):
                walk(image)
            return
        if node.name == 'img':
            source = node.get('data-src') or node.get('src', '')
            if not source or source.startswith('data:'):
                reasons.append('unreadable_inline_image')
                return
            source = urljoin(url, source)
            if source in images:
                return
            images.append(source)
            block = ocr_image(source, url, len(images))
            if block.get('text'):
                blocks.append(block)
            if block.get('status') != 'done' or not block.get('text'):
                reasons.append('body_image_ocr_failed')
            elif block.get('confidence', 0) < .9:
                reasons.append('body_image_low_confidence')
            # Line OCR cannot establish column associations in pricing tables.
            if re.search(r'收费|费率|调整前|调整后|标准', block.get('text', '')):
                reasons.append('image_table_layout_requires_review')
            return
        if node.name == 'a' and node.get('href'):
            target = urljoin(url, node['href'])
            if re.search(r'\.(pdf|docx?|xlsx?)(?:[?#]|$)', target, re.I):
                attachments.append({'url': target, 'title': node.get_text(' ', strip=True)})
                reasons.append('attachment_not_extracted')
        # Keep paragraph boundaries and inline phrases together.
        if node.name in {'p', 'li', 'h1', 'h2', 'h3', 'h4'} and not node.find(['img', 'table', 'a']):
            text = node.get_text(' ', strip=True)
            if text:
                blocks.append({'type': 'article_text', 'text': text, 'confidence': .95})
        else:
            for child in node.children:
                walk(child)

    walk(root)
    if not any(b['text'].strip() for b in blocks):
        reasons.append('empty_body')
    return _result(url, title, blocks, list(dict.fromkeys(reasons)),
                   publish_time=publish_time, body_images=images, attachments=attachments,
                   ocr_status=('done' if not any('ocr_failed' in r for r in reasons) else 'failed') if images else 'skipped')


def extract_pdf(data: bytes, url: str) -> dict:
    import pymupdf as fitz
    blocks, reasons = [], []
    with fitz.open(stream=data, filetype='pdf') as doc:
        metadata = dict(doc.metadata or {})
        title = metadata.get('title') or ''
        if not len(doc):
            reasons.append('empty_pdf')
        for index, page in enumerate(doc):
            text = page.get_text(sort=True).strip()
            if not text:
                reasons.append(f'pdf_page_{index + 1}_requires_ocr')
            else:
                blocks.append({'type': 'article_text', 'text': text,
                               'page_number': index + 1, 'confidence': .95})
                if page.get_images():
                    reasons.append(f'pdf_page_{index + 1}_has_unverified_images')
                # Cell extraction is separate from the visual reading order.
                # Never carry empty merged cells across pages by guesswork.
                if hasattr(page, 'find_tables'):
                    try:
                        tables = page.find_tables().tables
                        for table_index, table in enumerate(tables):
                            rows = table.extract()
                            table_text = '\n'.join(' | '.join((cell or '').replace('\n', '') for cell in row)
                                                   for row in rows)
                            blocks.append({'type': 'article_text', 'text': table_text,
                                           'format': 'table', 'page_number': index + 1,
                                           'table_index': table_index + 1, 'confidence': .95})
                    except Exception:
                        reasons.append(f'pdf_page_{index + 1}_table_extraction_failed')
        if not title and blocks:
            title = blocks[0]['text'].splitlines()[0]
        # PDF text order alone cannot certify merged table cells.
        if any(re.search(r'收费|费率|服务价格|价目', b['text']) for b in blocks):
            reasons.append('pdf_table_layout_requires_review')
    return _result(url, title or unquote(urlsplit(url).path.rsplit('/', 1)[-1]),
                   blocks, reasons, document_type='pdf', ocr_status='skipped',
                   document_metadata=metadata)


def browser_document(url: str) -> tuple[bytes, str]:
    """Optional browser fallback; use normal site JavaScript and browser cookies."""
    from playwright.sync_api import sync_playwright
    captured = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, channel='chrome')
        try:
            page = browser.new_page(accept_downloads=True)
            def capture(response):
                if ('application/pdf' in response.headers.get('content-type', '')
                        or response.headers.get('content-type', '').startswith('image/')):
                    try:
                        data = response.body()
                        if response.url.split('?', 1)[0] == url.split('?', 1)[0] and data.startswith((b'%PDF-', b'\xff\xd8', b'\x89PNG')):
                            captured.append(data)
                    except Exception:
                        pass
            page.on('response', capture)
            try:
                page.goto(url, wait_until='domcontentloaded', timeout=30000)
            except Exception:
                if not captured and not urlsplit(url).path.lower().endswith('.pdf'):
                    raise
            for _ in range(10):
                if captured:
                    return captured[-1], 'application/pdf' if captured[-1].startswith(b'%PDF-') else 'image/*'
                page.wait_for_timeout(500)
            if urlsplit(url).path.lower().endswith(('.pdf', '.jpg', '.jpeg', '.png')):
                response = page.context.request.get(url, timeout=30000)
                return response.body(), response.headers.get('content-type', '')
            return page.content().encode('utf-8'), 'text/html; charset=utf-8'
        finally:
            browser.close()
