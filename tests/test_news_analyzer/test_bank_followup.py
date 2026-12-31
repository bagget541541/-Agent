"""Production bank-source regressions, with IDs and dates unlike live samples."""
import importlib.util
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

PATH = Path(__file__).resolve().parents[2] / 'news-analyzer/scripts/website_scraper.py'
SPEC = importlib.util.spec_from_file_location('followup_scraper', PATH)
scraper = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scraper)


def response(payload=None, html=''):
    return SimpleNamespace(json=lambda: payload, raise_for_status=lambda: None,
                           text=html, content=html.encode(), encoding='utf-8', apparent_encoding='utf-8')


def test_api_list_uses_notice_identity_and_paginates_past_pinned_entry():
    pages = []
    def post(url, json, **kwargs):
        pages.append(json['pageNo'])
        index = json['pageNo']
        return response({'returnCode': '000000', 'data': {'total': 2, 'list': [{
            'id': f'800{index}', 'noticeId': f'41{index}',
            'title': '信用卡收费规则调整公告',
            'publishTime': '2025-01-01' if index == 1 else '2026-12-30',
            'details': '0',
        }]}})
    entries = scraper.fetch_list_page(scraper.BANK_CONFIGS['交通银行'], SimpleNamespace(post=post))
    assert pages == [1, 2]
    assert entries[1]['url'].endswith('/noticeDetail?noticeId=412')
    assert entries[1]['record_id'] == '8002'
    assert entries[1]['date_str'] == '2026-12-30'


def test_api_repeated_page_stops_without_duplicate_news():
    pages = []
    def post(url, json, **kwargs):
        pages.append(json['pageNo'])
        return response({'data': {'total': 99, 'list': [{
            'id': '88', 'noticeId': '42', 'title': '信用卡业务规则调整公告', 'time': '2026-12-30'}]}})
    entries = scraper.fetch_list_page(scraper.BANK_CONFIGS['交通银行'], SimpleNamespace(post=post))
    assert pages == [1, 2]
    assert len(entries) == 1


@pytest.mark.parametrize('link', ['https://creditcard.bankcomm.com/content/api/noticeDetail?noticeId=412',
                                  'https://creditcard.bankcomm.com/content/contentDetail?id=8002'])
def test_api_detail_calls_real_endpoint_and_never_parses_list_placeholder(link):
    calls = []
    def post(url, **kwargs):
        return response({'data': {'total': 1, 'list': [{
            'id': '8002', 'noticeId': '412', 'title': '信用卡业务规则调整公告',
            'time': '2026-12-30', 'details': '0'}]}})
    def get(url, params, timeout):
        calls.append((url, params))
        return response({'returnCode': '000000', 'data': {
            'title': '信用卡业务规则调整公告', 'time': '2026-12-30',
            'details': '<p>仅对未订阅服务的客户，自2027年6月1日起执行。</p>'
                       '<table><tr><td>满500元</td><td>短信提醒</td></tr></table>'}})
    detail = scraper.fetch_detail_page(link, scraper.BANK_CONFIGS['交通银行'], SimpleNamespace(post=post, get=get))
    assert calls == [('https://creditcard.bankcomm.com/content/api/noticeDetail', {'noticeId': '412'})]
    assert detail['title'] == '信用卡业务规则调整公告'
    assert '满500元 | 短信提醒' in detail['content']
    assert '未订阅服务' in detail['content']
    assert detail['extraction_status'] == 'SUCCESS'


def test_api_business_error_stays_reviewable_not_json_body_text():
    session = SimpleNamespace(get=lambda *a, **k: response({'returnCode': 'E_MISSING', 'data': {}}))
    detail = scraper.fetch_detail_page('https://creditcard.bankcomm.com/content/api/noticeDetail?noticeId=412',
                                        scraper.BANK_CONFIGS['交通银行'], session)
    assert detail['extraction_status'] == 'NEEDS_REVIEW'
    assert detail['content'] == ''
    assert 'E_MISSING' in detail['review_reasons'][0]


def test_spdb_static_discovery_needs_neither_title_attribute_nor_selenium(monkeypatch):
    html = '''<div class="newsright_news"><div class="newsright_newsb">
    <a href="./202611/t20261120_99.shtml">部分收费优惠措施公示</a></div>
    <div class="newsright_newsc">2026-11-20</div></div>'''
    monkeypatch.setattr(scraper, '_fetch_with_selenium', lambda *a: pytest.fail('static list needs no browser'))
    entries = scraper.fetch_list_page(scraper.BANK_CONFIGS['浦发银行'],
                                      SimpleNamespace(get=lambda *a, **k: response(html=html)))
    assert entries[0]['title'] == '部分收费优惠措施公示'
    assert entries[0]['url'] == 'https://www.spdbccc.com.cn/news/zxgg/202611/t20261120_99.shtml'


