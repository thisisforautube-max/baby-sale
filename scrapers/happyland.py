#!/usr/bin/env python3
"""7) 해피랜드 / 압소바(비키즈 포함) — 이벤트세일(event_sale.php?sno=…) 목록 + layer_option.php 옵션·재고."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

from .common import (
    UA_MOBILE, RateLimiter, clean_text, http_get, http_post, log, pct, split_size_labels, won_to_int,
)

BRAND = "happyland"
BRAND_NAME = "해피랜드·압소바"
SUB_BRAND = "해피랜드"

HOME = "https://m.happylandmall.com/"
EVENT_URL = "https://m.happylandmall.com/goods/event_sale.php?sno={sno}"
OPTION_URL = "https://m.happylandmall.com/goods/layer_option.php"
VIEW_URL = "https://happylandmall.com/goods/goods_view.php?goodsNo={no}"

HEADERS_HTML = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
HEADERS_POST = {
    "Accept": "text/html, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
    "Origin": "https://m.happylandmall.com",
    "Referer": "https://m.happylandmall.com/goods/goods_view.php",
}


def _li_price(block: str, cls_re: str) -> Tuple[Optional[int], Optional[int]]:
    """해당 클래스의 <li> 블록에서 (가격, 할인율%). sale-rate 의 퍼센트는 제외한다."""
    m = re.search(rf'<li class="[^"]*(?:{cls_re})[^"]*"[^>]*>(.*?)</li>', block, re.S)
    if not m:
        return None, None
    inner = m.group(1)
    rate_m = re.search(r'<span[^>]*class="[^"]*sale-rate[^"]*"[^>]*>\s*(\d+)', inner)
    rate = int(rate_m.group(1)) if rate_m else None
    inner = re.sub(r'<span[^>]*class="[^"]*sale-rate[^"]*"[^>]*>.*?</span>', ' ', inner, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", inner)
    return won_to_int(text), rate


def _parse_event(h: str, sno: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for block in re.split(r'(?=<li class="goods_prd_item2)', h):
        if not block.startswith('<li class="goods_prd_item2'):
            continue
        m_no = re.search(r'goods_view\.php\?goodsNo=(\d+)', block)
        m_nm = re.search(r'<li class="prd_name">([^<]+)</li>', block)
        if not m_no or not m_nm:
            continue
        no = m_no.group(1)
        name = clean_text(m_nm.group(1))
        price, rate = _li_price(block, "price")
        orig, _ = _li_price(block, "fixed-price")
        if price is None or price <= 0:
            m_gp = re.search(r'data-goods-price="([\d.]+)"', block)
            if m_gp:
                price = int(float(m_gp.group(1)))
        if price is None or price <= 0:
            continue
        # 고정가가 없는 이벤트(산리오 등)는 할인율로 원가를 역산한다
        if (orig is None or orig <= price) and rate:
            try:
                calc = int(round(price / (1 - rate / 100.0) / 100.0)) * 100
                if calc > price:
                    orig = calc
            except ZeroDivisionError:
                pass
        img = re.search(r'<div class="img"><img[^>]+src="([^"]+)"', block)
        img_url = img.group(1) if img else ""
        if not img_url:
            img = re.search(r'<img[^>]+src="([^"]+)"', block)
            img_url = img.group(1) if img else ""
        out.append({
            "no": no, "name": name, "price": int(price),
            "orig": int(orig) if orig and int(orig) > int(price) else None,
            "img": img_url, "sno": sno,
        })
    return out


def _options(no: str, limiter: RateLimiter) -> Optional[List[str]]:
    """layer_option.php → 구매 가능한 사이즈 목록."""
    h = http_post(OPTION_URL, data={"type": "goods", "goodsNo": no}, ua=UA_MOBILE, headers=HEADERS_POST,
                  limiter=limiter, kind="text", timeout=25)
    if not h:
        return None
    if "data-option-name" not in h:
        # 옵션이 없다는 응답(단품)일 수 있음 → None(제외)
        return None
    sizes: List[str] = []
    for m in re.finditer(
        r'<li class="([^"]*)"[^>]*data-option-name="([^"]+)"[^>]*data-params="([^"]+)"', h
    ):
        cls, oname, params = m.group(1), m.group(2), m.group(3)
        if "disabled" in cls.lower():
            continue
        stock = 0
        try:
            head = params.split("^|^")[0]
            parts = head.split("||")
            stock = int(parts[-1]) if parts and parts[-1].strip().lstrip("-").isdigit() else 0
        except Exception:  # noqa: BLE001
            stock = 0
        if stock <= 0:
            continue
        size = oname.split(":")[-1].strip() if ":" in oname else oname.strip()
        if size:
            sizes.append(size)
    seen = {}
    for s in sizes:
        seen.setdefault(s.upper(), s)
    return sorted(seen.values())


def _sub_brand(name: str) -> str:
    m = re.match(r"^\[([^\]]+)\]", name)
    if m:
        b = m.group(1).strip()
        if b.startswith("압소바"):
            return "압소바"
        if "해피랜드" in b:
            return "해피랜드"
        if "비키즈" in b or b.upper() == "BEKIZ":
            return "비키즈"
        return b
    return SUB_BRAND


def scrape(*, limit: int = 0) -> List[Dict[str, Any]]:
    limiter = RateLimiter(0.14)
    log("[해피랜드·압소바] 이벤트세일 목록 수집")
    home = http_get(HOME, ua=UA_MOBILE, headers=HEADERS_HTML, limiter=limiter, kind="text", min_len=5000)
    if not home:
        raise RuntimeError("해피랜드 홈 수집 실패")
    snos = list(dict.fromkeys(re.findall(r'event_sale\.php\?sno=(\d+)', home)))
    log(f"  이벤트 {len(snos)}건: {snos}")
    items: Dict[str, Dict[str, Any]] = {}
    for sno in snos:
        h = http_get(EVENT_URL.format(sno=sno), ua=UA_MOBILE, headers=HEADERS_HTML,
                     limiter=limiter, kind="text", min_len=5000)
        if not h:
            continue
        n0 = len(items)
        for r in _parse_event(h, sno):
            items.setdefault(r["no"], r)
        log(f"   sno={sno}: +{len(items) - n0} (누적 {len(items)})")
    log(f"  이벤트세일 상품 {len(items)}개 → layer_option 확인")

    def work(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            sizes = _options(r["no"], limiter)
            if not sizes:
                return None
            disp, tags = split_size_labels(sizes)
            if not (set(tags) & {"80", "90"}):
                return None
            # 할인 정보가 없는 컬렉션(정상가) 상품은 '세일'에서 제외
            if not r.get("orig"):
                return None
            return {
                "id": f"happyland-{r['no']}",
                "brand": BRAND,
                "brand_name": BRAND_NAME,
                "sub_brand": _sub_brand(r["name"]),
                "name": r["name"],
                "price": r["price"],
                "old": r.get("orig"),
                "discount": pct(r.get("orig"), r["price"]),
                "sizes": disp,
                "size_tags": tags,
                "url": VIEW_URL.format(no=r["no"]),
                "img": r.get("img") or "",
                "_ua": "mobile",
            }
        except Exception as e:  # noqa: BLE001
            log(f"  [happyland err] {r.get('no')} {e}")
            return None

    out: List[Dict[str, Any]] = []
    rows = list(items.values())
    with ThreadPoolExecutor(max_workers=4) as ex:
        for rec in ex.map(work, rows):
            if rec:
                out.append(rec)
    log(f"  해피랜드·압소바 80·90 재고 보유 {len(out)}개 / 확인 {len(rows)}개")
    return out
