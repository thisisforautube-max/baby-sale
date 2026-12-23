#!/usr/bin/env python3
"""1) 유니클로 베이비 — uniqlo-baby-pwa/scrape.py 로직 재사용 (80·90 재고 보유만)."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

from .common import (
    UA_DESKTOP, RateLimiter, clean_text, has_target_size, http_get, log, pct,
    size_sort_key, size_tags, split_size_labels,
)

BRAND = "uniqlo"
BRAND_NAME = "유니클로 베이비"
SUB_BRAND = "유니클로"

UQ_BASE = "https://www.uniqlo.com/kr/api/commerce/v5/ko"
UQ_PRODUCT_PAGE = "https://www.uniqlo.com/kr/ko/products"

HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.uniqlo.com/kr/ko/",
    "Origin": "https://www.uniqlo.com",
}

BABY_SIZE_PREF = ["90", "80", "100", "110", "70", "60", "120", "130", "140", "150"]


def _flag_names(obj: Dict[str, Any]) -> List[str]:
    flags = ((obj or {}).get("flags") or {}).get("priceFlags") or []
    return [f.get("name") or "" for f in flags]


def _display_code(pid: str, l1: str) -> str:
    m = re.match(r"^E?(\d{6})-?(\d{3})?$", pid or "")
    if m and m.group(2) and m.group(2) != "000":
        return f"{m.group(1)}-{m.group(2)}"
    if m:
        return m.group(1)
    return l1 or pid


def _short_size(code: str) -> str:
    s = str(code or "").strip()
    if s.isdigit():
        return str(int(s))
    return s


def _fetch_sale_rows(limiter: RateLimiter) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for off in range(0, 1200, 100):
        url = (
            f"{UQ_BASE}/products?limit=100&offset={off}&withPrices=true"
            f"&flagCodes=discount,limitedOffer&httpFailure=true"
        )
        d = http_get(url, ua=UA_DESKTOP, headers=HEADERS, limiter=limiter, kind="json")
        if not d or d.get("status") != "ok":
            break
        items = (d.get("result") or {}).get("items") or []
        if not items:
            break
        rows.extend(items)
        if len(items) < 100:
            break
    return rows


def _group_candidates(items: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for it in items:
        pid = it.get("productId") or ""
        name = it.get("name") or ""
        if (it.get("genderName") or "") != "BABY":
            continue
        if name.upper().startswith("GU"):
            continue
        pg = str(it.get("priceGroup") or "00")
        base = ((it.get("prices") or {}).get("base") or {}).get("value")
        promo = ((it.get("prices") or {}).get("promo") or {}).get("value")
        rep = it.get("representativeColorDisplayCode")
        imgs = (it.get("images") or {}).get("main") or {}
        img = (imgs.get(rep) or next(iter(imgs.values()), {}) or {}).get("image")
        flags = _flag_names(it.get("representative"))
        m = re.match(r"E?(\d{6})", pid)
        l1 = str(it.get("l1Id") or (m.group(1) if m else pid))
        rec = out.setdefault(pid, {
            "pid": pid, "code": _display_code(pid, l1), "l1": l1, "name": name,
            "rep": rep, "img": img or "", "groups": {}, "flags": [],
        })
        if pg not in rec["groups"]:
            rec["groups"][pg] = {"price": promo or base}
        for f in flags:
            if f and f not in rec["flags"]:
                rec["flags"].append(f)
        if not rec["img"] and img:
            rec["img"] = img
    return out


def _fetch_group_detail(pid: str, pg: str, limiter: RateLimiter) -> Optional[Dict[str, Any]]:
    url = f"{UQ_BASE}/products/{pid}/price-groups/{pg}?withPrices=true"
    d = http_get(url, ua=UA_DESKTOP, headers=HEADERS, limiter=limiter, kind="json")
    if not d or d.get("status") != "ok":
        return None
    return d.get("result") or {}


def _fetch_group_l2s(pid: str, pg: str, limiter: RateLimiter) -> Optional[List[Dict[str, Any]]]:
    url = (
        f"{UQ_BASE}/products/{pid}/price-groups/{pg}/l2s"
        f"?withPrices=true&withStocks=true&includePreviousPrice=true&httpFailure=true"
    )
    d = http_get(url, ua=UA_DESKTOP, headers=HEADERS, limiter=limiter, kind="json")
    if not d or d.get("status") != "ok":
        return None
    r = d.get("result") or {}
    rows: List[Dict[str, Any]] = []
    for l2 in r.get("l2s") or []:
        lid = str(l2.get("l2Id"))
        st = (r.get("stocks") or {}).get(lid) or {}
        pr = (r.get("prices") or {}).get(lid) or {}
        rows.append({
            "l2Id": lid,
            "color": ((l2.get("color") or {}).get("displayCode") or ""),
            "size": ((l2.get("size") or {}).get("displayCode") or ""),
            "qty": st.get("quantity") or 0,
            "status": st.get("statusCode") or "",
            "base": (pr.get("base") or {}).get("value"),
            "promo": (pr.get("promo") or {}).get("value"),
            "flags": _flag_names(l2),
            "sales": l2.get("sales", True),
        })
    return rows


def _process(cand: Dict[str, Any], limiter: RateLimiter) -> Optional[Dict[str, Any]]:
    pid = cand["pid"]
    code = cand["code"]
    pg_list = sorted(cand["groups"].keys())
    detail0 = None
    for pg in pg_list:
        detail0 = _fetch_group_detail(pid, pg, limiter)
        if detail0:
            break
    if not detail0:
        return None
    sizes = {str(s.get("displayCode")): (s.get("name") or "") for s in (detail0.get("sizes") or [])}

    l2_groups: Dict[str, List[Dict[str, Any]]] = {}
    for pg in pg_list:
        rows = _fetch_group_l2s(pid, pg, limiter)
        if rows:
            l2_groups[pg] = rows

    def is_buyable(r: Dict[str, Any]) -> bool:
        if (r.get("qty") or 0) <= 0:
            return False
        if r.get("status") in ("STOCK_OUT", "OUT_OF_STOCK") or r.get("sales") is False:
            return False
        return True

    offers: List[Dict[str, Any]] = []
    buyable_sizes: List[str] = []
    for pg, rows in l2_groups.items():
        for r in rows:
            if not is_buyable(r):
                continue
            sname = sizes.get(r["size"], "")
            if not sname:
                continue
            price = r.get("promo") or r.get("base")
            if not price:
                continue
            short = _short_size(r["size"])
            buyable_sizes.append(short)
            offers.append({
                "pg": pg, "l2Id": r["l2Id"], "color": r["color"], "size_code": r["size"],
                "size_short": short, "price": int(price),
                "base": int(r["base"]) if r.get("base") else None,
            })
    if not offers:
        return None

    # 구매 가능한 전체 사이즈(중복 제거)
    disp_sizes, tags = split_size_labels(buyable_sizes)
    if not (set(tags) & {"80", "90"}):
        return None

    def rank(o: Dict[str, Any]) -> Tuple[Any, ...]:
        rep_hit = 0 if (cand.get("rep") and o["color"] == cand["rep"]) else 1
        pref = BABY_SIZE_PREF.index(o["size_short"]) if o["size_short"] in BABY_SIZE_PREF else len(BABY_SIZE_PREF)
        return (pref, rep_hit, o["price"], o["color"], o["size_code"])

    offers.sort(key=rank)
    best = offers[0]
    pg = best["pg"]
    price = int(best["price"])
    old = best.get("base") if (best.get("base") and int(best["base"]) > price) else None
    url = (
        f"{UQ_PRODUCT_PAGE}/{pid}/{pg}"
        f"?colorDisplayCode={best['color']}&sizeDisplayCode={best['size_code']}"
    )
    name = clean_text(cand["name"])
    return {
        "id": f"uniqlo-{code}",
        "brand": BRAND,
        "brand_name": BRAND_NAME,
        "sub_brand": SUB_BRAND,
        "name": name,
        "price": price,
        "old": old,
        "discount": pct(old, price),
        "sizes": disp_sizes,
        "size_tags": tags,
        "url": url,
        "img": cand.get("img") or "",
        "_ua": "desktop",
    }


def scrape(*, limit: int = 0) -> List[Dict[str, Any]]:
    limiter = RateLimiter(0.3)
    log("[유니클로 베이비] 세일 피드 수집")
    rows = _fetch_sale_rows(limiter)
    cands = _group_candidates(rows)
    plist = sorted(cands.values(), key=lambda c: c["code"])
    log(f"  세일 행 {len(rows)} → BABY 후보 {len(plist)}개")
    out: List[Dict[str, Any]] = []

    def work(c: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            return _process(c, limiter)
        except Exception as e:  # noqa: BLE001
            log(f"  [uniqlo err] {c.get('code')} {e}")
            return None

    with ThreadPoolExecutor(max_workers=2) as ex:
        for rec in ex.map(work, plist):
            if rec:
                out.append(rec)
    log(f"  80·90 재고 보유 {len(out)}개 / 후보 {len(plist)}개")
    return out
