"""Bank-list regressions: generic documents and production orchestration."""
import importlib.util
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from common.web_documents import extract_html, extract_pdf, blocked_html
from common.normalizer import normalize_item
from src.agent import step3_merge, step4_generate_md_report

PATH = Path(__file__).resolve().parents[2] / 'news-analyzer/scripts/website_scraper.py'
SPEC = importlib.util.spec_from_file_location('bank_document_scraper', PATH)
scraper = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scraper)


def response(html='', data=None):
    return SimpleNamespace(text=html, content=data if data is not None else html.encode(),
                           apparent_encoding='utf-8', encoding='utf-8', headers={},
                           raise_for_status=lambda: None)


def test_any_bank_can_discover_extra_columns_and_direct_pdf(monkeypatch):
    bank = scraper.BankConfig(name='示例银行', list_url='https://example.org/activity/',
                              notice_list_urls=['https://example.org/notices/'])
    html = '<ul><li><a href="202605/fees.pdf">信用卡服务收费价目表</a><span>2026-05-18</span></li></ul>'
    monkeypatch.setattr(scraper, '_fetch_primary_list_page', lambda *a: [])
    entries = scraper.fetch_list_page(bank, SimpleNamespace(get=lambda *a, **k: response(html)))
    assert entries == [{'title': '信用卡服务收费价目表',
                        'url': 'https://example.org/notices/202605/fees.pdf', 'date_str': '2026-05-18'}]


def test_one_list_source_failure_does_not_hide_other_notices(monkeypatch):
    bank = scraper.BankConfig(name='示例银行', notice_list_urls=['https://example.org/notices/'])
    monkeypatch.setattr(scraper, '_fetch_notice_lists', lambda *a: [{'url': 'notice', 'title': 'test', 'date_str': ''}])
    def fail(*a):
        raise ValueError('upstream failed')
    monkeypatch.setattr(scraper, '_fetch_primary_list_page', fail)
    assert scraper.fetch_list_page(bank)[0]['url'] == 'notice'


def test_configured_fallback_order_wins_over_dom_order():
    from bs4 import BeautifulSoup
    soup = BeautifulSoup('<title>网站首页</title><body><article><h1>真实公告标题</h1></article></body>', 'html.parser')
    assert scraper._select_detail_node(soup, 'h1, title').get_text() == '真实公告标题'
    assert scraper._select_detail_node(soup, 'article, body').name == 'article'


def test_embedded_pdf_is_discovered_as_reference_with_date_provenance(monkeypatch):
    bank = scraper.BankConfig(name='示例银行', list_url='https://example.org/',
                              notice_list_urls=['https://example.org/fees/'])
    html = '<iframe src="202605/P0202605181234.pdf#toolbar=0"></iframe>'
    monkeypatch.setattr(scraper, '_fetch_primary_list_page', lambda *a: [])
    entries = scraper.fetch_list_page(bank, SimpleNamespace(get=lambda *a, **k: response(html)))
    assert entries[0]['url'] == 'https://example.org/fees/202605/P0202605181234.pdf'
    assert entries[0]['reference_document']
    assert entries[0]['date_source'] == 'url_path'
    assert entries[0]['date_str'] == '2026-05-18'


@pytest.mark.parametrize('html', ['<title>Error</title>访问异常，请检查您的网络。',
                                 '<html><script>document.cookie="a=b";location.reload()</script></html>'])
def test_http_200_challenge_is_not_article(html):
    assert blocked_html(html)
    with pytest.raises(ValueError):
        extract_html(html, 'https://example.org/article')


def test_table_spans_and_late_effective_clause_survive_mode_c(tmp_path, monkeypatch):
    bank = scraper.BankConfig(name='示例银行', detail_content_selector='article')
    html = '<h1>联名信用卡里程兑换标准调整公告</h1><article><p>' + '背景说明。' * 150 + '</p>' + '''
    <table><tr><th>卡级</th><th>调整前</th><th>调整后</th></tr>
    <tr><td rowspan="2">尊享卡</td><td>12:1</td><td>20:1</td></tr>
    <tr><td>24:1</td><td>24:1</td></tr></table>
    <p>2027年4月1日起生效。此前累计积分仍按旧标准执行。</p></article>'''
    detail = scraper.fetch_detail_page('https://example.org/notice', bank,
                                        SimpleNamespace(get=lambda *a, **k: response(html)))
    assert '尊享卡 | 24:1 | 24:1' in detail['content']
    monkeypatch.setattr(scraper, 'fetch_list_page', lambda *a: [
        {'title': '联名信用卡里程兑换标准调整公告', 'date_str': '2026-12-30', 'url': 'https://example.org/notice'}])
    monkeypatch.setattr(scraper, 'fetch_detail_page', lambda *a: detail)
    items = scraper.scrape_bank(bank, since=datetime(2026, 12, 28))
    assert items[0].category == '权益变更'
    batch = step3_merge([], items, batch_label='test')
    item = batch.items[0]
    assert '此前累计积分仍按旧标准执行' in item.structured['变更内容']
    report = Path(step4_generate_md_report(batch, output_dir=str(tmp_path))).read_text(encoding='utf-8')
    assert '2027年4月1日' in report


