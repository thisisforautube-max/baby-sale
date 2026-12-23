#!/usr/bin/env python3
"""8) 오르시떼 — Cafe24 특가 cate_no=297 목록(1,463개) 중 '아동' 상품만 + 상세 option_stock_data (아동 사이즈 80 포함, 90 없음)."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from .common import (
    UA_MOBILE, RateLimiter, cafe24_option_sizes, clean_text, http_get, log, parse_option_stock_data,
    pct, split_size_labels, won_to_int,
)

BRAND = "orcite"
BRAND_NAME = "오르시떼"
SUB_BRAND = "오르시떼"

LIST_BASE = "https://orcite.co.kr/product/list.html?cate_no=297"
DETAIL_URL = "https://orcite.co.kr/product/detail.html?product_no={no}"
KID_WORDS = ("아동", "키즈", "유아", "베이비", "신생아", "주니어")

MAX_PAGES = 25
# Cafe24 WAF(일시 접속제한)를 피하기 위한 안전 상한 — 목록 최신순 상위 이 개수만 상세 확인
MAX_DETAIL = 120


def _parse_list(h: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for block in re.split(r'(?=<li class="fade xans-record-)', h):
        if not block.startswith('<li class="fade xans-record-'):
            continue
        m = re.search(
            r'<p class="name[^"]*"\s+data_custom="(\d+)"\s+data_price="(\d+)"><a href="([^"]+)">([^<]+)</a>',
            block,
        )
        if not m:
            continue
        orig, price, href, name = int(m.group(1)), int(m.group(2)), m.group(3), clean_text(m.group(4))
        pno = re.search(r"product_no=(\d+)", href)
        if not pno:
            continue
        img = re.search(r'<img src="(//m\.orcite\.co\.kr/web/product/[^"]+)"', block) or \
              re.search(r'<img src="(//[^"]+\.jpg)"', block)
        img_url = img.group(1) if img else ""
        if img_url.startswith("//"):
            img_url = "https:" + img_url
        out.append({
            "no": pno.group(1), "name": name, "price": price, "orig": orig,
            "img": img_url, "url": DETAIL_URL.format(no=pno.group(1)),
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
    return cafe24_option_sizes(opt)


def scrape(*, limit: int = 0) -> List[Dict[str, Any]]:
    limiter = RateLimiter(0.7)  # Cafe24 WAF 회피: 약 1.4 req/s
    log("[오르시떼] 특가 cate_no=297 목록 수집")
    first = http_get(LIST_BASE, ua=UA_MOBILE, headers={"Accept": "text/html,application/xhtml+xml"},
                     limiter=limiter, kind="text", min_len=5000)
    if not first:
        raise RuntimeError("오르시떼 목록 수집 실패")
    pages_found = [int(x) for x in re.findall(r'[?&]page=(\d+)', first)]
    max_page = min(max(pages_found or [1]), MAX_PAGES)
    all_rows: Dict[str, Dict[str, Any]] = {r["no"]: r for r in _parse_list(first)}
    for page in range(2, max_page + 1):
        h = http_get(f"{LIST_BASE}&page={page}", ua=UA_MOBILE, headers={"Accept": "text/html,application/xhtml+xml"},
                     limiter=limiter, kind="text", min_len=5000)
        if not h:
            break
        for r in _parse_list(h):
            all_rows.setdefault(r["no"], r)
    kids = [r for r in all_rows.values() if any(w in r["name"] for w in KID_WORDS)]
    total_kids = len(kids)
    kids = kids[:MAX_DETAIL]
    log(f"  특가 {max_page}페이지 · 전체 {len(all_rows)}개 · 아동 {total_kids}개 → 상한 {len(kids)}개(최신순)")

    def work(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            sizes = _detail_sizes(r["no"], limiter)
            if not sizes:
                return None
            disp, tags = split_size_labels(sizes)
            if not (set(tags) & {"80", "90"}):
                return None
            price = int(r["price"] or 0)
            orig = r.get("orig")
            if price <= 0:
                return None
            if orig is not None and orig <= price:
                orig = None
            return {
                "id": f"orcite-{r['no']}",
                "brand": BRAND,
                "brand_name": BRAND_NAME,
                "sub_brand": SUB_BRAND,
                "name": r["name"],
                "price": price,
                "old": orig,
                "discount": pct(orig, price),
                "sizes": disp,
                "size_tags": tags,
                "url": r["url"],
                "img": r.get("img") or "",
                "_ua": "mobile",
            }
        except Exception as e:  # noqa: BLE001
            log(f"  [orcite err] {r.get('no')} {e}")
            return None

    out: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=2) as ex:
        for rec in ex.map(work, kids):
            if rec:
                out.append(rec)
    log(f"  오르시떼 80 재고 보유 {len(out)}개 / 아동 확인 {len(kids)}개")
    return out
