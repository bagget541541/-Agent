#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Markdown 编辑稿 → 公众号编辑器可粘贴 HTML 片段。"""
from __future__ import annotations

import argparse
import base64
import html
import json
import mimetypes
import re
from pathlib import Path

from common.llm_client import LlmClient, _load_apikey_txt_configs

COLORS = {"权益": "#2563eb", "积分": "#7c3aed", "AI": "#0891b2", "活动": "#d97706", "年轻": "#db2777", "行动": "#0f766e"}
DROP_HEADINGS = {"行动建议", "来源清单", "编辑声明", "本稿声明"}


def esc(value: str) -> str:
    return html.escape(value, quote=True)


def color_for(text: str) -> str:
    for key, color in COLORS.items():
        if key in text:
            return color
    return "#475569"


def image_html(alt: str, src: str, image_root: Path | None, embed: bool) -> str:
    path = Path(src)
    if not path.is_absolute() and image_root:
        path = image_root / path
    if embed and path.is_file():
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        src = f"data:{mime};base64,{data}"
        return f'<p style="margin:16px 0;text-align:center"><img src="{esc(src)}" alt="{esc(alt)}" style="max-width:100%;height:auto;border-radius:6px"></p>'
    return f'<div style="margin:12px 0;padding:10px 12px;background:#fff7ed;border:1px solid #fed7aa;border-radius:6px;color:#9a3412;font-size:12px;line-height:1.6">图片：{esc(alt)}<br><span style="color:#c2410c">发布前请在公众号编辑器上传原图</span></div>'


def inline(text: str, image_root: Path | None, embed: bool) -> str:
    tokens: list[str] = []

    def hold(value: str) -> str:
        tokens.append(value)
        return f"\x00{len(tokens) - 1}\x00"

    text = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", lambda m: hold(image_html(m.group(1), m.group(2), image_root, embed)), text)
    text = esc(text)
    # 公众号编辑器在粘贴 HTML 时可能丢弃外链 <a> 的 href。保留原始 URL
    # 明文，编辑器才能自行识别为可访问链接。
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\2", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"\x60([^\x60]+)\x60", r'<span style="font-family:monospace;background:#f1f5f9;padding:1px 4px;border-radius:3px">\1</span>', text)
    text = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", text)
    for i, value in enumerate(tokens):
        text = text.replace(f"\x00{i}\x00", value)
    return text


def _is_table(lines: list[str], i: int) -> bool:
    return i + 1 < len(lines) and "|" in lines[i] and bool(re.match(r"^\s*\|?\s*:?-{3,}", lines[i + 1]))


def _cells(line: str) -> list[str]:
    return [x.strip() for x in line.strip().strip("|").split("|")]


def _strip_heading_prefix(title: str) -> str:
    return re.sub(r"^[一二三四五六七八九十0-9]+[、.．]\s*", "", title).strip()

def _truncate_text(text: str, limit: int = 120, sentences: int = 0) -> str:
    """截断文本。

    Args:
        text: 输入文本
        limit: 字符限制（默认 120）
        sentences: 按句子数截断（0 表示按字符限制）
    """
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return text

    # 按句子数截断
    if sentences > 0:
        sentence_split = re.split(r'([。！？…，、\n])', text)
        if len(sentence_split) > 0:
            count = 0
            result = []
            for i, part in enumerate(sentence_split):
                result.append(part)
                if part.strip() and re.search(r'[。！？…]', part):
                    count += 1
                    if count >= sentences:
                        return "".join(result)

    # 按字符限制截断
    return text if len(text) <= limit else text[:limit].rstrip() + "..."

def _similarity_score(s1: str, s2: str) -> float:
    """计算两个字符串的相似度（0-1，1为完全相同）。"""
    if s1 == s2:
        return 1.0
    s1_clean = re.sub(r"[\d年月日天~-]", "", s1.lower())
    s2_clean = re.sub(r"[\d年月日天~-]", "", s2.lower())
    if s1_clean == s2_clean:
        return 0.95
    # 基于共同字符的简单相似度
    common = len(set(s1_clean) & set(s2_clean))
    total = len(set(s1_clean) | set(s2_clean))
    return common / total if total > 0 else 0.0


def _should_deduplicate(title1: str, title2: str, category1: str, category2: str) -> bool:
    """判断是否应该去重：仅对类别相同的条目去重，并考虑分类阈值。"""
    # 类别不同（如新卡 vs 活动）不互相去重，避免跨类别误删相似标题
    if category1 != category2:
        return False
    score = _similarity_score(title1, title2)
    # 活动/优惠类标题相似度高（如多个"农业银行 xxx 活动"），采用更激进的阈值
    if "活动" in category1 or "优惠" in category1:
        # 不以银行/平台不同的标题字符重合误删独立优惠；同源 URL 由调用方单独处理。
        return score > 0.9
    # 其他类保持原阈值
    return score > 0.8