def test_single_mixed_body_image_is_processed_in_order():
    calls = []
    def ocr(source, url, index):
        calls.append(source)
        return dict(type='ocr_fact', text='满700元返30元', status='done', confidence=.98,
                    image_id='img1', source_url=source)
    result = extract_html('<article><p>活动说明</p><img src="./facts.png"><p>每月一次。</p></article>',
                          'https://example.org/news/notice.html', ocr_image=ocr)
    assert calls == ['https://example.org/news/facts.png']
    assert result['content'].index('活动说明') < result['content'].index('满700元') < result['content'].index('每月一次')
    assert any(e['source_type'] == 'ocr' for e in result['field_evidence'])


def test_image_fee_table_requires_layout_review_even_with_confident_ocr():
    result = extract_html('<article><p>收费说明</p><img src="fees.jpg"></article>',
        'https://example.org/news.html', ocr_image=lambda *a: dict(
            type='ocr_fact', text='收费项目 年费 调整前 80元 调整后 50元',
            confidence=.99, status='done', image_id='table'))
    assert result['extraction_status'] == 'NEEDS_REVIEW'
    assert 'image_table_layout_requires_review' in result['review_reasons']


def test_failed_image_stays_reviewable_and_cannot_publish(tmp_path):
    result = extract_html('<article><p>拟调整收费项目，具体如下。</p><img src="fees.jpg"></article>',
        'https://example.org/news.html', ocr_image=lambda *a: dict(text='', status='failed'))
    item = normalize_item({**result, 'content_text': result['content']}, source='website', bank='示例银行')
    from common.schema import CreditCardBatch
    batch = CreditCardBatch(batch_label='test')
    batch.add(item)
    report = Path(step4_generate_md_report(batch, output_dir=str(tmp_path))).read_text(encoding='utf-8')
    assert '拟调整收费项目' not in report
    assert item.extraction_status == 'NEEDS_REVIEW'


def test_pdf_pages_keep_source_and_missing_page_is_not_success():
    fitz = pytest.importorskip('fitz')
    with fitz.open() as doc:
        doc.new_page().insert_text((72, 72), 'Card terms: effective 2027-04-01.')
        doc.new_page()
        data = doc.tobytes()
    result = extract_pdf(data, 'https://example.org/download?id=17')
    assert result['content_blocks'][0]['page_number'] == 1
    assert result['source_url'] == 'https://example.org/download?id=17'
    assert result['extraction_status'] == 'NEEDS_REVIEW'
    assert 'pdf_page_2_requires_ocr' in result['review_reasons']


def test_attachment_links_are_not_silently_treated_as_full_content():
    result = extract_html('<article><p>标准见附件：</p><a href="fees.pdf">服务价目表</a></article>',
                          'https://example.org/news.html')
    assert result['attachments'][0]['url'] == 'https://example.org/fees.pdf'
    assert result['extraction_status'] == 'NEEDS_REVIEW'


def test_may_pdf_is_not_a_new_december_announcement(monkeypatch):
    bank = scraper.BankConfig(name='示例银行')
    monkeypatch.setattr(scraper, 'fetch_list_page', lambda *a: [
        {'title': '信用卡服务价目表', 'url': 'https://example.org/fees.pdf', 'date_str': '2026-05-18'}])
    def unexpected(*a):
        pytest.fail('old documents must be filtered before fetching')
    monkeypatch.setattr(scraper, 'fetch_detail_page', unexpected)
    assert scraper.scrape_bank(bank, since=datetime(2026, 12, 28)) == []


def test_reference_filename_date_is_not_news_publication_date(monkeypatch):
    bank = scraper.BankConfig(name='示例银行')
    monkeypatch.setattr(scraper, 'fetch_list_page', lambda *a: [
        {'title': '信用卡服务价目表', 'url': 'https://example.org/fees.pdf',
         'date_str': '2026-12-29', 'reference_document': True}])
    monkeypatch.setattr(scraper, 'fetch_detail_page', lambda *a: pytest.fail('reference must not become news'))
    assert scraper.scrape_bank(bank, since=datetime(2026, 12, 28)) == []


def test_nested_table_cannot_silently_claim_verified_relations():
    result = extract_html('<article><table><tr><td>收费说明<table><tr><td>80元</td></tr></table></td></tr></table></article>',
                          'https://example.org/notice')
    assert result['extraction_status'] == 'NEEDS_REVIEW'
    assert 'html_table_structure_requires_review' in result['review_reasons']