def test_shunde_notification_scope_and_threshold_survive_bank_merge():
    from src.agent import step3_merge
    bank = scraper.BANK_CONFIGS['顺德农商银行']
    html = '''<div id="detail"><div class="detail"><div class="title">信用卡动账短信通知规则调整</div>
    <div class="head_time">2026-12-30 17:10:00</div><div class="detail_content">
    <p>自2027年6月1日起，仅针对未开通短信服务的客户。</p>
    <p>单笔满500元（含）发送短信，不足500元不发送；微信全量提醒免费。</p>
    </div></div></div><footer>借记卡业务导航</footer>'''
    detail = scraper.fetch_detail_page('https://www.sdebank.com/mainsite/index/ggyw/202612309999/index.html',
                                        bank, SimpleNamespace(get=lambda *a, **k: response(html=html)))
    assert '借记卡业务导航' not in detail['content']
    assert detail['date_str'] == '2026-12-30 17:10:00'
    batch = step3_merge([], [{**detail, 'category': '权益变更', 'bank': bank.name,
                              'raw_text': detail['content'],
                              'structured': {'变更内容': detail['content']}}], batch_label='test')
    text = batch.items[0].structured['变更内容']
    assert '仅针对未开通短信服务的客户' in text
    assert '满500元（含）' in text
    assert '微信全量提醒免费' in text


def test_legacy_tls_is_configured_for_shunde_without_new_transport():
    bank = scraper.BANK_CONFIGS['顺德农商银行']
    session = scraper.create_session(bank)
    assert isinstance(session.adapters['https://'], scraper._LegacySSLAdapter)


def test_generic_list_honors_title_selector_and_excludes_navigation():
    bank = scraper.BankConfig(name='示例银行', list_url='https://example.org/notices/',
        list_item_selector='li', title_selector=('.txt', 'text'), date_selector=('.time', 'text'),
        detail_url_pattern=r'/notices/\d+/index\.html$')
    html = '''<ul><li><a href="/home/">首页导航</a></li>
    <li><a href="/notices/12345/index.html"><span class="txt">短信通知规则调整</span>
    <span class="time">2026-12-30</span></a></li></ul>'''
    entries = scraper.fetch_list_page(bank, SimpleNamespace(get=lambda *a, **k: response(html=html)))
    assert len(entries) == 1
    assert entries[0]['title'] == '短信通知规则调整'


@pytest.mark.parametrize('html', ['0', '', 'null', 0])
def test_detail_placeholder_is_not_success(html):
    session = SimpleNamespace(get=lambda *a, **k: response({'data': {'details': html}}))
    detail = scraper.fetch_detail_page('https://creditcard.bankcomm.com/content/api/noticeDetail?noticeId=412',
                                        scraper.BANK_CONFIGS['交通银行'], session)
    assert detail['extraction_status'] == 'NEEDS_REVIEW'


@pytest.mark.parametrize('title,category', [
    ('关于取消部分外呼电话号码的公示', '公告'),
    ('关于外显号码调整的公告', '公告'),
    ('关于执行手续费优惠措施的公示', '权益变更'),
    ('关于信用卡年费豁免的公告', '权益变更'),
])
def test_contact_notices_and_fee_rules_have_distinct_categories(title, category):
    assert scraper.classify_item(title, '')['category'] == category


def test_contact_table_is_complete_in_source_but_report_uses_narrative(monkeypatch):
    bank = scraper.BankConfig(name='示例银行')
    blocks = [{'type': 'article_text', 'text': '新增与取消名单即日起生效。'},
              {'type': 'article_text', 'format': 'table', 'text': '02188880001 | 02188880002'}]
    monkeypatch.setattr(scraper, 'fetch_list_page', lambda *a: [{
        'url': 'https://example.org/n', 'title': '新增取消外呼电话号码公示', 'date_str': '2026-12-30'}])
    monkeypatch.setattr(scraper, 'fetch_detail_page', lambda *a: {
        'title': '新增取消外呼电话号码公示', 'date_str': '2026-12-30',
        'content': '新增与取消名单即日起生效。\n02188880001 | 02188880002。完整号码以公告为准。',
        'content_blocks': blocks})
    items = scraper.scrape_bank(bank, since=datetime(2026, 12, 28))
    assert items[0].category == '公告'
    assert '02188880001' in items[0].raw_text
    assert '02188880001' not in items[0].structured['消息内容']
    assert '名单即日起生效' in items[0].structured['消息内容']


def test_fee_concession_original_title_passes_report_gate(tmp_path):
    from src.agent import step3_merge, step4_generate_md_report
    title = '关于执行部分服务收费项目优惠措施的公示'
    text = ('服务项目 | 优惠措施 | 生效日期 | 终止日期\n'
            '外汇兑换手续费 | 信用卡免收费 | 2027年2月1日 | 2027年4月30日')
    batch = step3_merge([], [{'title': title, 'bank': '示例银行', 'category': '权益变更',
                             'url': 'https://example.org/fee', 'raw_text': text,
                             'structured': {'变更内容': text}, 'extraction_status': 'SUCCESS'}], batch_label='test')
    item = batch.items[0]
    assert item.raw_title == title
    assert item.title_source == 'raw'
    assert 'needs_title_review' not in item.review_flags
    report = Path(step4_generate_md_report(batch, output_dir=str(tmp_path))).read_text(encoding='utf-8')
    assert '2027年2月1日' in report and '2027年4月30日' in report