def _extract_activity_essence(title: str, body: str) -> str:
    """从活动内容中提取核心要素（时间、门槛、奖励）。"""
    essence = []

    # 提取时间（只取日期区间短语本身，不跨行吞后续内容）
    date_full = r"\d{4}[年.\-/]\d{1,2}[月.\-/]\d{1,2}日?"
    date_short = r"\d{1,2}[月.\-/]\d{1,2}日?"
    time_phrase = rf"(?:{date_full}|{date_short})(?:\s*[至~-]\s*(?:{date_full}|{date_short}))?"
    time_match = re.search(time_phrase, body)
    if time_match:
        essence.append(f"期间：{time_match.group(0).strip()}")

    # 提取门槛（满XX元）
    threshold_matches = re.findall(r"满(\d+)元", body)
    if threshold_matches:
        thresholds = sorted(set(threshold_matches), key=lambda x: int(x))
        essence.append(f"门槛：满{thresholds[0]}元起")

    # 提取奖励（返XX元/积分）
    reward_matches = re.findall(r"(?:返|优惠|满.*?(?:返|减))(\d+)(?:元|积分)", body)
    if reward_matches:
        rewards = sorted(set(reward_matches), key=lambda x: int(x), reverse=True)
        essence.append(f"奖励：返{rewards[0]}元")
    else:
        # 尝试提取其他形式的奖励（限制单行内，避免跨行吞整段正文）
        reward_match = re.search(r"((?:满\d+)?(?:返|减|优惠|免费|赠送|券)[^。\n]{0,15})", body)
        if reward_match:
            reward_text = reward_match.group(1)[:20].rstrip("：:")
            essence.append(f"奖励：{reward_text}")

    if essence:
        return " | ".join(essence)
    return ""


def _compact_activity_body(title: str, body: str, activity_time: str) -> str:
    """生成活动条目的一句式摘要，避免“要点+亮点+结构化信息”重复堆叠。

    摘要只使用标题、已提取的活动时间和正文中可定位的入口/卡种信息；
    不跨段拼接原文，避免把半句、脚注或下一字段误合并进来。
    """
    clean_title = re.sub(r"\s+", " ", title).strip()
    clean_title = re.sub(r"(活动){2,}", "活动", clean_title)
    clean_body = re.sub(r"\*\*结构化信息[：:]\*\*|\*\*活动内容[：:]\*\*|\*\*亮点[：:]\*\*", " ", body)
    clean_body = re.sub(r"\s+", " ", clean_body).strip()
    # 优先保留正文明确写出的入口；没有时用标题关键词作稳定兜底。
    entry = ""
    entry_patterns = [
        r"【([^】]*(?:APP|掌银|支付|优惠)[^】]*)】",
        r"“([^”]{1,30}(?:APP|支付)[^”]{0,20})”",
    ]
    for pattern in entry_patterns:
        m = re.search(pattern, clean_body, re.I)
        if m:
            entry = m.group(1).strip()
            break
    if not entry:
        keyword_entries = [
            ("去哪儿", "去哪儿APP"), ("携程", "携程旅行APP"),
            ("美团", "美团APP"), ("淘宝", "淘宝/天猫APP"),
            ("天猫", "淘宝/天猫APP"), ("微信", "微信支付"),
            ("支付宝", "支付宝"), ("掌银", "农行掌银APP"),
        ]
        for keyword, value in keyword_entries:
            if keyword in clean_title or keyword in clean_body:
                entry = value
                break
    bank = ""
    for name in ("农业银行", "农行", "兴业银行", "交通银行", "交行", "广发银行", "汇丰银行", "汇丰", "招商银行", "中信银行"):
        if name in clean_title or name in clean_body:
            bank = {"交行": "交通银行", "汇丰": "汇丰银行"}.get(name, name)
            break
    card = f"{bank}信用卡" if bank else "信用卡"
    if re.search(r"62开头|银联标识", clean_body):
        card += "（银联标识）"
    # 保留原文中可执行的条件/奖励句，避免只剩标题导致事实丢失。
    evidence = []
    for sentence in re.split(r"(?<=[。！？；])", clean_body):
        sentence = sentence.strip(" ，")
        if sentence and (re.search(r"\d", sentence) or re.search(r"满|返|减|赠|每次|每月|一次|名额|限量|不可叠加", sentence)):
            if sentence not in evidence:
                evidence.append(sentence)
        if len("；".join(evidence)) >= 180:
            break
    benefit = clean_title.split("：", 1)[1].strip() if "：" in clean_title else clean_title
    benefit = re.sub(r"（[^）]{0,80}）", "", benefit).strip("。 ")
    parts = []
    if activity_time:
        parts.append(f"活动时间：{activity_time}")
    parts.append(f"{('在' + entry + '使用') if entry and entry not in clean_title else '使用'}{card}")
    parts.append(benefit)
    if evidence:
        parts.append("；".join(evidence))
    return "，".join(parts).rstrip("，") + "。"


def _parse_llm_json(text: str) -> dict | None:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.S).strip()
    try:
        value = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        match = re.search(r"\{.*\}", text, flags=re.S)
        if not match:
            return None
        try:
            value = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return value if isinstance(value, dict) else None


def _grounded_summary(value: dict, source: str) -> bool:
    quote = str(value.get("evidence_quote", "")).strip()
    if not quote or quote not in source:
        return False
    source_digits = set(re.findall(r"\d+(?:\.\d+)?", source))
    output = " ".join(str(value.get(k, "")) for k in ("summary", "action"))
    return all(token in source_digits for token in re.findall(r"\d+(?:\.\d+)?", output))


