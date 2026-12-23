#!/usr/bin/env python3
"""6) 모이몰른 (style24) — 아울렛(brandGroupNo=950, formalGb=G009_20) 목록 JSON + option1/option2 POST JSON 재고 확인.

목록 JSON의 `sizes` 필드(예: '080:N,090:Y')는 N=구매가능, Y=품절.
후보(080/090 N)만 option1/list → option2/list 로 색상별 정확한 재고를 다시 확인한다.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

from .common import (
    UA_DESKTOP, RateLimiter, clean_text, http_post, log, pct, split_size_labels, size_tags,
)

BRAND = "moimoln"
BRAND_NAME = "모이몰른"
SUB_BRAND = "모이몰른"

LIST_URL = "https://www.style24.com/display/category/goods/list"
OPT1_URL = "https://www.style24.com/goods/detail/option1/list"
OPT2_URL = "https://www.style24.com/goods/detail/option2/list"
DETAIL_URL = "https://www.style24.com/goods/detail/form?goodsCd={cd}"
SITE = "https://www.style24.com"

HEADERS = {
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Content-Type": "application/json; charset=UTF-8",
    "X-Requested-With": "XMLHttpRequest",
    "Origin": SITE,
    "Referer": SITE + "/display/category/goods/list/form?brandGroupNo=950&formalGb=G009_20",
}

MAX_PAGES = 30
PAGE_SIZE = 50


def _list_body(page: int) -> Dict[str, Any]:
    return {
        "pageNo": page, "pageSize": PAGE_SIZE, "cateGb": "", "brandCd": "",
        "brandGroupNo": "950", "formalGb": "G009_20",
        "cate1No": "", "cate2No": "", "cate3No": "", "cate4No": "",
        "sortingType": "NEW", "keyword": "",
    }


def _parse_size_flag(s: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for kv in str(s or "").split(","):
        if ":" in kv:
            k, v = kv.split(":", 1)
            out[k.strip()] = v.strip().upper()
    return out


def _opt1(goods_cd: str, limiter: RateLimiter) -> Optional[List[str]]:
    d = http_post(OPT1_URL, json_body={"goodsCd": goods_cd, "optionSoldoutSkip": "N"},
                  ua=UA_DESKTOP, headers=HEADERS, limiter=limiter, kind="json", timeout=25)
    if not isinstance(d, dict):
        return None
    dl = d.get("dataList")
    if dl is None:
        return None
    return [str(x.get("optCd1")) for x in dl if x.get("optCd1") is not None]


def _opt2_stock(goods_cd: str, opt_cd1: str, limiter: RateLimiter) -> Optional[Dict[str, int]]:
    d = http_post(OPT2_URL, json_body={"goodsCd": goods_cd, "optCd1": opt_cd1, "optionSoldoutSkip": "N"},
                  ua=UA_DESKTOP, headers=HEADERS, limiter=limiter, kind="json", timeout=25)
    if not isinstance(d, dict):
        return None
    dl = d.get("dataList")
    if dl is None:
        return None
    stock: Dict[str, int] = {}
    for x in dl:
        size = str(x.get("optCd2") or "").strip()
        if not size:
            continue
        qty = x.get("stockQty") or 0
        sold = str(x.get("soldoutYn") or "N").upper()
        if sold == "Y":
            qty = 0
        try:
            qty = int(qty)
        except (TypeError, ValueError):
            qty = 0
        stock[size] = stock.get(size, 0) + qty
    return stock


def _detail_sizes(item: Dict[str, Any], limiter: RateLimiter) -> Optional[List[str]]:
    cd = item["goodsCd"]
    colors = _opt1(cd, limiter)
    if colors is None:
        return None
    if not colors:
        return []
    total: Dict[str, int] = {}
    any_ok = False
    for c in colors:
        st = _opt2_stock(cd, c, limiter)
        if st is None:
            continue
        any_ok = True
        for k, v in st.items():
            total[k] = total.get(k, 0) + v
    if not any_ok:
        return None
    return [k for k, v in total.items() if v > 0]


def scrape(*, limit: int = 0) -> List[Dict[str, Any]]:
    limiter = RateLimiter(0.1)
    log("[모이몰른] style24 아울렛 목록 수집")
    items: Dict[str, Dict[str, Any]] = {}
    page = 1
    total_page = 1
    while page <= total_page and page <= MAX_PAGES:
        d = http_post(LIST_URL, json_body=_list_body(page), ua=UA_DESKTOP, headers=HEADERS,
                      limiter=limiter, kind="json", timeout=25)
        if not isinstance(d, dict) or not d.get("paging"):
            break
        p = d["paging"]
        total_page = int(p.get("totalPage") or 1)
        for it in d.get("dataList") or []:
            cd = it.get("goodsCd")
            if not cd:
                continue
            items.setdefault(str(cd), it)
        page += 1
    log(f"  아울렛 {total_page}페이지 · 상품 {len(items)}개")

    cands: List[Dict[str, Any]] = []
    for cd, it in items.items():
        flags = _parse_size_flag(it.get("sizes") or "")
        avail = [k for k, v in flags.items() if v == "N"]
        if not any(size_tags(s) & {"80", "90"} for s in avail):
            continue
        cands.append(it)
    log(f"  목록 기준 080/090 재고 있음 후보 {len(cands)}개 → option1/2 재확인")

    def work(it: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        cd = str(it["goodsCd"])
        try:
            sizes = _detail_sizes(it, limiter)
            src_note = ""
            if sizes is None:
                # option API 실패 시 목록 sizes 플래그로 대체
                flags = _parse_size_flag(it.get("sizes") or "")
                sizes = [k for k, v in flags.items() if v == "N"]
                src_note = "list-fallback"
            if not sizes:
                return None
            disp, tags = split_size_labels(sizes)
            if not (set(tags) & {"80", "90"}):
                return None
            price = int(it.get("currPrice") or 0)
            if price <= 0:
                return None
            lp = it.get("listPrice")
            old = int(lp) if lp and int(lp) > price else None
            img = str(it.get("sysImgNm") or "")
            if img.startswith("//"):
                img = "https:" + img
            name = clean_text(it.get("goodsFullNm"))
            return {
                "id": f"moimoln-{cd}",
                "brand": BRAND,
                "brand_name": BRAND_NAME,
                "sub_brand": SUB_BRAND,
                "name": name,
                "price": price,
                "old": old,
                "discount": pct(old, price),
                "sizes": disp,
                "size_tags": tags,
                "url": DETAIL_URL.format(cd=cd),
                "img": img,
                "_ua": "desktop",
                "_note": src_note,
            }
        except Exception as e:  # noqa: BLE001
            log(f"  [moimoln err] {cd} {e}")
            return None

    out: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        for rec in ex.map(work, cands):
            if rec:
                out.append(rec)
    log(f"  모이몰른 080·090 재고 보유 {len(out)}개 / 후보 {len(cands)}개")
    return out
