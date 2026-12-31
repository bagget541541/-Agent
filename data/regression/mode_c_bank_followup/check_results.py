"""Assert facts and publication gates against the live production artifacts."""
import json
from pathlib import Path

FOLDER = Path(__file__).parent
batch = json.loads((FOLDER / 'batch.json').read_text(encoding='utf-8'))
report = (FOLDER / 'Weekly_Report_银行公告补充回归.md').read_text(encoding='utf-8')
targets = {'交通银行': 'noticeId=1255', '顺德农商银行': '2026122917341196526', '浦发银行': '18944082'}
summary = []
for name, marker in targets.items():
    entries = json.loads((FOLDER / f'{name}.discovered.json').read_text(encoding='utf-8'))
    discovered = next(e for e in entries if marker in e['url'])
    item = next(i for i in batch['items'] if marker in i['url'])
    assert item['extraction_status'] == 'SUCCESS', (name, item.get('review_reasons'))
    assert 'needs_title_review' not in item['review_flags'], name
    assert item['url'] in report, name
    summary.append({k: item[k] for k in ['bank', 'title', 'category', 'publish_time', 'extraction_status', 'url']})
    assert discovered['url'] == item['url']

shunde = next(i for i in batch['items'] if '2026122917341196526' in i['url'])
for text in ['2027年3月1日', '未在我行开通信用卡短信服务的客户', '300元（含）', '不足300元', '免费微信实时提醒']:
    assert text in shunde['structured']['变更内容'], text
spdb = next(i for i in batch['items'] if '18944082' in i['url'])
for text in ['外汇兑换手续费', '信用卡免收费', '2027年1月1日', '2027年3月31日']:
    assert text in spdb['structured']['变更内容'], text
assert spdb['publish_time'] == '2026.12.30'
contact = next(i for i in batch['items'] if 'noticeId=1255' in i['url'])
assert contact['category'] == '公告'
assert contact['publish_time'] == '2026.12.29'
assert len(contact['raw_text']) > 100000
assert len(contact['structured']['消息内容']) < 2000
assert '生效时间以公告发布时间为准' in contact['structured']['消息内容'].replace(' ', '')
(FOLDER / 'verified_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
print('PASS: three samples discovered by bank lists, facts preserved, report gates passed.')
