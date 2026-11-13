from common.review import build_review_queue, generate_review_flags
from common.schema import CreditCardBatch, CreditCardItem
from src.agent import _mode_c_enrich_wechat, step4_generate_md_report


def test_review_item_stays_in_queue_but_not_report(tmp_path):
    blocked = CreditCardItem(
        source="website", category="公告", bank="农业银行",
        title="待复核导航页", url="https://example.com/bad",
        raw_text="个人服务\n投资理财\n银行理财",
        extraction_status="NEEDS_REVIEW",
        review_reasons=["detail_content_quality"],
    )
    blocked.review_flags = generate_review_flags(blocked)
    assert "needs_content_review" in blocked.review_flags
    queue = build_review_queue([blocked])
    assert queue["meta"]["flagged_count"] == 1
    assert queue["flagged_items"][0]["source_excerpt"] == blocked.raw_text
    batch = CreditCardBatch(batch_label="测试周")
    batch.add(blocked)
    report_path = step4_generate_md_report(batch, output_dir=str(tmp_path))
    assert "待复核导航页" not in open(report_path, encoding="utf-8").read()


def test_existing_wechat_text_has_fact_evidence():
    article = {
        "url": "https://mp.weixin.qq.com/s/test",
        "title": "测试返现活动",
        "account_name": "测试银行",
        "content_text": "活动时间：2026年11月1日至2026年11月30日。消费满500元返20元。",
    }
    enriched = _mode_c_enrich_wechat(article)
    assert enriched["extraction_status"] == "SUCCESS"
    assert enriched["evidence_coverage"] == 1.0
    assert enriched["field_evidence"]


def test_partial_item_is_queued_and_not_published(tmp_path):
    partial = CreditCardItem(
        source="wechat", category="活动", bank="农业银行",
        title="待核实返现", url="https://example.com/partial",
        raw_text="活动金额尚未核实。", extraction_status="PARTIAL",
    )
    partial.review_flags = generate_review_flags(partial)
    assert "needs_extraction_review" in partial.review_flags
    assert build_review_queue([partial])["meta"]["flagged_count"] == 1
    batch = CreditCardBatch(batch_label="测试周")
    batch.add(partial)
    report_path = step4_generate_md_report(batch, output_dir=str(tmp_path))
    assert "待核实返现" not in open(report_path, encoding="utf-8").read()