def _mode_e_enrich_items(items: list[dict]) -> None:
    """Use LLM only for reader-facing copy; retain source facts and URLs."""
    configs = _load_apikey_txt_configs()
    clients = [LlmClient(api_key=c["api_key"], api_base=c["api_base"], model=c.get("model") or None) for c in configs]
    if not clients:
        clients = [LlmClient(config_source="file")]
    active_index = 0
    system = (
        "你是信用卡周报编辑，只能依据原文。禁止补充原文没有的日期、金额、门槛、名额、银行或链接。"
        "严格输出 JSON：{\"summary\":\"核心变化\",\"action\":\"持卡人下一步\",\"importance\":\"high|medium|low\",\"evidence_quote\":\"原文中连续出现的短句\"}。"
        "信息缺失写‘原文未明确’，不要猜测；每个字段不超过80字。"
    )
    enriched = 0
    for item in items:
        if not item.get("needs_llm"):
            continue
        source = f"分类：{item.get('category','')}\n标题：{item.get('title','')}\n原文：{item.get('raw_body') or item.get('body','')}"
        response = None
        for offset in range(len(clients)):
            index = (active_index + offset) % len(clients)
            candidate = clients[index].call(system, source[:5000], temperature=0.1, max_tokens=220, timeout=30)
            if candidate:
                response = candidate
                active_index = index
                break
        value = _parse_llm_json(response.content) if response else None
        if not value or not value.get("summary") or not value.get("action") or not _grounded_summary(value, source):
            continue
        importance = str(value.get("importance", "medium")).lower()
        if importance not in {"high", "medium", "low"}:
            importance = "medium"
        item["body"] = (
            f"**🧭 读者要点：** {str(value['summary']).strip()[:160]}\n\n"
            f"**✅ {'优先关注' if importance == 'high' else '值得留意' if importance == 'medium' else '常规信息'}：** "
            f"{str(value['action']).strip()[:160]}\n\n{item['body']}"
        )
        enriched += 1
    print(f"  [Mode E] LLM 摘要写入 {enriched}/{len(items)} 条", flush=True)


def _mode_e_activity_periods(body: str) -> list[str]:
    """Extract labeled periods without treating a publication date as an activity date."""
    text = body.split("**原文摘要：**", 1)[0]
    text = re.sub(r"^\*\*亮点[：:].*$", "", text, flags=re.M)
    date = r"20\d{2}年\d{1,2}月\d{1,2}日(?:\s*\d{1,2}:\d{2}(?::\d{2})?)?"
    short = r"(?:20\d{2}年)?\d{1,2}月\d{1,2}日(?:\s*\d{1,2}:\d{2}(?::\d{2})?)?"
    results = []
    for label in ("活动时间", "领券时间", "用券时间"):
        match = re.search(rf"{label}[：:]?\s*({date})\s*(?:至|到|~|～|—|–|-)\s*({short})", text)
        if match:
            results.append(f"{label}：{match.group(1)}至{match.group(2)}")
        elif label == "用券时间":
            relative = re.search(r"用券时间[：:]?\s*(自领取成功当日起[^。\n]{0,70})", text)
            if relative:
                results.append(f"用券时间：{relative.group(1).strip()}")
    return results


def _mode_e_relevant(item: dict) -> bool:
    text = item.get("title", "") + "\n" + item.get("raw_body", "")[:700]
    if "消费者接待日" in item.get("title", ""):
        return False
    return not ("单位结算卡" in text and ("企业客户" in text or "单位结算卡" in item.get("title", "")))


def _mode_e_title(title: str) -> str:
    title = re.sub(r"^信用卡[_-]", "", title)
    title = re.sub(r"[_-]中国农业银行$", "", title)
    return title.replace("_", " " ).strip()


def _publish_bank(item: dict) -> str:
    """Use the explicit source field; never infer an issuer from a payment platform."""
    match = re.search(r"^银行[：:]\s*([^|｜\n]+)", item.get("raw_body", ""), re.M)
    bank = match.group(1).strip() if match else ""
    return "" if bank in {"未知", "未知银行", "其他", "无", "-"} else bank


def _publish_rank(item: dict) -> tuple[int, int]:
    """Editorial order: material changes, actionable benefits, notices, maintenance.

    Score source facts once, before optional LLM enrichment. Amounts, dates and
    repeated legal boilerplate cannot inflate an item's importance.
    """
    title = item["title"]
    raw = item.get("raw_body", "").split("**原文摘要", 1)[0]
    core = re.split(r"(?:四[、.]\s*)?活动细则|活动规则", raw, maxsplit=1)[0]
    text = title + "\n" + core
    activity = any(word in item["category"] for word in ("活动", "优惠"))
    maintenance = bool(re.search(r"系统(?:升级|维护)|暂停.*服务|服务.*暂停", title))
    material = bool(re.search(r"停发|停办|停止发行|年费.*调整|积分.*(?:失效|清零)|申请条件.*调整", title))
    # Some list-page titles are generic; the body must describe the actual change.
    material = material or bool(re.search(r"仅对[^。\n]{0,60}开放申请|停止[^。\n]{0,20}(?:申请|发行)", core))
    tier = 0 if maintenance else 3 if material else 2 if activity else 1
    score = 0
    if _publish_bank(item):
        score += 15
    else:
        score -= 40
    if item.get("activity_time"):
        score += 10
    if item.get("source_url"):
        score += 5
    benefit = bool(re.search(r"返现|满减|立减|抵现|刷卡金|赠|减\d|返\d|折", text))
    score += 20 if benefit else 0
    if re.search(r"\d+(?:\.\d+)?\s*(?:元|%|折|倍)", text):
        score += 15
    if re.search(r"满\d+元|单笔|每[日周月]|领取|报名|登录", text):
        score += 10
    for pattern, penalty in ((r"邀约|受邀|特邀", 25), (r"抽奖|刮刮乐|非百分之百|有机会", 25),
                             (r"分期|透支转账|推荐办卡|代发工资|境外", 15)):
        if re.search(pattern, text):
            score -= penalty
    # A date-only / quota-only / truncated title offers little guidance up front.
    if re.search(r"活动[：:]\s*(?:20\d{2}年|限\d)|[…]|\.\.\.", title):
        score -= 35
    if activity and (not benefit or not _publish_bank(item)):
        tier = 1
    return tier, score


