#!/usr/bin/env python3
"""9) 룩스루 (블루독 베이비 · 밍크뮤 · 알로봇) — looxloo.com Cafe24, 12개월→80 / 24개월→90 호환.

* 룩스루는 아울렛몰이라 전 상품이 할인 판매 → **할인율(소비자가 대비 최적할인가) 40% 이상**만 수집(상한).
* 카테고리: 27 블루독 베이비 / 26 밍크뮤 / 48 아울렛(브랜드 BLUEDOG baby·minkmui·R.ROBOT=알로봇 만).
* 상세 HTML의 option_stock_data 로 사이즈별 재고 확인(일시품절·재고0 제외).
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from .common import (
    UA_MOBILE, RateLimiter, cafe24_option_sizes, clean_text, http_get, log, parse_option_stock_data,
    pct, split_size_labels, won_to_int,
)

BRAND = "looxloo"
BRAND_NAME = "룩스루"
SUB_BRAND = "룩스루"

LIST_BASE = "https://looxloo.com/product/list.html?cate_no={cate}"
DETAIL_URL = "https://looxloo.com/product/detail.html?product_no={no}"

CATS = [
    (27, None, 34, "블루독 베이비"),
    (26, None, 24, "밍크뮤"),
    (48, {"BLUEDOG baby": "블루독 베이비", "minkmui": "밍크뮤", "R.ROBOT": "알로봇"}, 39, None),
]
MIN_DISCOUNT = 40.0
MAX_PAGES = 45
# Cafe24 WAF(일시 접속제한)를 피하기 위한 안전 상한 — 할인율 높은순 상위 이 개수만 상세 확인
MAX_DETAIL = 200


def _parse_list(h: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for p in re.split(r'(?=<li id="anchorBoxId_)', h):
        m = re.match(r'<li id="anchorBoxId_(\d+)"', p)
        if not m:
            continue
        no = m.group(1)
        nm = re.search(r'<div class="name"><a[^>]*class="[^"]*"[^>]*>(.*?)</a></div>', p, re.S)
        if not nm:
            continue
        inner = nm.group(1)
        spans = re.findall(r'<span[^>]*>([^<]+)</span>', inner)
        name = clean_text(spans[-1] if spans else re.sub(r"<[^>]+>", " ", inner))
        if not name or name == "상품명":
            continue

        def rel_num(rel: str) -> Optional[int]:
            mm = re.search(rf'<li rel="{rel}"[^>]*>(.*?)</li>', p, re.S)
            if not mm:
                return None
            txt = re.sub(r"<[^>]+>", " ", mm.group(1))
            return won_to_int(txt)

        brand_m = re.search(r'<li rel="브랜드"[^>]*>(.*?)</li>', p, re.S)
        brand = clean_text(re.sub(r"<[^>]+>", " ", brand_m.group(1))) if brand_m else ""
        brand = brand.split(":", 1)[-1].strip() if ":" in brand else brand
        opt = rel_num("최적할인가")
        price = rel_num("판매가")
        orig = rel_num("소비자가")
        best = opt if opt and opt > 0 else price
        img = re.search(r'(?:ec-data-src|data-onehae-src|src)="(//ecimg\.cafe24img\.com/[^"]+)"', p) or \
              re.search(r'(?:ec-data-src|data-onehae-src)="([^"]+)"', p)
        img_url = img.group(1) if img else ""
        if img_url.startswith("//"):
            img_url = "https:" + img_url
        out.append({
            "no": no, "name": name, "brand": brand, "price": best, "orig": orig,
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
    return cafe24_option_sizes(opt)


def scrape(*, limit: int = 0) -> List[Dict[str, Any]]:
    list_limiter = RateLimiter(0.25)   # 목록은 가볍게
    detail_limiter = RateLimiter(0.6)  # 상세는 약 1.7 req/s로 천천히
    limiter = list_limiter
    log("[룩스루] 카테고리 목록 수집 (블루독 베이비·밍크뮤·아울렛 알로봇)")
    all_rows: Dict[str, Dict[str, Any]] = {}

    for cate, brand_map, approx_pages, fixed_sub in CATS:
        # 첫 페이지에서 마지막 페이지 확인
        first = http_get(LIST_BASE.format(cate=cate), ua=UA_MOBILE,
                         headers={"Accept": "text/html,application/xhtml+xml"}, limiter=limiter,
                         kind="text", min_len=5000)
        if not first:
            log(f"  cate {cate} 목록 실패")
            continue
        pages = [int(x) for x in re.findall(r'[?&]page=(\d+)', first)]
        max_page = min(max(pages or [1]), MAX_PAGES)

        def fetch_page(pg: int):
            if pg == 1:
                return first
            return http_get(f"{LIST_BASE.format(cate=cate)}&page={pg}", ua=UA_MOBILE,
                            headers={"Accept": "text/html,application/xhtml+xml"}, limiter=limiter,
                            kind="text", min_len=5000)

        added = 0
        with ThreadPoolExecutor(max_workers=4) as ex:
            for h in ex.map(fetch_page, range(1, max_page + 1)):
                if not h:
                    continue
                for r in _parse_list(h):
                    if brand_map is not None and r["brand"] not in brand_map:
                        continue
                    sub = fixed_sub or brand_map.get(r["brand"], r["brand"])
                    r["sub_brand"] = sub
                    if r["no"] not in all_rows:
                        all_rows[r["no"]] = r
                        added += 1
        log(f"  cate {cate}: {max_page}페이지 · 추가 {added} (누적 {len(all_rows)})")

    cands: List[Dict[str, Any]] = []
    for r in all_rows.values():
        d = pct(r.get("orig"), r["price"]) if r.get("orig") else None
        if d is not None and d >= MIN_DISCOUNT:
            r["disc"] = d
            cands.append(r)
    cands.sort(key=lambda r: (-(r.get("disc") or 0), r["price"], r["no"]))
    total_cands = len(cands)
    cands = cands[:MAX_DETAIL]
    log(f"  할인율 {MIN_DISCOUNT:.0f}%↑ 후보 {total_cands}개 / 전체 {len(all_rows)}개 → 상한 {len(cands)}개 상세 재고 확인")

    def work(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            sizes = _detail_sizes(r["no"], detail_limiter)
            if not sizes:
                return None
            disp, tags = split_size_labels(sizes)
            if not (set(tags) & {"80", "90"}):
                return None
            orig = r.get("orig")
            price = int(r["price"] or 0)
            if price <= 0:
                return None
            if orig is not None and orig <= price:
                orig = None
            return {
                "id": f"looxloo-{r['no']}",
                "brand": BRAND,
                "brand_name": BRAND_NAME,
                "sub_brand": r.get("sub_brand") or SUB_BRAND,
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
            log(f"  [looxloo err] {r.get('no')} {e}")
            return None

    out: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=2) as ex:
        for rec in ex.map(work, cands):
            if rec:
                out.append(rec)
    log(f"  룩스루 80·90(12·24개월) 재고 보유 {len(out)}개 / 후보 {len(cands)}개")
    return out
