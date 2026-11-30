#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""闲鱼违禁词检测（本地离线，零依赖，只用标准库）。

词库事实源：../references/闲鱼违禁词库.md（13 类）+ 通用违禁词库.md（18 类，默认叠加）。
md 格式（与上游 content-compliance-review 一致，可直接编辑扩充）：

    ## 2. 站外导流类
    **等级**：P0
    **违禁词**：
    - 微信、VX、威信、QQ
    **修正建议**：站内沟通站内解决

用法：
    python check_xianyu_words.py --content "商品标题 描述..."
    python check_xianyu_words.py --file listing.txt --json
    python check_xianyu_words.py --content "..." --no-general --extra mywords.txt --fail-on P1

退出码：0 未命中 --fail-on 指定等级（默认 P0）  1 命中该等级  4 输入或词库错误
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

REF = Path(__file__).resolve().parent.parent / "references"
XIANYU_LIST = REF / "闲鱼违禁词库.md"
GENERAL_LIST = REF / "通用违禁词库.md"
LEVELS = ("P0", "P1", "P2")
RANK = {"P0": 0, "P1": 1, "P2": 2}

# 单字词容易误伤：命中区间被这些安全复合词完整覆盖时，降级为“疑似误伤”，不计入分级
SAFE_COMPOUNDS = {
    "假": ["假如", "假设", "真假", "不假", "假发", "假山", "假期"],
    "仿": ["仿写", "仿古", "仿佛", "仿制图"],
    "奶": ["洗面奶", "奶白色", "奶油色", "奶茶", "牛奶"],
    "乳": ["乳液", "乳清", "乳酸菌"],
    "性": ["理性", "个性化", "弹性", "安全性", "高性能", "稳定性", "男性", "女性"],
    "水": ["水平", "水泥", "香水", "墨水", "胶水", "水分"],
    "血": ["血型", "贫血", "血压"],
    "党": ["党员", "党委"],
    "佛": ["佛像", "佛教", "佛手"],
    "茶": ["茶树", "茶花", "茶几", "奶茶"],
    "烟": ["烟灰缸", "烟斗", "油烟", "烟雾"],
    "酒": ["酒精", "酒红色", "红酒杯"],
    "肉": ["果肉", "肉色"],
}

# 常见规避写法 -> 归一到词库标准词（在归一化文本上做二次替换）
VARIANTS = {
    "微信": ["v信", "薇信", "weixin", "wechat", "微x"],
    "QQ": ["扣扣", "球球", "q群"],
    "加我": ["加一下我", "加v"],
    "链接": ["link", "url"],
    "高仿": ["超仿"],
}

# 闲鱼 P0：站内出现手机号（允许 138 1234 5678 这种分隔写法）
PHONE_RE = re.compile(r"(?<!\d)1[3-9](?:[\s-]?\d){9}(?!\d)")


def normalize(text: str) -> str:
    """NFKC 全角转半角 + 小写 + 去空格。保留标点，避免跨句拼词造成误报。"""
    t = unicodedata.normalize("NFKC", text).lower()
    return re.sub(r"[\s　]+", "", t)


def parse_md(path: Path) -> list:
    """解析词库 md -> [{word, level, category, suggestion}]"""
    entries = []
    if not path.exists():
        return entries
    category = level = suggestion = ""
    in_words = False
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        m = re.match(r"^##\s*(?:\d+\.)?\s*(.+)$", line)
        if m:
            category, level, suggestion, in_words = m.group(1).strip(), "", "", False
            continue
        m = re.match(r"^\*\*等级\*\*[：:]\s*(P\d)", line)
        if m:
            level = m.group(1)
            continue
        m = re.match(r"^\*\*修正建议\*\*[：:]\s*(.+)$", line)
        if m:
            suggestion = m.group(1).strip()
            continue
        if re.match(r"^\*\*违禁词\*\*[：:]", line):
            in_words = True
            continue
        if not in_words or not line.startswith(("-", "*", "+")):
            continue
        body = re.sub(r"（[^）]*）", "", line[1:].strip())
        for w in re.split(r"[、,，;；/]+", body):
            w = w.strip().strip("*_`")
            if w and level in LEVELS:
                entries.append({"word": w, "level": level,
                                "category": category, "suggestion": suggestion})
    return entries


def load_words(use_general: bool, extra: list) -> list:
    words = parse_md(XIANYU_LIST)
    for e in words:
        e["category"] = "闲鱼/" + e["category"]
    if use_general:
        for e in parse_md(GENERAL_LIST):
            e["category"] = "通用/" + e["category"]
            words.append(e)
    for path in extra:
        fp = Path(path)
        if not fp.exists():
            continue
        for ln in fp.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("#"):
                continue
            w, _, lv = ln.partition("=")
            lv = lv.strip().upper()
            words.append({"word": w.strip(), "level": lv if lv in LEVELS else "P0",
                          "category": "自定义", "suggestion": "按平台规则替换"})
    best = {}
    for e in words:
        key = normalize(e["word"])
        if not key:
            continue
        cur = best.get(key)
        if cur is None or RANK[e["level"]] < RANK[cur["level"]]:
            cats = cur["categories"] if cur else []
            best[key] = dict(e, key=key, categories=cats + [e["category"]])
        elif e["category"] not in cur["categories"]:
            cur["categories"].append(e["category"])
    return list(best.values())


def in_safe_compound(text: str, start: int, end: int, word: str) -> bool:
    for comp in SAFE_COMPOUNDS.get(word, []):
        c = normalize(comp)
        if not c or len(c) < (end - start):
            continue
        for i in range(max(0, end - len(c)), min(start, len(text) - len(c)) + 1):
            if text[i:i + len(c)] == c:
                return True
    return False