def _mode_e_rule_body(item: dict) -> str:
    """Build a short, source-bound fallback when no LLM summary is accepted."""
    raw = item.get("raw_body", "")
    if "活动" in item["category"] or "优惠" in item["category"]:
        parts = [f"**{period}**" for period in _mode_e_activity_periods(raw)]
        detail = raw.split("- **活动内容**：", 1)[-1].split("**原文摘要：**", 1)[0]
        match = re.search(r"(?:二[、.]\s*)?活动对象[：:]?\s*([^\n]{8,160})", detail)
        if match:
            audience = match.group(1).strip()
            if len(audience) > 70:
                audience = audience.split("（", 1)[0].strip()
                if "不参与" in match.group(1):
                    audience += "（部分卡种不参与，详见原文）"
            parts.append(f"**对象：** {audience}")
        parts.append(f"**优惠：** {item['title']}")
        return "\n\n".join(parts)
    detail = raw.split("- **变更内容**：", 1)[-1].split("**原文摘要：**", 1)[0]
    dated = re.search(r"(20\d{2}年\d{1,2}月\d{1,2}日[^。；\n]{0,150})", detail)
    if dated:
        sentence = dated.group(1).strip().rstrip("。；，：: " )
        if "如下" in sentence:
            sentence = sentence.replace("如下", "").rstrip("， " ) + "，具体对应关系见原文"
        return sentence + "。"
    lines = [line.strip() for line in detail.splitlines() if line.strip()]
    candidates = [line for line in lines if len(line) >= 25 and
                  any(token in line for token in ("起", "调整", "更换", "换发", "生效")) and
                  not line.startswith(("**亮点", "- **", "感谢", "希望"))]
    if not candidates:
        candidates = [line for line in lines if len(line) >= 25 and not line.startswith(("**亮点", "- **", "感谢"))]
    if not candidates:
        return item["title"]
    sentence = candidates[0].strip().rstrip("。；， ")
    if len(sentence) > 180:
        sentence = sentence[:180].rsplit("，", 1)[0].rstrip("。；， ")
    return sentence + "。"


def _extract_activity_time(body: str) -> str:
    """从活动内容中提取实际活动时间（而非发布时间）。"""
    date = r"\d{4}[年.\-/]\d{1,2}[月.\-/]\d{1,2}日?"
    date_short = r"(?:\d{4}[年.\-/])?\d{1,2}[月.\-/]\d{1,2}日?"
    # 时间短语：起始日期允许省略年份（如 6月1日），后接可选"至/~/~"区间（区间日期同样允许省略年份）
    time_phrase = r"(?:" + date_short + r")(?:\s*[至~-]\s*(?:" + date_short + r"))?"

    def _match_time(value: str) -> str:
        """从字段值中提取日期区间/时间短语，丢弃附加文本。"""
        m = re.search(time_phrase, value)
        if m:
            return m.group(0).strip()
        return ""

    # 先去掉编辑稿中的亮点/发布时间，避免把抓取日期误当成活动开始日。
    body_for_time = re.sub(r"^\*\*亮点[：:].*$", "", body, flags=re.M)
    body_for_time = re.sub(r"^生成时间[：:].*$", "", body_for_time, flags=re.M)

    # 优先从“活动内容”后的正文寻找真实活动区间，避免把抓取日期当成开始日。
    scoped = body_for_time.split("活动内容", 1)[-1]
    m = re.search(r"(?:自)?(" + date + r")[^。；;\n]*?至(" + date + r")", scoped)
    if m:
        return f"{m.group(1)}至{m.group(2)}"
    # 其次读取显式活动时间字段。
    m = re.search(r"\*\*活动时间\*\*\s*[：:]\s*([^\n]+)", body_for_time)
    if m:
        r = _match_time(m.group(1))
        if r:
            return r
    m = re.search(r"活动(?:时间|期间)[：:]\s*([^\n。；;]+)", body_for_time)
    if m:
        r = _match_time(m.group(1))
        if r:
            return r
    # 兜底：正文首次出现的完整日期
    m = re.search(date, scoped)
    if m:
        return m.group(0)
    return ""


