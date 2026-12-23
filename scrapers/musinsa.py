#!/usr/bin/env python3
"""10) 무신사 베이비 — PLP v4 + curl_cffi(chrome110) 옵션·재고 확인.

수집 기준 (상한)
--------------
A. 베이비패션(카테고리 106001) 세일관, 할인율순 정렬 → **할인율 40% 이상**만 (전체 세일 2,709개 중 약 298개)
B. 브랜드관 `bluedogbaby`(블루독 베이비)·`minkmui`(밍크뮤) 세일 전수 (533 + 353개)
   → A∪B 후보 중 옵션 사이즈가 80·90 계열(80/90/080/090, 12개월→80, 18개월→80·90, 24개월→90)이고
     해당 사이즈 실재고가 1개 이상인 상품만 남긴다.
"""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

from curl_cffi import requests as cr

from .common import (
    RateLimiter, cache_get, cache_put, clean_text, log, pct, size_sort_key, size_tags, split_size_labels,
)

_LIMITER = RateLimiter(0.06)  # 전역 요청 간격(약 16 req/s) — 과다 요청 방지

BRAND = "musinsa"
BRAND_NAME = "무신사 베이비"
SUB_BRAND = "무신사"

PLP_URL = "https://api.musinsa.com/api2/dp/v4/plp/goods"
OPTIONS_URL = "https://goods-detail.musinsa.com/api2/goods/{gid}/options"
INVENTORY_URL = "https://goods-detail.musinsa.com/api2/goods/{gid}/options/v2/prioritized-inventories"
PRODUCT_URL = "https://www.musinsa.com/products/{gid}"

API_HEADERS = {
    "Accept": "application/json",
    "Referer": "https://www.musinsa.com/",
    "Origin": "https://www.musinsa.com",
}

CATEGORY = "106001"
MIN_DISCOUNT = 40
BRANDS = [("bluedogbaby", "블루독 베이비"), ("minkmui", "밍크뮤")]
MAX_CATEGORY_PAGES = 10
MAX_BRAND_PAGES = 12
WORKERS = 3

SKIP_SIZE_KEYS = ("색상", "컬러")


def _sess() -> cr.Session:
    import threading
    tls = getattr(_sess, "_tls", None)
    if tls is None:
        tls = threading.local()
        _sess._tls = tls  # type: ignore[attr-defined]
    s = getattr(tls, "s", None)
    if s is None:
        s = cr.Session(impersonate="chrome110")
        tls.s = s
    return s


def _get(url: str, *, tries: int = 3, timeout: int = 25) -> Optional[Dict[str, Any]]:
    ck = f"MS|GET|{url}"
    c = cache_get(ck, "json")
    if c is not None:
        return c
    s = _sess()
    for attempt in range(tries):
        _LIMITER.wait()
        try:
            r = s.get(url, headers=API_HEADERS, timeout=timeout)
            if r.status_code == 200:
                d = r.json()
                if isinstance(d, dict) and (d.get("meta") or {}).get("result") == "SUCCESS":
                    cache_put(ck, "json", d)
                    return d
            elif r.status_code == 429:
                time.sleep(2.5 * (attempt + 1))
                continue
            else:
                time.sleep(0.8 + attempt)
        except Exception as e:  # noqa: BLE001
            log(f"  [musinsa get err] {url[:90]} {repr(e)[:80]}")
            time.sleep(0.8 + attempt)
    return None


def _post(url: str, body: Dict[str, Any], referer: str, *, tries: int = 3, timeout: int = 25) -> Optional[Dict[str, Any]]:
    ck = f"MS|POST|{url}|{json.dumps(body, sort_keys=True)}"
    c = cache_get(ck, "json")
    if c is not None:
        return c
    s = _sess()
    h = dict(API_HEADERS)
    h["Referer"] = referer
    for attempt in range(tries):
        _LIMITER.wait()
        try:
            r = s.post(url, json=body, headers=h, timeout=timeout)
            if r.status_code == 200:
                d = r.json()
                cache_put(ck, "json", d)
                return d
            elif r.status_code == 429:
                time.sleep(2.5 * (attempt + 1))
                continue
            else:
                time.sleep(0.8 + attempt)
        except Exception as e:  # noqa: BLE001
            log(f"  [musinsa post err] {url[:90]} {repr(e)[:80]}")
            time.sleep(0.8 + attempt)
    return None


def _collect_category() -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    url = (
        f"{PLP_URL}?category={CATEGORY}&gf=A&isSale=true&sortCode=DISCOUNT_RATE"
        f"&size=60&page=1&caller=CATEGORY&countryCode=KR&localeCode=ko-KR"
    )
    for page in range(1, MAX_CATEGORY_PAGES + 1):
        d = _get(url)
        if not d:
            break
        data = d.get("data") or {}
        lst = data.get("list") or []
        if not lst:
            break
        low = min((it.get("saleRate") or 0) for it in lst)
        for it in lst:
            if (it.get("saleRate") or 0) < MIN_DISCOUNT or it.get("isSoldOut"):
                continue
            out[str(it["goodsNo"])] = it
        log(f"  [카테고리 {CATEGORY}] page {page}: {len(lst)}개 (최저 {low}% · 누적 {len(out)})")
        if low < MIN_DISCOUNT:
            break
        nxt = (data.get("pagination") or {}).get("nextPageUrl")
        if not nxt:
            break
        url = nxt
        time.sleep(0.2)
    return out


