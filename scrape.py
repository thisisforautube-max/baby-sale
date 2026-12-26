#!/usr/bin/env python3
"""👶 아기옷 세일 80·90 — 10곳 통합 수집 스크립트

브랜드별 수집 모듈(scrapers/*.py)을 독립 실행해 한 곳이 실패해도 나머지는 살아남게 하고,
80·90 재고가 1개 이상 있는 상품만 모아 data.json / prev_day_snapshot.json / thumbs/ 를 만든다.

사용
----
    python3 scrape.py                  # data.json 갱신 (prev_day_snapshot.json 은 유지)
    python3 scrape.py --finalize-day   # + prev_day_snapshot.json 을 이번 수집본으로 갱신
    python3 scrape.py --only uniqlo,muji   # 특정 브랜드만 (개발용)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scrapers import (  # noqa: E402
    agabang, common, happyland, konny, looxloo, moimoln, muji, musinsa, orcite, topten, uniqlo,
)

from scrapers.common import (  # noqa: E402
    KST, THUMB_DIR, compute_specials, log, make_snapshot, prune_thumbs, slim_special,
    snapshot_map,
)

# (모듈, key, 표시 이름, 정렬 순서)
MODULES = [
    (uniqlo, "uniqlo", "유니클로 베이비"),
    (muji, "muji", "무인양품 베이비"),
    (topten, "topten", "탑텐키즈 베이비"),
    (agabang, "agabang", "아가방몰"),
    (konny, "konny", "코니"),
    (moimoln, "moimoln", "모이몰른"),
    (happyland, "happyland", "해피랜드·압소바"),
    (orcite, "orcite", "오르시떼"),
    (looxloo, "looxloo", "룩스루"),
    (musinsa, "musinsa", "무신사 베이비"),
]

BRAND_ORDER = [m[1] for m in MODULES]
BRAND_NAME = {m[1]: m[2] for m in MODULES}

# 상단 안내·README 에 쓰는 수집 기준 요약
CRITERIA = {
    "common": "사이즈 80·90 호환 표기(80, 80-90, 90, 080, 090, BABY 80, BABY 90, 12M·12개월→80, 18개월→80·90, 24M·24개월→90) 중 하나 이상 재고 1개 이상인 상품만 · 수량 숫자 미표기",
    "uniqlo": "공홈 BABY 가격인하·기간한정 전수에서 80·90 재고 보유분",
    "muji": "아동(키즈+베이비) 카테고리 전수에서 세일(정가>판매가) & BABY 80·90 재고 보유분",
    "topten": "베이비 가격인하(SSMA46A18)·아울렛(SSMA46)·베이비 전체(SSMA46) 목록 전수에서 80·90 재고 보유분",
    "agabang": "OUTLET(cate_no=71) 전수에서 80·90 재고 보유분",
    "konny": "가격인하(cate_no=233) 전수에서 80·90 재고 보유분",
    "moimoln": "style24 아울렛(brandGroupNo=950, formalGb=G009_20) 전수 1,337개 중 080/090 재고 보유분(option1/2 API 재확인)",
    "happyland": "해피랜드·압소바·비키즈 이벤트세일 전체에서 80·90 재고 보유분",
    "orcite": "특가(cate_no=297) 아동 상품 전수에서 80 재고 보유분(아동 사이즈 60~85, 90 없음)",
    "looxloo": "블루독 베이비·밍크뮤·아울렛 알로봇(R.ROBOT) 중 할인율 40%↑만 수집(아울렛몰 전 품목 할인 → 상한 기준), 12개월→80·24개월→90",
    "musinsa": "베이비패션(106001) 세일 할인율 40%↑ + 블루독베이비·밍크뮤 브랜드관 세일 전수 후보 → 옵션 80·90계열 실재고 보유분 중 **할인율 40%↑**만 최종 수집(131개)",
}


def _load_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        log(f"  [warn] {path.name} 읽기 실패: {e}")
        return None


def _normalize(p: Dict[str, Any], key: str) -> Optional[Dict[str, Any]]:
    """브랜드 모듈 반환값을 공통 스키마로 정리."""
    try:
        pid = str(p.get("id") or "").strip()
        name = common.clean_text(p.get("name"))
        price = int(p.get("price") or 0)
        if not pid or not name or price <= 0:
            return None
        old = p.get("old")
        old = int(old) if old is not None and int(old) > price else None
        disc = p.get("discount")
        if disc is None and old:
            disc = common.pct(old, price)
        if disc is not None:
            disc = round(float(disc), 1)
        sizes = list(p.get("sizes") or [])
        tags = list(p.get("size_tags") or [])
        if not tags:
            _, tags = common.split_size_labels(sizes)
        return {
            "id": pid,
            "brand": key,
            "brand_name": BRAND_NAME.get(key, p.get("brand_name") or key),
            "sub_brand": p.get("sub_brand") or "",
            "name": name,
            "price": price,
            "old": old,
            "discount": disc,
            "saving": (old - price) if old else None,
            "sizes": sizes,
            "size_tags": tags,
            "url": p.get("url") or "",
            "img": p.get("img") or "",
            "thumb": f"thumbs/{pid}.jpg",
        }
    except Exception as e:  # noqa: BLE001
        log(f"  [normalize err] {p.get('id')} {e}")
        return None


# ---------------------------------------------------------------------------
# 특이사항 '추가됨' 시각 (specials_updated_at)
# ---------------------------------------------------------------------------
SPECIAL_ADDED_CATS = ("new", "drops", "ups", "rises", "coupons")


def specials_added_keys(specials: Optional[Dict[str, Any]]) -> set:
    """'추가' 성격의 특이사항(신규·인하·인상·쿠폰) 항목 식별 키 집합. 품절(gone)은 제외."""
    keys = set()
    if not isinstance(specials, dict):
        return keys
    for cat in SPECIAL_ADDED_CATS:
        items = specials.get(cat)
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            ident = None
            for f in ("code", "id", "asin", "no", "goodsNo", "name"):
                if it.get(f) not in (None, ""):
                    ident = str(it.get(f))
                    break
            if ident is not None:
                keys.add(f"{cat}:{ident}")
    return keys


def specials_updated_at_for(
    specials: Dict[str, Any],
    old_data: Optional[Dict[str, Any]],
    prev_label_now: str,
    now: datetime,
) -> str:
    """특이사항 상단 '추가됨' 한 줄에 쓸 시각 (KST 'YYYY-MM-DD HH:MM KST').

    - 직전 data.json과 같은 전일 스냅샷 주기(prev_label 동일)에서 추가 특이사항 키가
      새로 생기지 않았으면 직전 specials_updated_at을 유지한다.
    - 새 항목(신규·추가 인하·인상·쿠폰)이 하나라도 새로 생기면 지금 수집 시각으로 갱신한다.
    - 추가 특이사항이 없으면 빈 문자열(화면에서 줄을 그리지 않음).
    """
    cur = specials_added_keys(specials)
    if not cur:
        return ""
    old = old_data if isinstance(old_data, dict) else {}
    same_cycle = str(old.get("prev_label") or "") == str(prev_label_now or "")
    old_keys = specials_added_keys(old.get("specials")) if same_cycle else set()
    prev_stamp = str(old.get("specials_updated_at") or "").strip() if same_cycle else ""
    stamp = now.astimezone(KST).strftime("%Y-%m-%d %H:%M KST")
    if cur - old_keys:
        return stamp
    return prev_stamp or stamp


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="👶 아기옷 세일 80·90 통합 수집")
    ap.add_argument("--finalize-day", action="store_true",
                    help="prev_day_snapshot.json 을 이번 수집본으로 갱신(매일 1회 실행용)")
    ap.add_argument("--only", default="", help="쉼표로 구분한 브랜드 key 만 수집 (개발용)")
    ap.add_argument("--no-thumbs", action="store_true", help="썸네일 다운로드 생략")
    ap.add_argument("--out-dir", default=str(ROOT))
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    data_path = out_dir / "data.json"
    prev_path = out_dir / "prev_day_snapshot.json"

    now = datetime.now(KST)
    log(f"[baby-sale] collect start {now:%Y-%m-%d %H:%M:%S} KST (finalize={args.finalize_day})")

    prev_snap = _load_json(prev_path)
    prev_products = snapshot_map(prev_snap)
    p_label = (prev_snap or {}).get("label") or ""
    # 판매 시작·최근 인하 시각 추적용 직전 data.json (상품별 first_seen / last_drop_at 영구 보존)
    old_data = _load_json(data_path)
    old_track: Dict[str, Dict[str, Any]] = {
        str(x.get("id")): x for x in (old_data or {}).get("products") or [] if isinstance(x, dict)
    }

    only = [x.strip() for x in args.only.split(",") if x.strip()]
    products: List[Dict[str, Any]] = []
    warnings: List[str] = []
    brand_counts: Dict[str, int] = {}
    by_brand_notes: Dict[str, Any] = {}
    t_all = time.time()

    for mod, key, label in MODULES:
        if only and key not in only:
            continue
        t0 = time.time()
        try:
            res = mod.scrape()
            # 무신사는 최종 결과도 할인율 40%↑만 남긴다(수집 시간·data.json 크기 상한)
            if key == "musinsa":
                res = [p for p in res if (p.get("discount") or 0) >= 40]
            n_in = len(res)
            n_ok = 0
            for p in res:
                q = _normalize(p, key)
                if q:
                    products.append(q)
                    n_ok += 1
            brand_counts[key] = n_ok
            by_brand_notes[key] = {
                "name": label,
                "count": n_ok,
                "seconds": round(time.time() - t0, 1),
            }
            log(f"== {label}: {n_ok}개 (수집 {n_in}개 · {time.time() - t0:.0f}s)")
        except Exception as e:  # noqa: BLE001
            msg = f"{label}: 수집 실패 — {repr(e)[:160]}"
            warnings.append(msg)
            brand_counts[key] = 0
            by_brand_notes[key] = {"name": label, "count": 0, "error": repr(e)[:160],
                                   "seconds": round(time.time() - t0, 1)}
            log(f"!! {msg}")
            log(traceback.format_exc(limit=2))

    # 매일 1회 실행 기준: --only 가 아니고 전체 실행이면 빠진 브랜드(0개)도 경고에 남긴다
    if not only:
        for k in BRAND_ORDER:
            if k not in brand_counts:
                warnings.append(f"{BRAND_NAME[k]}: 수집 결과 없음")

    # 중복 id 제거(같은 상품이 두 경로로 들어온 경우 첫 번째 유지)
    seen = set()
    uniq_products: List[Dict[str, Any]] = []
    for p in products:
        if p["id"] in seen:
            continue
        seen.add(p["id"])
        uniq_products.append(p)
    products = uniq_products

    # 최초 발견(first_seen)·최근 가격 인하(last_drop_at) 시각 추적 — 같은 상품이면 기존 값 유지
    stamp = now.strftime("%Y-%m-%d %H:%M")
    for p in products:
        op = old_track.get(p["id"]) or {}
        fs = str(op.get("first_seen") or stamp)
        ld = str(op.get("last_drop_at") or "")
        oldp = op.get("price")
        try:
            oldp = int(oldp) if oldp is not None else None
        except (TypeError, ValueError):
            oldp = None
        if oldp is not None and int(p["price"]) < oldp:
            ld = stamp
        p["first_seen"] = fs
        p["last_drop_at"] = ld
        p["sale_date"] = ld or fs

    # 정렬: 할인율 높은순 → 가격 낮은순 → id
    products.sort(key=lambda p: (
        0 if p.get("discount") is not None else 1,
        -(p.get("discount") or 0), p["price"], p["id"],
    ))

    # 특이사항 (전일 최종 스냅샷 대비)
    sp_new, sp_drops, sp_gone = compute_specials(products, prev_products, prev_snap)

    # 썸네일
    if not args.no_thumbs:
        log("[썸네일] 확보 중…")
        t0 = time.time()

        def th_work(p: Dict[str, Any]) -> None:
            ok = common.save_thumb(p["id"], p.get("img") or "", ua=common.UA_MOBILE)
            if not ok:
                p["thumb"] = ""
            elif not (THUMB_DIR / f"{p['id']}.jpg").exists():
                p["thumb"] = ""

        todo = [p for p in products if p.get("img")]
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(th_work, todo))
        for p in products:
            if p.get("thumb") and not (THUMB_DIR / f"{p['id']}.jpg").exists():
                p["thumb"] = ""
        # 내려간 상품 썸네일(스냅샷에 있던 thumb 유지)
        for g in sp_gone:
            if g.get("thumb") and not (THUMB_DIR / f"{Path(g['thumb']).name}").exists():
                g["thumb"] = ""
        n_have = sum(1 for p in products if p.get("thumb"))
        log(f"  썸네일 {n_have}/{len(products)}개 ({time.time() - t0:.0f}s)")

    counts = {
        "total": len(products),
        "by_brand": {k: brand_counts.get(k, 0) for k in BRAND_ORDER},
        "with80": sum(1 for p in products if "80" in (p.get("size_tags") or [])),
        "with90": sum(1 for p in products if "90" in (p.get("size_tags") or [])),
        "both": sum(1 for p in products if {"80", "90"} <= set(p.get("size_tags") or [])),
        "discount_known": sum(1 for p in products if p.get("discount") is not None),
        "withThumb": sum(1 for p in products if p.get("thumb")),
        "new": len(sp_new),
        "drops": len(sp_drops),
        "gone": len(sp_gone),
        "saleDateKnown": sum(1 for p in products if p.get("sale_date")),
    }
    payload = {
        "schema": 1,
        "generated_at": f"{now:%Y-%m-%d %H:%M} KST",
        "generated_at_iso": now.isoformat(timespec="seconds"),
        "prev_label": p_label or f"{now.month}/{now.day} {now:%H:%M} 기준",
        "count": len(products),
        "counts": counts,
        "brands": [{"key": k, "name": BRAND_NAME[k], "count": brand_counts.get(k, 0)} for k in BRAND_ORDER],
        "criteria": CRITERIA,
        "warnings": warnings,
        "brand_stats": by_brand_notes,
        "specials_updated_at": specials_updated_at_for(
            {"new": sp_new, "drops": sp_drops, "gone": sp_gone},
            old_data, p_label or f"{now.month}/{now.day} {now:%H:%M} 기준", now),
        "specials": {"new": sp_new, "drops": sp_drops, "gone": sp_gone},
        "products": products,
    }
    data_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    log(f"data.json 저장: {counts['total']}개 · 80 {counts['with80']} · 90 {counts['with90']} · "
        f"둘다 {counts['both']} · 신규 {counts['new']} · 인하 {counts['drops']} · 품절 {counts['gone']}")

    # 스냅샷: 첫 실행이거나 --finalize-day 일 때 갱신
    if args.finalize_day or prev_snap is None:
        snap = make_snapshot(products, now, final=True)
        prev_path.write_text(json.dumps(snap, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        log(f"prev_day_snapshot.json 갱신: {snap['captured_at']} ({snap['count']}개)")
    else:
        log(f"prev_day_snapshot.json 유지: {prev_snap.get('label')} ({prev_snap.get('count')}개)")

    # 썸네일 정리
    if not args.no_thumbs and products:
        keep = [p["id"] for p in products] + [g["id"] for g in sp_gone]
        prune_thumbs(keep)

    if warnings:
        log("경고: " + " | ".join(warnings))
    log(f"[baby-sale] done in {time.time() - t_all:.0f}s — {len(products)}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