def _is_garbage_line(line: str) -> bool:
    """检测垃圾行（导航菜单、附件列表等）。"""
    stripped = line.strip()
    garbage_patterns = [
        r"^附件[：:]",
        r"^网上银行",
        r"^登录网上银行",
        r"^卡片激活",
        r"^卡片挂失",
        r"^活动查询",
        r"^申请信用卡",
        r"^在线申请",
        r"^进度查询",
        r"^推卡活动",
        r"^安全说明",
        r"^站点导航",
        r"^友情链接",
        r"^营业网点",
        r"^加入收藏",
        r"^关于我们",
        r"^人才招聘",
        r"^地址[：:]",
        r"^免费申请\s*$",
        r"^下一篇",
        r"^原文链接",
        r"^在线客服",
        r"^联系我们",
        r"^法律声明",
        r"^隐私政策",
        r"^服务条款",
        r"^中[信农]银行[·•]",
        r"^农业银行[·•]",
        r"^建设银行[·•]",
        # 推卡菜单：银行名+主题信用卡（排除含动词的正文标题，如"中国银行发布新款主题信用卡"）
        r"^(中信银行|农业银行|建设银行|工商银行|中国银行|招商银行|兴业银行|民生银行|浦发银行|光大银行|华夏银行|交通银行|邮储银行|平安银行|广发银行|汇丰银行|花旗银行|北京银行|上海银行|宁波银行|江苏银行|浙商银行|渤海银行|恒丰银行|微众银行|网商银行)(?![^，。；：:！？\n]*?(?:发布|推出|新增|发行|上线|上架|公告|调整|宣传|活动)).*?主题.*?信用卡\s*$",
        # 菜单项：银行名+卡名（短行、无动词/句子标点），如"中信银行银联标准IC信用卡"
        # 负向前瞻排除正文标题（含 发布/推出/新增/发行/公告 等动词的行）
        r"^[^：:]{0,12}银行(?![^，。；：:！？\n]*?(?:发布|推出|新增|发行|上线|上架|公告|调整|宣传|活动))[^，。；：:！？\n]{0,15}信用卡\s*$",
        r"^[^：:]*[·•].*?信用卡\s*(申请|激活|详情)",
        r"^(北京|上海|浙江|江苏|广东|福建)市\s*$",
        r"^(天津|重庆|西安|成都|杭州|南京)\s*$",
        r"^上海市",
        r"^浙江省",
        r"^江苏省",
        r"^北京市",
        r"^（回复.{1,10}可查看详情）$",
        r"^点击阅读原文",
        r"^更多内容敬请关注",
        r"^编辑[：:]",
        r"^来源[：:]",
    ]
    for pattern in garbage_patterns:
        if re.match(pattern, stripped, re.I):
            return True
    return False


def _clean_highlight(text: str) -> str:
    """清理和优化亮点字段（去除垃圾、补全句子、限制长度）。"""
    # 1. 移除附件和门户网址引用
    text = re.sub(r"附件[\s：:]*", "", text)
    text = re.sub(r"查看附近适用门店.*?[)）]", "", text)
    text = re.sub(r"点击.*?APP.*?[)）]", "", text)

    # 2. 规范化空格
    text = re.sub(r"\s+", " ", text).strip()

    # 3. 移除末尾未闭合的引号，并补全不完整的句子
    text = re.sub(r"['\"”’]\s*$", "", text)
    if not text.endswith(("。", "？", "！", ".", ")")):
        sentences = re.split(r"[。？！]", text)
        if len(sentences) > 1:
            text = "。".join(sentences[:-1]) + "。" if sentences[:-1] else text

    # 4. 限制长度到 100 字（99 字 + 省略号 = 100）
    if len(text) > 100:
        text = text[:99].rstrip() + "…"

    return text


def _clean_publish_body(body: str) -> str:
    lines = body.splitlines()
    kept = []
    dropping = False
    drop_structured_fields = {"活动内容", "消息内容", "原文摘要"}
    skip_block = False

    for i, line in enumerate(lines):
        stripped = line.strip()

        # 检测附件块开始：删除附件行及其后续缩进行
        if _is_garbage_line(line):
            if re.match(r"^附件[：:]", stripped):
                skip_block = True
            continue

        # 附件块内的行（缩进或列表项）也要跳过
        if skip_block:
            if stripped and not re.match(r"^[\s\-\*]", line):
                # 非缩进、非列表的行则结束附件块
                skip_block = False
            else:
                continue

        if re.match(r"^\*\*原文摘要[：:]\*\*\s*$", stripped) and "结构化信息" in body:
            dropping = True
            continue

        highlight_match = re.match(r"^\*\*亮点[：:]\*\*\s*(.*)$", stripped)
        if highlight_match:
            highlight_text = _clean_highlight(highlight_match.group(1))
            if highlight_text:
                # 活动条目由 build_publish_markdown 统一生成一句式摘要，
                # 这里不再保留原始亮点，避免与活动内容重复。
                kept.append(f"**亮点：** {highlight_text}")
            continue

        bullet_match = re.match(r"^-\s+\*\*([^*]+)\*\*\s*[：:]\s*(.*)$", stripped)
        if dropping:
            if not bullet_match:
                continue
            dropping = False
        if bullet_match:
            field = bullet_match.group(1).strip()
            value = bullet_match.group(2).strip()
            # 隐藏内部标记字段（以 _ 开头，如 _low_value）
            if field.startswith("_"):
                continue
            if field in drop_structured_fields:
                dropping = True
                continue
            # 删除空标题内容
            if not value:
                continue

        kept.append(line)

    cleaned = []
    i = 0
    while i < len(kept):
        stripped = kept[i].strip()
        if re.match(r"^\*\*结构化信息[：:]\*\*\s*$", stripped):
            j = i + 1
            while j < len(kept) and not kept[j].strip():
                j += 1
            if j >= len(kept) or not re.match(r"^-\s+\*\*", kept[j].strip()):
                i = j
                continue
        cleaned.append(kept[i])
        i += 1

    return "\n".join(cleaned).rstrip()