def _collect_brands() -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for bkey, bname in BRANDS:
        url = (
            f"{PLP_URL}?brand={bkey}&isSale=true&sortCode=DISCOUNT_RATE&size=60&page=1"
            f"&caller=FLAGSHIP&gf=A&countryCode=KR&localeCode=ko-KR"
        )
        for page in range(1, MAX_BRAND_PAGES + 1):
            d = _get(url)
            if not d:
                break
            data = d.get("data") or {}
            lst = data.get("list") or []
            if not lst:
                break
            added = 0
            for it in lst:
                gid = str(it["goodsNo"])
                if gid not in out:
                    it = dict(it)
                    it["_brand_sub"] = bname
                    out[gid] = it
                    added += 1
            log(f"  [{bkey}] page {page}: {len(lst)}개 (+{added} · 누적 {len(out)})")
            nxt = (data.get("pagination") or {}).get("nextPageUrl")
            if not nxt:
                break
            url = nxt
            time.sleep(0.2)
    return out


def _check_one(gid: str, it: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    opt_d = _get(OPTIONS_URL.format(gid=gid))
    if not opt_d:
        return None
    dd = opt_d.get("data") or {}
    basics = dd.get("basic") or []
    option_items = dd.get("optionItems") or []
    if not basics or not option_items:
        return None
    # 사이즈 옵션(기본 옵션 중 사이즈/길이/기장 이름)
    size_basic = None
    for b in basics:
        nm = str(b.get("name") or "")
        if any(k in nm for k in ("사이즈", "길이", "기장")) and not any(sk in nm for sk in SKIP_SIZE_KEYS):
            size_basic = b
            break
    if size_basic is None:
        for b in basics:
            nm = str(b.get("name") or "")
            if not any(sk in nm for sk in SKIP_SIZE_KEYS):
                size_basic = b
                break
    if size_basic is None:
        return None
    size_vals = [(str(v.get("name") or "").strip(), v.get("no")) for v in (size_basic.get("optionValues") or [])]
    if not size_vals:
        return None
    target = [(nm, no) for nm, no in size_vals if size_tags(nm) & {"80", "90"}]
    if not target:
        return None

    # 모든 사이즈 옵션값의 재고를 한 번에 조회 → 구매 가능한 전체 사이즈 칩 계산
    all_nos = [no for _, no in size_vals if no is not None]
    inv_d = _post(INVENTORY_URL.format(gid=gid), {"optionValueNos": all_nos}, PRODUCT_URL.format(gid=gid))
    if not inv_d:
        return None
    inv_rows = inv_d.get("data") or []
    by_variant: Dict[Any, bool] = {}
    for row in inv_rows:
        vid = row.get("productVariantId")
        if vid is None:
            continue
        if not row.get("outOfStock"):
            by_variant[vid] = True
        else:
            by_variant.setdefault(vid, False)

    active_items = [oi for oi in option_items if oi.get("activated", True) and not oi.get("isDeleted")]

    held: List[str] = []
    for nm, vno in size_vals:
        if vno is None:
            continue
        vids = []
        for oi in active_items:
            if vno in (oi.get("optionValueNos") or []) or any(
                v.get("no") == vno for v in (oi.get("optionValues") or [])
            ):
                vids.append(oi.get("no"))
        if any(by_variant.get(v) for v in vids):
            if nm not in held:
                held.append(nm)
    if not held:
        return None
    disp, tags = split_size_labels(held)
    if not (set(tags) & {"80", "90"}):
        return None

    price = int(it.get("price") or 0)
    normal = int(it.get("normalPrice") or 0)
    if price <= 0:
        return None
    old = normal if normal > price else None
    rate = it.get("saleRate")
    discount = float(rate) if isinstance(rate, (int, float)) else pct(old, price)
    sub = it.get("_brand_sub") or clean_text(it.get("brandName")) or SUB_BRAND
    return {
        "id": f"musinsa-{gid}",
        "brand": BRAND,
        "brand_name": BRAND_NAME,
        "sub_brand": sub,
        "name": clean_text(it.get("goodsName")),
        "price": price,
        "old": old,
        "discount": discount,
        "sizes": disp,
        "size_tags": tags,
        "url": it.get("goodsLinkUrl") or PRODUCT_URL.format(gid=gid),
        "img": it.get("thumbnail") or "",
        "_ua": "desktop",
    }


def scrape(*, limit: int = 0) -> List[Dict[str, Any]]:
    log("[무신사 베이비] PLP 후보 수집")
    cat = _collect_category()
    log(f"  카테고리 40%↑ 후보 {len(cat)}개")
    brands = _collect_brands()
    log(f"  브랜드관(블루독베이비·밍크뮤) 세일 후보 {len(brands)}개")

    cands: Dict[str, Dict[str, Any]] = {}
    cands.update(cat)
    cands.update(brands)  # 브랜드 후보가 있으면 _brand_sub 를 유지
    log(f"  합계 후보 {len(cands)}개 → 옵션·재고 확인")

    out: List[Dict[str, Any]] = []
    errs = 0

    def work(item: Tuple[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        gid, it = item
        try:
            return _check_one(gid, it)
        except Exception as e:  # noqa: BLE001
            log(f"  [musinsa err] {gid} {repr(e)[:100]}")
            return None

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for i, rec in enumerate(ex.map(work, list(cands.items())), 1):
            if rec:
                out.append(rec)
            if i % 100 == 0:
                log(f"   재고 확인 {i}/{len(cands)} · 보유 {len(out)} · {time.time() - t0:.0f}s")
    log(f"  무신사 베이비 80·90 재고 보유 {len(out)}개 / 후보 {len(cands)}개 ({time.time() - t0:.0f}s)")
    return out
