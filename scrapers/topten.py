#!/usr/bin/env python3
"""3) 탑텐키즈 베이비 — SSR 목록(가격인하·아울렛·전체) + /product/api/view.json 사이즈·상태."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from .common import (
    UA_DESKTOP, RateLimiter, clean_text, http_get, log, pct, split_size_labels,
)

BRAND = "topten"
BRAND_NAME = "탑텐키즈 베이비"
SUB_BRAND = "탑텐키즈"

LIST_URLS = [
    ("sale", "https://topten10.goodwearmall.com/display/category/SSMA46A18"),
    ("outlet", "https://display-topten10.goodwearmall.com/category/outlet/SSMA46"),
    ("all", "https://topten10.goodwearmall.com/display/category/SSMA46"),
]
VIEW_URL = "https://topten10.goodwearmall.com/product/api/view.json?godNo={god}"
DETAIL_URL = "https://topten10.goodwearmall.com/product/{god}/detail"
IMG_BASE = "https://img.goodwearmall.com"

HEADERS_HTML = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
HEADERS_JSON = {"Accept": "application/json, text/plain, */*",
                "Referer": "https://topten10.goodwearmall.com/"}


def _list_pages(kind: str, base: str, limiter: RateLimiter) -> List[str]:
    """목록의 godNo 집합(가격 정보는 view.json 사용)."""
    seen: List[str] = []
    page = 1
    max_page = 1
    while page <= max_page and page <= 12:
        url = base if page == 1 else f"{base}?pageNo={page}"
        h = http_get(url, ua=UA_DESKTOP, headers=HEADERS_HTML, limiter=limiter, kind="text")
        if not h:
            break
        pages = [int(x) for x in re.findall(r'data-page="(\d+)"', h)]
        if pages:
            max_page = max(max_page, max(pages))
        # 상품 블록별 godNo·가격(정가>판매가 여부 확인용)
        for m in re.finditer(r'data-godno="([^"]+)"', h):
            g = m.group(1)
            if g not in seen:
                seen.append(g)
        # sale/outlet 은 코너 자체가 세일이지만, all 은 가격 필터를 위해 상품 블록을 함께 넘긴다
        if kind == "all":
            pass
        page += 1
    return seen


def _list_tiles(h: str) -> List[Dict[str, Any]]:
    """목록 HTML 타일 파싱(가격 정보 확인용)."""
    out: List[Dict[str, Any]] = []
    for block in re.split(r'(?=<div class="catalog-item st-tile)', h):
        if not block.startswith('<div class="catalog-item st-tile'):
            continue
        g = re.search(r'data-godno="([^"]+)"', block) or re.search(r'/product/([A-Z0-9]+)/detail', block)
        if not g:
            continue
        price = re.search(r'tile-price st-current">([\d,]+)', block)
        was = re.search(r'tile-price st-was">([\d,]+)', block)
        out.append({
            "god": g.group(1),
            "price": int(price.group(1).replace(",", "")) if price else None,
            "was": int(was.group(1).replace(",", "")) if was else None,
        })
    return out


def _view(god: str, limiter: RateLimiter) -> Optional[Dict[str, Any]]:
    d = http_get(VIEW_URL.format(god=god), ua=UA_DESKTOP, headers=HEADERS_JSON, limiter=limiter, kind="json")
    if not d:
        return None
    return d


def scrape(*, limit: int = 0) -> List[Dict[str, Any]]:
    limiter = RateLimiter(0.12)
    log("[탑텐키즈 베이비] 목록 수집")
    cand: Dict[str, Dict[str, Any]] = {}
    for kind, base in LIST_URLS:
        page = 1
        max_page = 1
        while page <= max_page and page <= 12:
            url = base if page == 1 else f"{base}?pageNo={page}"
            h = http_get(url, ua=UA_DESKTOP, headers=HEADERS_HTML, limiter=limiter, kind="text")
            if not h:
                break
            pages = [int(x) for x in re.findall(r'data-page="(\d+)"', h)]
            if pages:
                max_page = max(max_page, max(pages))
            tiles = _list_tiles(h)
            for t in tiles:
                g = t["god"]
                rec = cand.setdefault(g, {"god": g, "kinds": set(), "list_price": t["price"], "list_was": t["was"]})
                rec["kinds"].add(kind)
                if t["price"] is not None:
                    rec["list_price"] = t["price"]
                if t["was"] is not None:
                    rec["list_was"] = t["was"]
            page += 1
        log(f"  {kind}: 누적 후보 {len(cand)}개")

    # 전수/세일 후보: sale·outlet 코너는 그대로, all 은 목록에서 정가>판매가인 것만
    targets: List[str] = []
    for g, rec in cand.items():
        if "sale" in rec["kinds"] or "outlet" in rec["kinds"]:
            targets.append(g)
        elif rec.get("list_was") and rec.get("list_price") and rec["list_was"] > rec["list_price"]:
            targets.append(g)
    log(f"  view.json 확인 대상 {len(targets)}개 (전체 후보 {len(cand)}개)")

    def work(g: str) -> Optional[Dict[str, Any]]:
        try:
            d = _view(g, limiter)
            if not d:
                return None
            goods = (d.get("goods") or {})
            god = goods.get("god") or {}
            if str(god.get("godSaleSectCd") or "") not in ("SALE_PROGRS", ""):
                return None
            items = goods.get("godItmExList") or []
            buyable = [str(x.get("itmNm") or "").strip() for x in items
                       if str(x.get("itmStatCd") or "") == "SALE_PROGRS"]
            if not buyable:
                return None
            disp, tags = split_size_labels(buyable)
            if not (set(tags) & {"80", "90"}):
                return None
            # 재고 수량(온라인)이 따로 있으면 0 제외 보강
            price_raw = (goods.get("dspGodPrc") or {}).get("salePrc")
            if price_raw is None:
                price_raw = goods.get("dspGodPrc", {}).get("salePrc") or god.get("cvrPrc")
            price = int(float(price_raw)) if price_raw else 0
            if price <= 0:
                return None
            cvr = god.get("cvrPrc")
            old = int(float(cvr)) if cvr and int(float(cvr)) > price else None
            name = clean_text(god.get("godNm"))
            brand = clean_text((goods.get("sysBrnd") or {}).get("brndNm") or "TOPTENKIDS")
            img = goods.get("defaultImage") or ""
            if img and img.startswith("/"):
                img = IMG_BASE + img
            return {
                "id": f"topten-{g}",
                "brand": BRAND,
                "brand_name": BRAND_NAME,
                "sub_brand": brand if brand.upper() != "TOPTENKIDS" else SUB_BRAND,
                "name": name,
                "price": price,
                "old": old,
                "discount": pct(old, price),
                "sizes": disp,
                "size_tags": tags,
                "url": DETAIL_URL.format(god=g),
                "img": img,
                "_ua": "desktop",
            }
        except Exception as e:  # noqa: BLE001
            log(f"  [topten err] {g} {e}")
            return None

    out: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        for rec in ex.map(work, targets):
            if rec:
                out.append(rec)
    log(f"  탑텐키즈 80·90 재고 보유 {len(out)}개 / 확인 {len(targets)}개")
    return out
