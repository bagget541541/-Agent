import importlib.util
from pathlib import Path


_MODULE_PATH = Path(__file__).resolve().parents[2] / "news-analyzer" / "scripts" / "website_scraper.py"
_SPEC = importlib.util.spec_from_file_location("website_scraper", _MODULE_PATH)
website_scraper = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(website_scraper)


def test_clean_title_removes_cib_template_prefix():
    title = "兴业银行信用卡欢迎您 关于兴业银行信用卡积分规则调整的公告"
    assert website_scraper._clean_title(title) == "关于兴业银行信用卡积分规则调整的公告"


def test_navigation_noise_is_detected():
    text = "\n".join([
        "银行卡",
        "贵宾",
        "加入收藏",
        "兴业银行信用卡",
        "在线申请信用卡",
        "产品介绍",
        "白金卡系列",
        "标准卡系列",
        "主题卡系列",
        "全面客户服务",
    ])
    assert website_scraper._looks_like_navigation_noise(text) is True


def test_detail_quality_rejects_abc_navigation_and_citic_footer():
    abc = "个人服务\n投资理财\n银行理财\n基金\n贵金属\n保险\n外汇\n服务与功能\n您现在看到的是农行网站手机版"
    citic = "特此公告。\n中信银行信用卡中心\n上一篇\n下一篇\n免费申请\n关于我们\n人才招聘"
    real = "一、活动时间\n2026年10月20日至2027年8月31日。\n活动期间，报名持卡人使用指定信用卡可享返现。"
    assert not website_scraper._usable_detail_content(abc)
    assert not website_scraper._usable_detail_content(citic)
    assert website_scraper._usable_detail_content(real)


def test_activity_period_comes_from_body_not_publication_date():
    body = "一、活动时间：2026年10月20日-2027年8月31日。"
    assert website_scraper._extract_activity_period(body) == "2026.10.20—2027.08.31"
    assert website_scraper._extract_activity_period("公告发布于2026年11月4日") == ""


def test_cleanup_detail_content_keeps_real_cib_announcement_body():
    bank = website_scraper.BANK_CONFIGS["兴业银行"]
    raw = "\n".join([
        "银行卡",
        "贵宾",
        "加入收藏",
        "兴业银行信用卡",
        "在线申请信用卡",
        "产品介绍",
        "关于兴业银行信用卡积分规则调整的公告",
        "尊敬的客户：",
        "我行将于北京时间2026年8月24日起调整《兴业银行信用卡积分活动细则》中积分兑换部分内容。",
        "具体兑换规则以活动页面展示为准。",
        "全面客户服务",
    ])
    cleaned = website_scraper._cleanup_detail_content(
        raw,
        bank,
        "关于兴业银行信用卡积分规则调整的公告",
    )
    assert cleaned.startswith("尊敬的客户：")
    assert "调整《兴业银行信用卡积分活动细则》中积分兑换部分内容" in cleaned
    assert "在线申请信用卡" not in cleaned


def test_extract_date_supports_citic_compact_url_date():
    assert website_scraper._extract_date("https://creditcard.citicbank.cn/gonggao/news_260709.shtml") == "2026-07-09"


def test_cgb_api_paginates_and_preserves_article_check_factor():
    from types import SimpleNamespace

    offsets = []
    def post(url, json, timeout):
        offsets.append(json["beginNum"])
        index = json["beginNum"]
        payload = {"header": {"errorCode": "000000"}, "body": {
            "totalNum": "2", "articleOuterCovers": [{
                "articleCode": f"ARTICLE{index}", "checkFactor": f"factor{index}",
                "title": "关于新增发行广发菁选白金信用卡的公告",
                "publishTime": "2026-12-10 11:26:08",
            }],
        }}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)

    bank = website_scraper.BANK_CONFIGS["广发银行"]
    entries = website_scraper.fetch_list_page(bank, SimpleNamespace(post=post))
    assert offsets == [0, 1]
    assert len(entries) == 2
    assert entries[0]["date_str"] == "2026-12-10"
    assert "articleCode=ARTICLE0&checkFactor=factor0" in entries[0]["url"]