def _extract_publish_items(md: str) -> list[dict]:
    lines = md.replace("\r\n", "\n").splitlines()
    item_section = next(
        (i for i, line in enumerate(lines)
         if line.strip().startswith("## ") and "逐条" in line),
        -1,
    )
    search_lines = lines[item_section + 1:] if item_section >= 0 else lines
    starts = [item_section + 1 + i for i, line in enumerate(search_lines) if re.match(r"^###\s+\d+[.、]\s+", line.strip())]
    if not starts:
        starts = [i for i, line in enumerate(lines) if re.match(r"^###\s+\S", line.strip())]
    h2_categories = [
        (i, _strip_heading_prefix(re.sub(r"^##\s+", "", line.strip())))
        for i, line in enumerate(lines)
        if re.match(r"^##\s+", line.strip())
    ]
    items = []
    for pos, start in enumerate(starts):
        end = starts[pos + 1] if pos + 1 < len(starts) else len(lines)
        next_h2 = next(
            (i for i in range(start + 1, end)
             if re.match(r"^##\s+", lines[i].strip())),
            end,
        )
        end = min(end, next_h2)
        title = _strip_heading_prefix(re.sub(r"^###\s+", "", lines[start].strip()))
        source_url = ""
        body_lines = []
        for line in lines[start + 1:end]:
            stripped = line.strip()
            link_match = re.match(r"^\[原文链接\]\((https?://[^)\s]+)\)", stripped)
            if link_match:
                source_url = link_match.group(1)
                continue
            source_match = re.match(r"^\*{0,2}来源\*{0,2}\s*[：:]\s*(https?://\S+)", stripped)
            if source_match:
                source_url = source_match.group(1).rstrip(")")
                continue
            if re.match(r"^\*{0,2}来源\*{0,2}\s*[：:]", stripped):
                continue
            if stripped.startswith("**来源") or stripped.startswith("来源："):
                continue
            body_lines.append(line)
        raw_body = "\n".join(body_lines).strip()
        # 汇丰详情页可能把多个 expander 拼进正文；优先使用正文中的正式公告标题，
        # 避免“尊敬的客户”或获奖名单成为周报标题。
        if "汇丰" in title and ("尊敬的客户" in title or len(title) < 12):
            formal = re.search(r"关于汇丰中国信用卡申请条件调整公告", raw_body)
            if formal:
                title = formal.group(0)
        body = _clean_publish_body(raw_body)
        category = ""
        m = re.search(r"\*\*属性\*\*\s*[：:]\s*([^｜|\n]+)", body)
        if m:
            category = m.group(1).strip()
        else:
            m = re.search(r"\*\*类别\*\*\s*[：:]\s*([^\n]+)", body)
            category = m.group(1).strip() if m else ""
        if not category:
            previous_h2 = [name for line_no, name in h2_categories if line_no < start]
            category = previous_h2[-1] if previous_h2 else "其他"
        activity_time = _extract_activity_time(raw_body) if ("活动" in category or "优惠" in category) else ""
        if activity_time:
            # 移除正文中已有的活动时间字段行，由 build_publish_markdown 统一输出
            body = re.sub(r"^-?\s*\*\*活动时间\*\*\s*[：:]\s*[^\n]*", "", body, flags=re.M).strip()
        items.append({
            "title": title,
            "category": category,
            "body": body,
            "raw_body": raw_body,
            "source_url": source_url,
            "activity_time": activity_time,
        })
    return items


