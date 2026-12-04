from pathlib import Path

from md_to_wechat import build_publish_markdown, render_markdown, _mode_e_activity_periods, _grounded_summary


ROOT = Path(__file__).resolve().parents[1]


def test_weekly_activity_is_compact_and_actionable():
    md = """# 周报\n\n## 🏷️ 活动\n\n### 农行活动：满200元随机减99元\n\n**亮点：** 农行信用卡持卡人；2026.10.10；满200元随机减1~99元优惠\n\n**结构化信息：**\n\n- **活动内容**：2026年10月10日至2026年10月31日，在去哪儿旅行APP收银台支付。\n\n[原文链接](https://example.com/a)\n"""
    publish_md, _ = build_publish_markdown(md)
    assert "活动要点" not in publish_md
    assert "亮点：" not in publish_md
    assert "结构化信息" not in publish_md
    assert "去哪儿APP" in publish_md
    assert "农行信用卡" in publish_md
    assert "满200元随机减99元" in publish_md


def test_mode_e_uses_review_queue_and_separates_activity_periods():
    md = """# 周报 - 2026年11月第3周

## 活动

### （邀约）支付宝消费达标返刷卡金活动

**亮点：** 农行信用卡；2026年11月6日

银行：农业银行 | 来源：website

[原文链接](https://example.com/invited)

**结构化信息：**

- **活动内容**：一、活动时间：领券时间：2026年11月6日-11月30日。用券时间：自领取成功当日起3日内（含领取当日）。二、活动对象：受邀的农行信用卡主卡持卡人。
"""
    queue = {"flagged_items": [{"url": "https://example.com/invited"}]}
    blocked, _ = build_publish_markdown(md, mode="e", review_queue=queue, use_llm=False)
    assert "invited" not in blocked
    assert "本期共 **0 条**" in blocked

    periods = _mode_e_activity_periods(
        "**亮点：** 2026年11月6日\n- **活动内容**：领券时间：2026年11月6日-11月30日。"
        "用券时间：自领取成功当日起3日内（含领取当日）。"
    )
    assert periods == [
        "领券时间：2026年11月6日至11月30日",
        "用券时间：自领取成功当日起3日内（含领取当日）",
    ]


def test_mode_e_llm_summary_requires_source_quote():
    source = "原文：单笔满666元减30元，活动至2026年12月31日。"
    summary = {"summary": "满666元减30元", "action": "核对活动期限"}
    assert not _grounded_summary(summary, source)
    summary["evidence_quote"] = "单笔满666元减30元"
    assert _grounded_summary(summary, source)
    summary["evidence_quote"] = "原文并无此句"
    assert not _grounded_summary(summary, source)


def test_mode_e_ranks_reader_value_and_keeps_links_in_article_order():
    def entry(title, bank, detail, category="活动"):
        return (f"## {category}\n\n### {title}\n\n银行：{bank} | 来源：website\n\n"
                f"[原文链接](https://example.com/{bank})\n\n"
                f"- **活动内容**：{detail}\n\n")

    md = entry("系统升级暂停服务公告", "中国银行", "12月6日系统维护", "权益变更")
    md += entry("抽奖返100元", "工商银行", "参与抽奖，有机会返100元")
    md += entry("消费满20元减5元", "农业银行", "信用卡客户每周领取，消费满20元减5元")
    md += entry("申请条件调整公告", "汇丰银行", "12月10日起仅对指定客户开放申请", "公告")
    publish, _ = build_publish_markdown(md, mode="e", use_llm=False)
    headings = [line for line in publish.splitlines() if line.startswith("### ")]
    assert "汇丰银行｜申请条件调整公告" in headings[0]
    assert "农业银行｜消费满20元减5元" in headings[1]
    assert "工商银行｜抽奖返100元" in headings[2]
    assert "中国银行｜系统升级暂停服务公告" in headings[3]
    links = publish.split("## 原文链接", 1)[1]
    assert links.index("/汇丰银行") < links.index("/农业银行") < links.index("/工商银行") < links.index("/中国银行")


def test_mode_e_ranking_is_stable_and_does_not_invent_bank():
    md = "## 活动\n\n"
    for name in ("甲", "乙"):
        md += (f"### {name}平台满20元减5元\n\n"
               f"[原文链接](https://example.com/{name})\n\n"
               "- **活动内容**：每周领取，消费满20元减5元。\n\n")
    publish, _ = build_publish_markdown(md, mode="e", use_llm=False)
    assert "### 1. 甲平台满20元减5元" in publish
    assert "### 2. 乙平台满20元减5元" in publish
    assert "银行｜" not in publish


def test_december_weekly_maintenance_is_last_without_losing_articles():
    md = (ROOT / "data" / "Weekly_Report_2026年12月第1周.md").read_text(encoding="utf-8")
    import json
    queue = json.loads((ROOT / "data" / "review" / "review_queue_2026年12月第1周.json").read_text(encoding="utf-8"))
    publish, _ = build_publish_markdown(md, mode="e", review_queue=queue, use_llm=False)
    headings = [line for line in publish.splitlines() if line.startswith("### ")]
    assert len(headings) == 20
    assert "汇丰" in headings[0]
    assert "中国银行｜关于12月6日系统升级" in headings[-1]
    assert all("银行" in heading or "农行" in heading for heading in headings)


def test_render_mode_d_sample():
    md = (ROOT / "data" / "mode_d_merged.md").read_text(encoding="utf-8")
    publish_md, title = build_publish_markdown(md)
    html = render_markdown(publish_md)
    assert "<h1" in html
    assert "中国银行福气值上线" in html
    assert "<table" in html
    assert "公众号编辑器上传原图" in html
    assert "来源清单" not in publish_md
    assert "行动建议" not in publish_md
    assert "## 原文链接" in publish_md
    assert publish_md.count("https://mp.weixin.qq.com") == 4
    assert title.startswith("信用卡资讯精选｜")
    assert len([line for line in publish_md.splitlines() if line.startswith("### ") and line[4:5].isdigit()]) == 6


def test_render_escapes_raw_html():
    html = render_markdown("# 标题\n\n<script>alert(1)</script>")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_render_markdown_link_keeps_raw_url_for_wechat():
    html = render_markdown("[活动规则](https://example.com/rules)")
    assert "https://example.com/rules" in html
    assert "<a " not in html


def test_render_weekly_report_markdown_without_numbered_items():
    md = (ROOT / "data" / "Weekly_Report_2026年7月第4周.md").read_text(encoding="utf-8")
    publish_md, title = build_publish_markdown(md)
    html = render_markdown(publish_md)
    assert "本期共 **9 条**资讯" in publish_md
    assert "超然商务卡消费达标抢" in html
    assert "华夏银行信用卡" in html
    assert "本期共 <strong>0 条</strong>" not in html
    assert "原文摘要" not in publish_md
    assert "原文摘要" not in html
    assert "**活动内容**" not in publish_md
    assert "**消息内容**" not in publish_md
    assert "**点评**：" not in publish_md
    assert "**活动时间**" in publish_md
    assert publish_md.count("https://") == 9
    assert "https://www.abchina.com" in html
    assert "href=\"https://www.abchina.com" not in html
    assert "text-align:left;word-break:break-all" in html
    assert "超然商务卡消费达标抢“两票”（7-9月）<br>https://www.abchina.com" in html
    assert title.startswith("信用卡资讯精选｜")