def test_cgb_detail_decodes_html_and_uses_publication_date():
    from types import SimpleNamespace

    body = "我行将于2027年3月18日起新增广发菁选白金信用卡，现将该产品收费标准公告如下，具体服务内容及收费标准以本公告为准。"
    article = {"title": "关于新增发行广发菁选白金信用卡的公告",
               "publishTime": "2026-12-10 11:26:08",
               "content": f"&lt;p&gt;{body}&lt;/p&gt;&lt;p&gt;&lt;span&gt;202&lt;/span&gt;&lt;span&gt;6&lt;/span&gt;年&lt;span&gt;12&lt;/span&gt;月23日&lt;/p&gt;&lt;script&gt;noise()&lt;/script&gt;"}
    payload = {"header": {"errorCode": "000000"}, "body": {"article": article}}
    session = SimpleNamespace(post=lambda *a, **kw: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: payload))
    detail = website_scraper.fetch_detail_page(
        "https://card.cgbchina.com.cn/gws-web/main/extends/detail.html?articleCode=A&checkFactor=B",
        website_scraper.BANK_CONFIGS["广发银行"], session)
    assert detail["content"] == body + "\n2026年12月23日"
    assert detail["date_str"] == "2026-12-10"
    assert website_scraper._usable_detail_content(detail["content"])


def test_cgb_api_error_is_not_an_empty_list():
    from types import SimpleNamespace
    import pytest

    payload = {"header": {"errorCode": "INVALID", "errorMsg": "查询失败"}}
    session = SimpleNamespace(post=lambda *a, **kw: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: payload))
    with pytest.raises(ValueError, match="INVALID"):
        website_scraper.fetch_list_page(website_scraper.BANK_CONFIGS["广发银行"], session)


def test_citic_detail_keeps_short_notice_and_excludes_footer(monkeypatch):
    from types import SimpleNamespace

    title = "关于停止发行中信银行奥卡联名信用卡的公告"
    body = "自2027年1月28日0时起，我行将停止办理奥卡联名信用卡的申请、补卡、换卡及到期续卡业务。"
    html = f'''<html><head><title>{title}</title></head><body>
      <div id="list-detail" class="gonggao_con_left">
        <p>尊敬的客户：</p><p>{body}</p><p>特此公告。</p>
        <p>中信银行股份有限公司信用卡中心</p>
        <div class="gg_page_btn">上一篇 下一篇</div>
      </div><aside>免费申请 关于我们 人才招聘</aside></body></html>'''
    session = SimpleNamespace(get=lambda *a, **kw: SimpleNamespace(
        text=html, content=html.encode("utf-8"), encoding="utf-8", apparent_encoding="utf-8", headers={}))
    monkeypatch.setattr(website_scraper, "HAS_SELENIUM", False)
    detail = website_scraper.fetch_detail_page(
        "https://creditcard.citicbank.cn/gonggao/news_261209.shtml",
        website_scraper.BANK_CONFIGS["中信银行"], session)
    assert body in detail["content"]
    assert detail["content"].startswith("尊敬的客户：")
    assert website_scraper._usable_detail_content(detail["content"])
    assert not any(x in detail["content"] for x in ("上一篇", "下一篇", "免费申请", "人才招聘"))


def test_fallback_links_finds_hxb_detail_when_list_item_selector_changes():
    soup = website_scraper.BeautifulSoup(
        '<div class="new-row"><a href="/card/cn/khfw/zygg/2026/07/138840.shtml">关于信用卡服务调整的公告</a></div>',
        "html.parser",
    )
    bank = website_scraper.BANK_CONFIGS["华夏银行"]
    items = website_scraper._fallback_detail_links(
        soup, bank, "https://creditcard.hxb.com.cn/card/cn/khfw/zygg/index.shtml"
    )
    assert any(item["url"].endswith("/138840.shtml") for item in items)


def test_hxb_uses_real_list_and_detail_containers():
    bank = website_scraper.BANK_CONFIGS["华夏银行"]
    assert bank.list_item_selector == ".news_list > li"
    assert bank.detail_content_selector == ".Details_main_main"
    assert bank.is_low_value("华夏银行股份有限公司信用卡中心2026年第8期信用卡债权转让公告")
    assert not bank.is_low_value("关于延续华夏银行美国运通Safari信用卡费用优惠的公告")


def test_hkbea_ignores_navigation_and_filters_maintenance():
    bank = website_scraper.BANK_CONFIGS["东亚银行"]
    soup = website_scraper.BeautifulSoup(
        """
        <div class="mainRightInner announcement">
          <ul>
            <li><a href="/PersonalBusiness/CreditCards/Announcements/202607/t20260729_24601.shtml" title="关于东亚中国因系统维护暂停部分银行服务的公告">公告</a></li>
            <li><a href="https://www.hkbea.com.cn/PersonalBusiness/CreditCards/SCC/" title="信用卡产品">信用卡产品</a></li>
          </ul>
        </div>
        """,
        "html.parser",
    )
    items = website_scraper._fallback_detail_links(
        soup,
        bank,
        bank.list_url,
    )
    assert items == []
    assert bank.is_low_value("关于东亚中国因系统维护暂停部分银行服务的公告")