def build_publish_markdown(md: str, title: str = "", mode: str = "rule",
                           review_queue: dict | None = None, use_llm: bool = True) -> tuple[str, str]:
    items = _extract_publish_items(md)
    if mode == "e":
        blocked_urls = {entry.get("url") for entry in (review_queue or {}).get("flagged_items", [])}
        items = [item for item in items if item.get("source_url") and item.get("source_url") not in blocked_urls and _mode_e_relevant(item)]
        for item in items:
            item["title"] = _mode_e_title(item["title"])
            if "活动" in item["category"] or "优惠" in item["category"]:
                periods = _mode_e_activity_periods(item["raw_body"])
                item["activity_time"] = "；".join(periods)

    # 去重处理：识别并合并相同类型的重复活动
    deduplicated = []
    seen_titles: dict[str, int] = {}
    for i, item in enumerate(items):
        is_duplicate = False
        for j in range(i):
            same_url = item.get("source_url") and item.get("source_url") == items[j].get("source_url")
            if same_url or _should_deduplicate(item["title"], items[j]["title"], item["category"], items[j]["category"]):
                # 标记为重复但不跳过，而是添加重复标记
                is_duplicate = True
                break
        if not is_duplicate:
            deduplicated.append(item)
        seen_titles[item["title"]] = seen_titles.get(item["title"], 0) + 1

    # 内容提炼：对活动类条目提取核心要素
    for item in deduplicated:
        if "活动" in item["category"] or "优惠" in item["category"]:
            # 插入实际活动时间（若有）
            activity_time = item.get("activity_time", "")
            if activity_time and "**活动时间**：" not in item["body"]:
                item["body"] = f"**活动时间**： {activity_time}\n\n{item['body']}"
            # 活动条目只输出一条读者可直接执行的核心句。
            # 原文链接仍在文末保留，完整细则不再复制到公众号正文。
            item["body"] = _compact_activity_body(
                item["title"], item.get("raw_body", item["body"]), activity_time
            )
        if mode == "e":
            item["body"] = _mode_e_rule_body(item)
            item["needs_llm"] = len(item["body"]) > 180

    items = deduplicated
    if mode == "e":
        for item in items:
            bank = _publish_bank(item)
            if (re.search(r"重要通知与公告|系统通知与公告", item["title"])
                    and re.search(r"仅对[^。\n]{0,60}开放申请", item.get("raw_body", ""))):
                item["title"] = "信用卡申请范围调整"
            if bank and bank not in item["title"]:
                item["title"] = f"{bank}｜{item['title']}"
        # Python's stable sort preserves source order when editorial scores tie.
        items.sort(key=_publish_rank, reverse=True)
    if mode == "e" and use_llm:
        _mode_e_enrich_items(items)
    counts: dict[str, int] = {}
    for item in items:
        category = item["category"]
        counts[category] = counts.get(category, 0) + 1
    has_ai = any(re.search(r"AI|Kimi|Qoder|算力|智能体", i["title"] + i["body"], re.I) for i in items)
    has_points = any(re.search(r"积分|福气值|年费|权益", i["title"] + i["body"]) for i in items)
    has_young = any(re.search(r"MBTI|DIY|贴纸|茶咖", i["title"] + i["body"], re.I) for i in items)
    if mode == "e" and not title:
        week_match = re.search(r"(\d{4}年\d{1,2}月第\d+周)", md[:300])
        title = f"信用卡周报｜{week_match.group(1) if week_match else '本周'}"
    elif not title:
        # 从实际条目中提取标题：新卡 + 权益变更各取第一条，用-连接
        new_card_title = None
        change_title = None
        for item in items:
            category = item.get("category", "").strip()
            if "新卡" in category and not new_card_title:
                new_card_title = item["title"]
            elif ("权益" in category or "变更" in category) and not change_title:
                change_title = item["title"]

        if new_card_title and change_title:
            title = f"{new_card_title} - {change_title}"
        else:
            # fallback: 根据主题生成
            themes = []
            if has_points:
                themes.append("积分权益调整")
            if has_ai:
                themes.append("AI联名观察")
            if has_young:
                themes.append("年轻化产品")
            title = "信用卡资讯精选｜" + "与".join(themes[:2] or ["本期重点"])
    summary = "本期共 **{} 条**资讯，涵盖：{}。".format(
        len(items), "、".join(f"{k}{v}条" for k, v in counts.items())
    )
    lines = [f"# {title}", "", "## 本期速览", "", summary, ""]
    if has_points and mode != "e":
        lines.append("- **积分与权益**：重点关注积分口径、年费减免条件、适用卡种与规则生效时间。")
    if has_ai and mode != "e":
        lines.append("- **AI权益**：银行正在把会员、算力或智能体嵌入信用卡，价值取决于真实使用频率和达标成本。")
    if has_young and mode != "e":
        lines.append("- **年轻化产品**：主题卡和 DIY 卡面强化社交传播，但长期价值仍要回到核心权益。")
    if mode != "e" and not lines[-1].startswith("-"):
        lines.append("- **总体判断**：优先核对门槛、期限和兑现路径，再决定是否申请或参与。")
    lines += ["", "## 逐条资讯", ""]
    for index, item in enumerate(items, 1):
        lines += [f"### {index}. {item['title']}", "", item["body"], ""]
    links = [item for item in items if item.get("source_url")]
    if links:
        lines += ["## 原文链接", ""]
        for index, item in enumerate(links, 1):
            lines.append(f"{index}、{item['title']}")
            lines.append(item["source_url"])
            lines.append("")
        lines.append("")
    return "\n".join(lines), title


