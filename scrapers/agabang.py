#!/usr/bin/env python3
"""4) 아가방몰 (아가방·디즈니베이비 등) — Cafe24 OUTLET cate_no=71 목록 + 상세 option_stock_data."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from .common import (
    UA_MOBILE, RateLimiter, cafe24_option_sizes, clean_text, http_get, log, parse_option_stock_data,
    pct, split_size_labels, won_to_int,
)

BRAND = "agabang"
BRAND_NAME = "아가방몰"
SUB_BRAND = "아가방"

LIST_BASE = "https://agabangmall.com/product/list.html?cate_no=71"
DETAIL_URL = "https://m.agabangmall.com/product/detail.html?product_no={no}"
SITE = "https://agabangmall.com"

MAX_PAGES = 15
# Cafe24 WAF(일시 접속제한)를 피하기 위한 안전 상한 — 목록 최신순 상위 이 개수만 상세 확인
MAX_DETAIL = 285


def _parse_list(h: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for p in re.split(r'(?=<li id="anchorBoxId_)', h):
        m = re.match(r'<li id="anchorBoxId_(\d+)"', p)
        if not m:
            continue
        no = m.group(1)
        nm = re.search(r'<div class="name"><a href="([^"]+)"[^>]*>(.*?)</a></div>', p, re.S)
        if not nm:
            continue
        href, inner = nm.group(1), nm.group(2)
        text = clean_text(re.sub(r"<[^>]+>", " ", inner))
        if text.startswith("상품명"):
            text = text.split(":", 1)[-1].strip() if ":" in text else re.sub(r"^상품명\s*", "", text)
        name = clean_text(text)
        if not name:
            continue

        def li_text(rel: str) -> str:
            mm = re.search(rf'<li rel="{rel}"[^>]*>(.*?)</li>', p, re.S)
            return clean_text(re.sub(r"<[^>]+>", " ", mm.group(1))) if mm else ""

        brand = li_text("브랜드").split(":", 1)[-1].strip() if li_text("브랜드") else "아가방"
        price = won_to_int(li_text("판매가").split(":", 1)[-1])
        orig = won_to_int(li_text("소비자가").split(":", 1)[-1]) if li_text("소비자가") else None
        img = re.search(r'ec-data-src="([^"]+)"', p)
        img_url = img.group(1) if img else ""
        if img_url.startswith("//"):
            img_url = "https:" + img_url
        url = href if href.startswith("http") else SITE + href
        out.append({
            "no": no, "name": name, "brand": brand, "price": price, "orig": orig,
            "img": img_url, "url": url,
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
    limiter = RateLimiter(0.45)  # Cafe24 WAF(일시 접속제한) 회피: 약 2.2 req/s
    log("[아가방몰] OUTLET cate_no=71 목록 수집")
    first = http_get(LIST_BASE, ua=UA_MOBILE, headers={"Accept": "text/html,application/xhtml+xml"},
                     limiter=limiter, kind="text", min_len=5000)
    if not first:
        raise RuntimeError("아가방 목록 수집 실패")
    pages_found = [int(x) for x in re.findall(r'[?&]page=(\d+)', first)]
    max_page = min(max(pages_found or [1]), MAX_PAGES)
    rows: Dict[str, Dict[str, Any]] = {r["no"]: r for r in _parse_list(first)}
    for page in range(2, max_page + 1):
        h = http_get(f"{LIST_BASE}&page={page}", ua=UA_MOBILE, headers={"Accept": "text/html,application/xhtml+xml"},
                     limiter=limiter, kind="text", min_len=5000)
        if not h:
            break
        for r in _parse_list(h):
            rows.setdefault(r["no"], r)
    log(f"  목록 {max_page}페이지 · 상품 {len(rows)}개")

    def work(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            sizes = _detail_sizes(r["no"], limiter)
            if not sizes:
                return None
            disp, tags = split_size_labels(sizes)
            if not (set(tags) & {"80", "90"}):
                return None
            price = r.get("price") or 0
            if price <= 0:
                return None
            orig = r.get("orig")
            if orig is not None and orig <= price:
                orig = None
            return {
                "id": f"agabang-{r['no']}",
                "brand": BRAND,
                "brand_name": BRAND_NAME,
                "sub_brand": r.get("brand") or SUB_BRAND,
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
            log(f"  [agabang err] {r.get('no')} {e}")
            return None

    out: List[Dict[str, Any]] = []
    items = list(rows.values())[:MAX_DETAIL]
    if len(rows) > MAX_DETAIL:
        log(f"  수집 상한 적용: 최신순 상위 {MAX_DETAIL}개만 상세 확인 (전체 {len(rows)}개)")
    with ThreadPoolExecutor(max_workers=2) as ex:
        for rec in ex.map(work, items):
            if rec:
                out.append(rec)
    log(f"  아가방몰 80·90 재고 보유 {len(out)}개 / 상세 확인 {len(items)}개")
    return out