def drop_contained(hits: list) -> list:
    """同等级中被更长命中完全包住的（最低 / 最低价 / 全网最低）只留最长的，分类信息合并过去。"""
    keep = []
    for h in sorted(hits, key=lambda x: -(x["end"] - x["start"])):
        cover = next((k for k in keep if k["level"] == h["level"] and k["start"] <= h["start"]
                      and h["end"] <= k["end"] and (k["end"] - k["start"]) > (h["end"] - h["start"])), None)
        if cover is None:
            keep.append(h)
        else:
            for cat in h["categories"]:
                if cat not in cover["categories"]:
                    cover["categories"].append(cat)
    return keep

def scan(text_raw: str, words: list) -> dict:
    text = normalize(text_raw)
    for std, alts in VARIANTS.items():
        for a in alts:
            text = text.replace(normalize(a), normalize(std))
    hits, soft = [], []
    seen = set()
    for e in words:
        key, span = e["key"], len(e["key"])
        start = text.find(key)
        while start != -1:
            end = start + span
            if (start, key) not in seen:
                seen.add((start, key))
                rec = {"word": e["word"], "level": e["level"], "start": start, "end": end,
                       "categories": e["categories"], "suggestion": e["suggestion"],
                       "context": text[max(0, start - 12):min(len(text), end + 12)]}
                if len(key) == 1 and in_safe_compound(text, start, end, key):
                    soft.append(rec)
                else:
                    hits.append(rec)
            start = text.find(key, end)
    for m in PHONE_RE.finditer(text):
        hits.append({"word": m.group(0), "level": "P0", "start": m.start(), "end": m.end(),
                     "categories": ["闲鱼/站外导流类"], "suggestion": "站内沟通，删除手机号",
                     "context": text[max(0, m.start() - 12):m.end() + 12]})
    hits = drop_contained(hits)
    hits.sort(key=lambda h: (RANK[h["level"]], h["word"]))
    counts = {lv: sum(1 for h in hits if h["level"] == lv) for lv in LEVELS}
    if counts["P0"]:
        verdict = "REJECT"
    elif counts["P1"]:
        verdict = "WARN"
    elif counts["P2"]:
        verdict = "NOTICE"
    else:
        verdict = "PASS"
    return {"verdict": verdict, "levels": counts, "hits": hits, "soft_hits": soft,
            "chars": len(text_raw), "words_loaded": len(words)}


def report(r: dict, quiet: bool) -> str:
    if r["verdict"] == "PASS" and not r["soft_hits"]:
        return "通过：未命中闲鱼/通用违禁词（词库 %d 条）。" % r["words_loaded"]
    label = {"REJECT": "不通过，P0 必须改", "WARN": "有风险，建议替换 P1",
             "NOTICE": "仅场景敏感词告警", "PASS": "通过"}[r["verdict"]]
    bar = "=" * 56
    out = [bar, "闲鱼违禁词检测报告（本地词库，未联网）", bar,
           "结论：%s（P0=%d P1=%d P2=%d）  文本 %d 字  词库 %d 条"
           % (label, r["levels"]["P0"], r["levels"]["P1"], r["levels"]["P2"],
              r["chars"], r["words_loaded"]), "-" * 56]
    for h in r["hits"]:
        out.append("[%s] %s  分类：%s" % (h["level"], h["word"], "、".join(h["categories"][:3])))
        out.append("     上下文：…%s…" % h["context"])
        if h["suggestion"] and not quiet:
            out.append("     建议：%s" % h["suggestion"])
    if r["soft_hits"]:
        out.append("-" * 56)
        out.append("疑似误伤（单字落在安全复合词内，未计入）：%s"
                   % "、".join(sorted({h["word"] for h in r["soft_hits"]})))
    out.append("-" * 56)
    out.append("提示：闲鱼不公开完整违禁词表，结果为启发式判断，最终以发布时 App 实时提示为准。")
    return "\n".join(out)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):          # 中文 Windows 控制台默认 GBK，强制 UTF-8
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="闲鱼违禁词检测（本地离线）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--content", help="待检测文本")
    g.add_argument("--file", help="待检测文本文件（utf-8）")
    ap.add_argument("--json", action="store_true", help="输出 JSON，便于接自动化")
    ap.add_argument("--no-general", action="store_true", help="只用闲鱼词库，不叠加通用词库")
    ap.add_argument("--extra", action="append", default=[], help="自定义词表，每行一个词，可写 词=P1")
    ap.add_argument("--fail-on", choices=["P0", "P1", "P2", "none"], default="P0",
                    help="退出码阈值（默认 P0）")
    ap.add_argument("--quiet", action="store_true", help="不打印修改建议")
    a = ap.parse_args()

    text = a.content
    if a.file:
        fp = Path(a.file)
        if not fp.exists():
            print("文件不存在：%s" % fp, file=sys.stderr)
            return 4
        text = fp.read_text(encoding="utf-8", errors="replace")
    if not text or not text.strip():
        print("待检测文本为空。", file=sys.stderr)
        return 4
    if not XIANYU_LIST.exists():
        print("词库缺失：%s" % XIANYU_LIST, file=sys.stderr)
        return 4

    r = scan(text, load_words(not a.no_general, a.extra))
    print(json.dumps(r, ensure_ascii=False, indent=2) if a.json else report(r, a.quiet))
    if a.fail_on == "none":
        return 0
    strict = {"P0": ["P0"], "P1": ["P0", "P1"], "P2": list(LEVELS)}[a.fail_on]
    return 1 if any(r["levels"][lv] for lv in strict) else 0


if __name__ == "__main__":
    sys.exit(main())