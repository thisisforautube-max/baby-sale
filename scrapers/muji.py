#!/usr/bin/env python3
"""2) 무인양품(MUJI) 베이비 — BFF JSON API (category 44 키즈 + 45 베이비 전수 → 80·90 재고 보유 세일 상품)."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .common import (
    UA_DESKTOP, RateLimiter, clean_text, http_get, log, pct, size_sort_key, split_size_labels,
)

BRAND = "muji"
BRAND_NAME = "무인양품 베이비"
SUB_BRAND = "무인양품"

LIST_URL = "https://www.mujikorea.co.kr/api/bff/api/products/search/list?category_id={cid}&page={page}&size=50"
PRODUCT_URL = "https://mujikorea.co.kr/products/view/{pid}"

HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.mujikorea.co.kr/",
}

CATEGORIES = [45, 44]  # 45 베이비, 44 키즈 (80·90 없으면 자연 탈락)


def _fetch_category(cid: int, limiter: RateLimiter) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    page = 1
    last = 1
    while page <= last and page <= 20:
        d = http_get(LIST_URL.format(cid=cid, page=page), ua=UA_DESKTOP, headers=HEADERS,
                     limiter=limiter, kind="json")
        if not d or not d.get("success"):
            break
        data = d.get("data") or {}
        rws = data.get("rows") or []
        rows.extend(rws)
        last = int((data.get("paginate") or {}).get("last_page") or 1)
        page += 1
    return rows


def _row_sizes(row: Dict[str, Any]) -> Tuple[List[str], Optional[str], Optional[str]]:
    """(구매 가능한 사이즈 목록, 80/90 재고 있는 첫 컬러 이미지, 대표 이미지)"""
    sizes: List[str] = []
    good_img = None
    any_img = None
    for cname, col in (row.get("options") or {}).items():
        imgs = col.get("images") or []
        img = (imgs[0] if imgs else None) or col.get("image_chip") or None
        if img and not any_img:
            any_img = img
        for sz in (col.get("sizes") or []):
            name = str(sz.get("size") or "").strip()
            stock = sz.get("stock") or 0
            state = str(sz.get("sale_state") or "").upper()
            if stock <= 0 or state in ("SOLDOUT", "OFF", "SOLD_OUT"):
                continue
            sizes.append(name)
            if img and good_img is None and ({"80", "90"} & _tags(name)):
                good_img = img
    return sizes, good_img, any_img


def _tags(name: str):
    from .common import size_tags
    return size_tags(name)


def scrape(*, limit: int = 0) -> List[Dict[str, Any]]:
    limiter = RateLimiter(0.2)
    log("[무인양품 베이비] 아동 카테고리 수집")
    seen = set()
    rows: List[Dict[str, Any]] = []
    for cid in CATEGORIES:
        rs = _fetch_category(cid, limiter)
        log(f"  category {cid}: {len(rs)}개")
        for r in rs:
            pid = r.get("product_id")
            if pid in seen:
                continue
            seen.add(pid)
            rows.append(r)

    out: List[Dict[str, Any]] = []
    for row in rows:
        try:
            retail = int(row.get("retail_price") or 0)
            sell = int(row.get("sell_price") or row.get("last_price") or 0)
            if sell <= 0:
                continue
            # 세일 상품만 (정상가 > 판매가). 할인율 0 이면 제외
            if not (retail > sell):
                continue
            sizes_raw, good_img, any_img = _row_sizes(row)
            if not sizes_raw:
                continue
            disp, tags = split_size_labels(sizes_raw)
            if not (set(tags) & {"80", "90"}):
                continue
            name = clean_text(row.get("product_name"))
            if not name:
                continue
            pid = int(row.get("product_id"))
            out.append({
                "id": f"muji-{pid}",
                "brand": BRAND,
                "brand_name": BRAND_NAME,
                "sub_brand": SUB_BRAND,
                "name": name,
                "price": sell,
                "old": retail if retail > sell else None,
                "discount": pct(retail, sell),
                "sizes": disp,
                "size_tags": tags,
                "url": PRODUCT_URL.format(pid=pid),
                "img": good_img or any_img or "",
                "_ua": "desktop",
            })
        except Exception as e:  # noqa: BLE001
            log(f"  [muji err] {row.get('product_id')} {e}")
    log(f"  MUJI 세일 중 80·90 재고 보유 {len(out)}개")
    return out
