#!/usr/bin/env python3
"""5) 코니(Konny) — Cafe24 가격인하 cate_no=233 목록(더보기 2페이지) + 상세 option_stock_data(정확 재고)."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from .common import (
    UA_MOBILE, RateLimiter, cafe24_option_sizes, clean_text, http_get, log, parse_option_stock_data,
    pct, split_size_labels, won_to_int,
)

BRAND = "konny"
BRAND_NAME = "코니"
SUB_BRAND = "코니"

LIST_BASE = "https://konny.co.kr/product/list.html?cate_no=233"
DETAIL_URL = "https://konny.co.kr/product/detail.html?product_no={no}"
SITE = "https://konny.co.kr"


def _parse_list(h: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for p in re.split(r'(?=<li id="anchorBoxId_)', h):
        m = re.match(r'<li id="anchorBoxId_(\d+)"', p)
        if not m:
            continue
        no = m.group(1)
        nm = re.search(r'<div class="prdName"><span[^>]*>([^<]+)</span>', p, re.S)
        if not nm:
            continue
        name = clean_text(nm.group(1))
        price = re.search(r'<div class="price[^"]*"[^>]*>(\d+)</div>', p)
        custom = re.search(r'<div class="custom[^"]*"[^>]*>(\d+)</div>', p)
        pv = int(price.group(1)) if price else None
        ov = int(custom.group(1)) if custom else None
        if pv is None:
            # listitem 텍스트에서 보완 (판매가 / 소비자가)
            text = re.sub(r"<[^>]+>", " ", p)
            m2 = re.findall(r"([\d,]+)\s*원", text)
            nums = [won_to_int(x) for x in m2]
            nums = [n for n in nums if n]
            if len(nums) >= 2:
                pv, ov = min(nums[0], nums[-1]), max(nums[0], nums[-1])
            elif nums:
                pv = nums[0]
        img = re.search(r'<div class="thumb">\s*<img[^>]+src="([^"]+)"', p, re.S)
        img_url = img.group(1) if img else ""
        if img_url.startswith("//"):
            img_url = "https:" + img_url
        if pv is None:
            continue
        out.append({
            "no": no, "name": name, "price": int(pv),
            "orig": int(ov) if ov and int(ov) > int(pv) else None,
            "img": img_url, "url": DETAIL_URL.format(no=no),
        })
    return out


def _detail_sizes(no: str, limiter: RateLimiter) -> Optional[List[str]]:
    h = http_get(DETAIL_URL.format(no=no), ua=UA_MOBILE, headers={"Accept": "text/html,application/xhtml+xml"},
                 limiter=limiter, kind="text", min_len=5000)
    if not h:
        return None
    opt = parse_option_stock_data(h)
    if opt is None:
        return None
    return cafe24_option_sizes(opt, stock_is_number=True)


def scrape(*, limit: int = 0) -> List[Dict[str, Any]]:
    limiter = RateLimiter(0.18)
    log("[코니] 가격인하 cate_no=233 목록 수집")
    h1 = http_get(LIST_BASE, ua=UA_MOBILE, headers={"Accept": "text/html,application/xhtml+xml"},
                  limiter=limiter, kind="text", min_len=5000)
    if not h1:
        raise RuntimeError("코니 목록 수집 실패")
    rows: Dict[str, Dict[str, Any]] = {r["no"]: r for r in _parse_list(h1)}
    total_page = re.search(r'id="more_total_page">(\d+)<', h1)
    tp = int(total_page.group(1)) if total_page else 1
    for page in range(2, min(tp, 6) + 1):
        h = http_get(f"{LIST_BASE}&page={page}", ua=UA_MOBILE, headers={"Accept": "text/html,application/xhtml+xml"},
                     limiter=limiter, kind="text", min_len=5000)
        if not h:
            break
        for r in _parse_list(h):
            rows.setdefault(r["no"], r)
    log(f"  목록 {tp}페이지 · 상품 {len(rows)}개")

    def work(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            sizes = _detail_sizes(r["no"], limiter)
            if not sizes:
                return None
            disp, tags = split_size_labels(sizes)
            if not (set(tags) & {"80", "90"}):
                return None
            return {
                "id": f"konny-{r['no']}",
                "brand": BRAND,
                "brand_name": BRAND_NAME,
                "sub_brand": SUB_BRAND,
                "name": r["name"],
                "price": r["price"],
                "old": r.get("orig"),
                "discount": pct(r.get("orig"), r["price"]),
                "sizes": disp,
                "size_tags": tags,
                "url": r["url"],
                "img": r.get("img") or "",
                "_ua": "mobile",
            }
        except Exception as e:  # noqa: BLE001
            log(f"  [konny err] {r.get('no')} {e}")
            return None

    out: List[Dict[str, Any]] = []
    items = list(rows.values())
    with ThreadPoolExecutor(max_workers=3) as ex:
        for rec in ex.map(work, items):
            if rec:
                out.append(rec)
    log(f"  코니 80·90 재고 보유 {len(out)}개 / 상세 확인 {len(items)}개")
    return out