def render_markdown(md: str, image_root: Path | None = None, embed: bool = False) -> str:
    lines = md.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    paragraph: list[str] = []
    i = 0

    def flush() -> None:
        if paragraph:
            raw_lines = [x.strip() for x in paragraph if x.strip()]
            has_url = any(re.search(r"https?://", x) for x in raw_lines)
            text = " ".join(raw_lines).strip()
            if text:
                if has_url:
                    rendered = "<br>".join(inline(x, image_root, embed) for x in raw_lines)
                    out.append(f'<p style="margin:8px 0;color:#334155;font-size:14px;line-height:1.9;text-align:left;word-break:break-all">{rendered}</p>')
                else:
                    out.append(f'<p style="margin:8px 0;color:#334155;font-size:14px;line-height:1.9;text-align:justify">{inline(text, image_root, embed)}</p>')
            paragraph.clear()

    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped:
            flush(); i += 1; continue
        if stripped == "---":
            flush(); out.append('<div style="height:1px;background:#e5e7eb;margin:24px 0"></div>'); i += 1; continue
        heading = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if heading:
            flush()
            level, title = len(heading.group(1)), heading.group(2).strip()
            if _strip_heading_prefix(title) in DROP_HEADINGS:
                i += 1
                while i < len(lines) and not re.match(r"^#{1,4}\s+", lines[i].strip()):
                    i += 1
                continue
            if level == 1:
                out.append(f'<h1 style="font-size:24px;line-height:1.4;color:#0f172a;margin:4px 0 10px;font-weight:700">{inline(title, image_root, embed)}</h1>')
            elif level == 2:
                color = color_for(title)
                out.append(f'<div style="margin:22px 0 10px;padding:9px 12px;border-left:4px solid {color};background:#f8fafc"><h2 style="font-size:18px;line-height:1.5;color:#0f172a;margin:0;font-weight:700">{inline(title, image_root, embed)}</h2></div>')
            else:
                color = color_for(title)
                out.append(f'<h3 style="font-size:16px;line-height:1.5;color:{color};margin:16px 0 6px;font-weight:700">{inline(title, image_root, embed)}</h3>')
            i += 1; continue
        if _is_table(lines, i):
            flush(); headers = _cells(lines[i]); i += 2; rows = []
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_cells(lines[i])); i += 1
            head = "".join(f'<th style="padding:8px;text-align:left;background:#f1f5f9;border-bottom:1px solid #cbd5e1;font-size:12px">{inline(x, image_root, embed)}</th>' for x in headers)
            body = "".join('<tr>' + "".join(f'<td style="padding:8px;border-bottom:1px solid #e5e7eb;font-size:12px;line-height:1.6;vertical-align:top">{inline(x, image_root, embed)}</td>' for x in row) + '</tr>' for row in rows)
            out.append(f'<div style="overflow-x:auto;margin:14px 0"><table style="width:100%;border-collapse:collapse;border:1px solid #e5e7eb"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'); continue
        if stripped.startswith(">"):
            flush(); quote = re.sub(r"^>\s?", "", stripped)
            out.append(f'<blockquote style="margin:14px 0;padding:10px 14px;border-left:4px solid #f59e0b;background:#fffbeb;color:#92400e;font-size:13px;line-height:1.8">{inline(quote, image_root, embed)}</blockquote>'); i += 1; continue
        if re.match(r"^[-*+]\s+", stripped) or re.match(r"^\d+[.)]\s+", stripped):
            flush(); ordered = bool(re.match(r"^\d+[.)]\s+", stripped)); tag = "ol" if ordered else "ul"; items = []
            while i < len(lines):
                current = lines[i].strip(); m = re.match(r"^(?:[-*+]\s+|\d+[.)]\s+)(.+)$", current)
                if not m: break
                items.append(f'<li style="margin:4px 0;line-height:1.8">{inline(m.group(1), image_root, embed)}</li>'); i += 1
            out.append(f'<{tag} style="margin:10px 0;padding-left:24px;color:#334155;font-size:14px">{"".join(items)}</{tag}>'); continue
        if re.match(r"^!\[[^\]]*\]\([^)]+\)$", stripped):
            flush(); m = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", stripped)
            out.append(image_html(m.group(1), m.group(2), image_root, embed)); i += 1; continue
        paragraph.append(stripped); i += 1
    flush()
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="Markdown → 公众号可粘贴 HTML")
    ap.add_argument("md", help="输入 Markdown 文件")
    ap.add_argument("--output", default="", help="输出 HTML 路径")
    ap.add_argument("--meta", default="", help="输出元数据 JSON 路径")
    ap.add_argument("--image-root", default="", help="图片相对路径根目录")
    ap.add_argument("--embed-images", action="store_true", help="将找到的本地图片转为 data URI")
    ap.add_argument("--title", default="", help="发布标题；不填则根据内容自动生成")
    ap.add_argument("--mode", choices=("rule", "e"), default="rule", help="rule=规则提炼；e=规则提炼，长摘要按需调用 LLM")
    ap.add_argument("--no-llm", action="store_true", help="Mode E 只运行规则与发布门禁，供本地预览")
    args = ap.parse_args()
    source = Path(args.md)
    if not source.is_file():
        ap.error(f"文件不存在：{source}")
    raw = source.read_text(encoding="utf-8-sig")
    out = Path(args.output) if args.output else source.with_name(source.stem + "_公众号粘贴版.html")
    image_root = Path(args.image_root).resolve() if args.image_root else None
    review_queue = None
    if args.mode == "e":
        week = re.search(r"(\d{4}年\d{1,2}月第\d+周)", source.name)
        if week:
            review_path = source.parent / "review" / f"review_queue_{week.group(1)}.json"
            if review_path.is_file():
                review_queue = json.loads(review_path.read_text(encoding="utf-8"))
                print(f"  [Mode E] 已加载复核队列：{review_path.name}", flush=True)
            else:
                ap.error(f"Mode E 缺少复核队列：{review_path}")
    publish_md, title = build_publish_markdown(raw, args.title, mode=args.mode,
                                                 review_queue=review_queue, use_llm=not args.no_llm)
    body = render_markdown(publish_md, image_root, args.embed_images)
    fragment = f'<div style="max-width:680px;margin:0 auto;padding:18px 16px 30px;background:#fff;font-family:PingFang SC,Microsoft YaHei,sans-serif;line-height:1.8;color:#334155">{body}</div>'
    out.parent.mkdir(parents=True, exist_ok=True); out.write_text(fragment, encoding="utf-8")
    meta_path = Path(args.meta) if args.meta else out.with_suffix(".json")
    meta_path.write_text(json.dumps({"source": str(source.resolve()), "title": title, "output": str(out.resolve()), "embed_images": args.embed_images, "publish_mode": "mode_e" if args.mode == "e" else "compact_editorial"}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] 公众号粘贴 HTML -> {out}"); print(f"[OK] 元数据 -> {meta_path}"); print("操作：浏览器打开 HTML 后全选复制，粘贴到公众号编辑器。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
