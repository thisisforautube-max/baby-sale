#!/usr/bin/env python3
"""baby-sale-pwa 공통 유틸: 캐시, HTTP(재시도·간격제한), 사이즈 매칭, 썸네일, 스냅샷·특이사항."""
from __future__ import annotations

import hashlib
import io
import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

import requests
from PIL import Image

KST = ZoneInfo("Asia/Seoul")

ROOT = Path(__file__).resolve().parent.parent
THUMB_DIR = ROOT / "thumbs"
CACHE_DIR = ROOT / ".cache"
CACHE_TTL = 3 * 3600  # 3시간 내 재실행은 캐시 재사용 (수집 중단 복구용)

UA_DESKTOP = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
UA_MOBILE = (
    "Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)

_print_lock = threading.Lock()


def log(*a: Any, **kw: Any) -> None:
    with _print_lock:
        print(*a, flush=True, **kw)


# ---------------------------------------------------------------------------
# 캐시 (원본 응답을 그대로 보관 → 재실행 시 빠르게 복구)
# ---------------------------------------------------------------------------
def _ckey(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:24]


def cache_get(key: str, kind: str = "text", ttl: float = CACHE_TTL) -> Any:
    if ttl <= 0:
        return None
    p = CACHE_DIR / f"{_ckey(key)}.{kind}"
    try:
        if p.exists() and time.time() - p.stat().st_mtime < ttl:
            if kind == "json":
                return json.loads(p.read_text(encoding="utf-8"))
            if kind == "bin":
                return p.read_bytes()
            return p.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return None
    return None


def cache_put(key: str, kind: str, data: Any) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        p = CACHE_DIR / f"{_ckey(key)}.{kind}"
        if kind == "json":
            p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        elif kind == "bin":
            p.write_bytes(data)
        else:
            p.write_text(data, encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# 스레드별 세션 + 요청 간격 제한
# ---------------------------------------------------------------------------
class RateLimiter:
    def __init__(self, interval: float) -> None:
        self.interval = interval
        self.lock = threading.Lock()
        self.last = 0.0

    def wait(self) -> None:
        if self.interval <= 0:
            return
        with self.lock:
            now = time.monotonic()
            d = self.last + self.interval - now
            if d > 0:
                time.sleep(d)
            self.last = time.monotonic()


_tls = threading.local()

# 이번 실행에서 Cafe24 봇확인(challenge)에 걸린 호스트 → 같은 호스트의 남은 요청은 빠르게 포기(재시도 대기 방지)
_blocked_hosts: Set[str] = set()
_blocked_lock = threading.Lock()


def _host_of(url: str) -> str:
    try:
        from urllib.parse import urlparse
        return urlparse(url).netloc.lower()
    except Exception:  # noqa: BLE001
        return ""


def _mark_blocked(url: str) -> None:
    h = _host_of(url)
    with _blocked_lock:
        if h and h not in _blocked_hosts:
            _blocked_hosts.add(h)
            log(f"  [blocked] {h} — 이번 실행에서는 추가 요청을 중단합니다")


def _is_blocked(url: str) -> bool:
    h = _host_of(url)
    with _blocked_lock:
        return h in _blocked_hosts


def _session(ua: str) -> requests.Session:
    key = "s_" + hashlib.md5(ua.encode()).hexdigest()[:8]
    s = getattr(_tls, key, None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": ua, "Accept-Language": "ko-KR,ko;q=0.9"})
        setattr(_tls, key, s)
    return s


def http_get(
    url: str,
    *,
    ua: str = UA_DESKTOP,
    headers: Optional[Dict[str, str]] = None,
    limiter: Optional[RateLimiter] = None,
    tries: int = 3,
    timeout: float = 25.0,
    kind: str = "text",
    ttl: float = CACHE_TTL,
    min_len: int = 1,
) -> Any:
    """GET → kind('text'|'json'|'bin'). 실패 시 None."""
    ck = f"GET|{ua}|{url}"
    cached = cache_get(ck, "json" if kind == "json" else ("bin" if kind == "bin" else "text"), ttl)
    if cached is not None:
        return cached
    if _is_blocked(url):
        return None
    s = _session(ua)
    last = ""
    for attempt in range(tries):
        if limiter:
            limiter.wait()
        try:
            r = s.get(url, headers=headers, timeout=timeout)
            if r.status_code == 200:
                if kind == "json":
                    try:
                        data = r.json()
                        cache_put(ck, "json", data)
                        return data
                    except ValueError:
                        last = "not json"
                elif kind == "bin":
                    if len(r.content) > min_len:
                        cache_put(ck, "bin", r.content)
                        return r.content
                    last = "short bin"
                else:
                    if ("veritas-hub.cafe24.com" in r.text or "challenges.cloudflare.com" in r.text
                            or "cafe24.com/challenge" in r.text):
                        last = "cafe24 challenge"
                        _mark_blocked(url)
                        return None
                    if len(r.text) > min_len:
                        cache_put(ck, "text", r.text)
                        return r.text
                    last = "short text"
            elif r.status_code in (403, 429, 503):
                last = f"HTTP {r.status_code}"
                time.sleep(2.5 + attempt * 4.0)
                continue
            else:
                last = f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            last = repr(e)[:110]
        time.sleep(0.8 + attempt * 1.2)
    log(f"  [fetch fail] {url[:120]} ({last})")
    return None


def http_post(
    url: str,
    *,
    data: Optional[Dict[str, Any]] = None,
    json_body: Any = None,
    ua: str = UA_DESKTOP,
    headers: Optional[Dict[str, str]] = None,
    limiter: Optional[RateLimiter] = None,
    tries: int = 3,
    timeout: float = 25.0,
    kind: str = "text",
    ttl: float = CACHE_TTL,
) -> Any:
    if json_body is not None:
        body_key = json.dumps(json_body, sort_keys=True, ensure_ascii=False)
    else:
        body_key = "&".join(f"{k}={v}" for k, v in sorted((data or {}).items()))
    ck = f"POST|{ua}|{url}|{body_key}"
    cached = cache_get(ck, "json" if kind == "json" else "text", ttl)
    if cached is not None:
        return cached
    if _is_blocked(url):
        return None
    s = _session(ua)
    last = ""
    for attempt in range(tries):
        if limiter:
            limiter.wait()
        try:
            if json_body is not None:
                r = s.post(url, data=json.dumps(json_body).encode("utf-8"), headers=headers, timeout=timeout)
            else:
                r = s.post(url, data=data, headers=headers, timeout=timeout)
            if r.status_code == 200:
                if kind == "json":
                    try:
                        d = r.json()
                        cache_put(ck, "json", d)
                        return d
                    except ValueError:
                        last = "not json"
                else:
                    if r.text:
                        cache_put(ck, "text", r.text)
                        return r.text
            elif r.status_code in (403, 429, 503):
                last = f"HTTP {r.status_code}"
                time.sleep(2.5 + attempt * 4.0)
                continue
            else:
                last = f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            last = repr(e)[:110]
        time.sleep(0.8 + attempt * 1.2)
    log(f"  [post fail] {url[:120]} ({last})")
    return None


# ---------------------------------------------------------------------------
# Cafe24 `option_stock_data` JS 문자열 파싱 (아가방·코니·오르시떼·룩스루 공통)
# ---------------------------------------------------------------------------
def parse_option_stock_data(html: str) -> Optional[Dict[str, Any]]:
    m = re.search(r"var\s+option_stock_data\s*=\s*'(.*?)';", html, re.S)
    if not m:
        return None
    raw = m.group(1)
    # Cafe24 는 JS 단일따옴표 문자열 안에 JSON 을 \" 로 이스케이프해 넣는다 → JSON 문자열로 감싸 한 번 풀고 다시 파싱
    try:
        js = json.loads('"' + raw.replace("\\'", "'") + '"')
    except Exception:  # noqa: BLE001
        return None
    try:
        d = json.loads(js)
        return d if isinstance(d, dict) else None
    except Exception:  # noqa: BLE001
        return None


def cafe24_option_sizes(opt: Optional[Dict[str, Any]], *, stock_is_number: bool = False) -> List[str]:
    """Cafe24 option_stock_data → 구매 가능한 사이즈 목록(중복 제거, 원래 표기 유지).

    판정: is_selling T, is_display T, is_auto_soldout != T,
          stock_number 가 있으면 0 초과일 때만 구매 가능(None 은 재고 미관리 상품으로 간주해 판매중).
    """
    if not opt:
        return []
    seen: Dict[str, str] = {}
    for v in opt.values():
        if str(v.get("is_selling", "T")).upper() != "T":
            continue
        if str(v.get("is_display", "T")).upper() != "T":
            continue
        if str(v.get("is_auto_soldout", "F")).upper() == "T":
            continue
        sn = v.get("stock_number")
        if sn is not None:
            try:
                if int(sn) <= 0:
                    continue
            except (TypeError, ValueError):
                pass
        ov = v.get("option_value_orginal")
        size = ""
        if isinstance(ov, list) and len(ov) >= 2:
            size = str(ov[-1])
        elif isinstance(ov, list) and len(ov) == 1:
            size = str(ov[0])
        if not size:
            val = str(v.get("option_value") or "")
            size = val.split("-")[-1] if "-" in val else val
        size = re.sub(r"\s+", " ", size).strip()
        if not size:
            continue
        k = size.upper()
        if k not in seen:
            seen[k] = size
    return sorted(seen.values(), key=size_sort_key)


# ---------------------------------------------------------------------------
# 사이즈 표기 → 80/90 호환 태그
#   80: 80, 080, BABY 80, 12M, 12개월, 12-18개월
#   90: 90, 090, BABY 90, 24M, 24개월, 18-24개월
#   18개월/18M 및 80-90 은 둘 다.
# ---------------------------------------------------------------------------
def size_tags(raw: Any) -> Set[str]:
    s = str(raw or "").upper().replace("\u00a0", " ").strip()
    s = re.sub(r"\s+", "", s)
    if not s:
        return set()
    tags: Set[str] = set()
    # 범위 표기: 80-90, 80~90, 80/90
    if re.search(r"(?<!\d)80[-~/~]90(?!\d)", s):
        tags |= {"80", "90"}
    # 개월 범위: 12-18개월, 18-24개월, 12~18M
    for a, b in re.findall(r"(\d{1,2})[-~/~](\d{1,2})(?:개월|M)", s):
        lo, hi = int(a), int(b)
        if lo <= 12 <= hi:
            tags.add("80")
        if lo <= 18 <= hi:
            tags.add("90")
        if lo <= 24 <= hi:
            tags.add("90")
    # 괄호 내용 제거 후 기본 숫자
    base = re.sub(r"\(.*?\)", "", s)
    m = re.fullmatch(r"(?:BABY)?0?(\d{2,3})(?:CM|호|MM)?", base)
    if m:
        num = int(m.group(1))
        if num == 80:
            tags.add("80")
        elif num == 90:
            tags.add("90")
    # 개월/개월수 단독: 12개월, 12M, 18개월, 24개월
    for mm in re.findall(r"(?<!\d)(\d{1,2})(?:개월|M)(?!\d)", s):
        mo = int(mm)
        if mo == 12:
            tags.add("80")
        elif mo == 18:
            tags |= {"80", "90"}
        elif mo == 24:
            tags.add("90")
    return tags


def has_target_size(sizes: Iterable[str]) -> bool:
    for s in sizes:
        if size_tags(s) & {"80", "90"}:
            return True
    return False


def size_sort_key(s: str) -> Tuple[int, float, str]:
    raw = str(s or "").strip()
    t = raw.upper().replace(" ", "").replace("\u00a0", "")
    # 80 / 080 / BABY 80 / 80cm / 80(12-18개월) → 숫자 기준
    m = re.match(r"^(?:BABY)?0?(\d{2,3})(?:CM|호|MM)?(?:[^0-9].*)?$", t)
    if m and not re.match(r"^\d{1,2}(?:개월|M|세)$", t):
        return (0, float(m.group(1)), "")
    # 개월: 12개월 → 80 뒤, 24개월 → 90 뒤가 아니라 숫자 순으로
    m = re.match(r"^(\d{1,2})(?:개월|M)$", t)
    if m:
        return (1, float(m.group(1)) * 3.3, raw)
    m = re.match(r"^(\d{1,2})세$", t)
    if m:
        return (2, float(m.group(1)) * 10, raw)
    return (3, 0.0, raw)


def compact_sizes(sizes: Iterable[str]) -> List[str]:
    """080 → 80 처럼 앞자리 0을 뗀 숫자 사이즈(3자리 이하)만 정리."""
    out = []
    seen = set()
    for s in sizes:
        t = str(s).strip()
        if re.fullmatch(r"0\d{2}", t):
            t = str(int(t))
        if t not in seen:
            seen.add(t)
            out.append(t)
    return sorted(out, key=size_sort_key)


def split_size_labels(sizes: Iterable[str]) -> Tuple[List[str], List[str]]:
    """(표시용 사이즈 목록, 80/90 태그 목록)."""
    disp = compact_sizes(sizes)
    tags: Set[str] = set()
    for s in sizes:
        tags |= size_tags(s)
    return disp, sorted(tags, key=lambda x: (x != "80", x))


# ---------------------------------------------------------------------------
# 썸네일
# ---------------------------------------------------------------------------
THUMB_SIZE = 160
THUMB_QUALITY = 74


def make_thumb_bytes(raw: bytes) -> Optional[bytes]:
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = im.size
        s = min(w, h)
        left = (w - s) // 2
        top = (h - s) // 2
        im = im.crop((left, top, left + s, top + s)).resize((THUMB_SIZE, THUMB_SIZE), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=THUMB_QUALITY, optimize=True)
        return buf.getvalue()
    except Exception:  # noqa: BLE001
        return None


def save_thumb(product_id: str, img_url: str, *, ua: str = UA_DESKTOP, limiter: Optional[RateLimiter] = None) -> bool:
    """이미지 URL → thumbs/{id}.jpg (160×160 JPEG). 이미 있으면 그대로 둔다."""
    if not img_url:
        return False
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    dst = THUMB_DIR / f"{product_id}.jpg"
    if dst.exists() and dst.stat().st_size > 300:
        return True
    url = img_url
    if url.startswith("//"):
        url = "https:" + url
    raw = http_get(url, ua=ua, limiter=limiter, kind="bin", tries=2, timeout=20.0)
    if not raw:
        return False
    th = make_thumb_bytes(raw)
    if not th:
        return False
    try:
        dst.write_bytes(th)
        return True
    except OSError:
        return False


def prune_thumbs(keep_ids: Iterable[str]) -> None:
    keep = set(keep_ids)
    if not THUMB_DIR.exists():
        return
    removed = 0
    for f in THUMB_DIR.glob("*.jpg"):
        if f.stem not in keep:
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
    if removed:
        log(f"  thumbs 정리: {removed}개 삭제")


# ---------------------------------------------------------------------------
# 스냅샷 / 특이사항
# ---------------------------------------------------------------------------
def snapshot_map(snap: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    if not snap:
        return {}
    prods = snap.get("products")
    if isinstance(prods, list):
        return {str(p.get("id")): p for p in prods if p.get("id")}
    if isinstance(prods, dict):
        return prods
    return {}


def make_snapshot(products: List[Dict[str, Any]], now, final: bool = True) -> Dict[str, Any]:
    label = f"{now.month}/{now.day} {now:%H:%M} " + ("최종" if final else "기준")
    return {
        "captured_at": f"{now:%Y-%m-%d %H:%M} KST",
        "captured_at_iso": now.isoformat(timespec="seconds"),
        "label": label,
        "count": len(products),
        "products": {
            p["id"]: {
                "id": p["id"],
                "brand": p["brand"],
                "brand_name": p.get("brand_name") or "",
                "sub_brand": p.get("sub_brand") or "",
                "name": p["name"],
                "price": p["price"],
                "old": p.get("old"),
                "discount": p.get("discount"),
                "sizes": p.get("sizes") or [],
                "size_tags": p.get("size_tags") or [],
                "thumb": p.get("thumb") or "",
                "img": p.get("img") or "",
                "url": p.get("url") or "",
            }
            for p in products
        },
    }


def slim_special(p: Dict[str, Any], extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = {
        "id": p["id"],
        "brand": p["brand"],
        "brand_name": p.get("brand_name") or "",
        "sub_brand": p.get("sub_brand") or "",
        "name": p["name"],
        "price": p["price"],
        "old": p.get("old"),
        "discount": p.get("discount"),
        "sizes": p.get("sizes") or [],
        "size_tags": p.get("size_tags") or [],
        "thumb": p.get("thumb") or "",
        "img": p.get("img") or "",
        "url": p.get("url") or "",
    }
    if extra:
        out.update(extra)
    return out


def compute_specials(
    products: List[Dict[str, Any]],
    prev_products: Dict[str, Dict[str, Any]],
    prev_snap: Optional[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """전일 최종 스냅샷 대비 신규 진입 / 추가 인하 / 품절(내려감)."""
    sp_new: List[Dict[str, Any]] = []
    sp_drops: List[Dict[str, Any]] = []
    sp_gone: List[Dict[str, Any]] = []
    if prev_snap is None:
        return sp_new, sp_drops, sp_gone
    cur_ids = {p["id"] for p in products}
    for p in products:
        prev = prev_products.get(p["id"])
        if not prev:
            sp_new.append(slim_special(p))
            continue
        prev_price = prev.get("price")
        try:
            if prev_price is not None and int(p["price"]) < int(prev_price):
                sp_drops.append(slim_special(p, {
                    "old_price": int(prev_price),
                    "old_discount": prev.get("discount"),
                }))
        except (TypeError, ValueError):
            pass
    for pid, g in prev_products.items():
        if pid in cur_ids:
            continue
        sp_gone.append({
            "id": g.get("id") or pid,
            "brand": g.get("brand") or "",
            "brand_name": g.get("brand_name") or "",
            "sub_brand": g.get("sub_brand") or "",
            "name": g.get("name") or "",
            "price": g.get("price"),
            "old": g.get("old"),
            "discount": g.get("discount"),
            "sizes": g.get("sizes") or [],
            "size_tags": g.get("size_tags") or [],
            "thumb": g.get("thumb") or "",
            "img": g.get("img") or "",
            "url": g.get("url") or "",
        })
    sp_new.sort(key=lambda x: (-(x.get("discount") or 0), x.get("price") or 0))
    sp_drops.sort(key=lambda x: (-(x.get("discount") or 0), x.get("price") or 0))
    sp_gone.sort(key=lambda x: (x.get("brand") or "", x.get("name") or ""))
    return sp_new, sp_drops, sp_gone


def pct(old: Optional[int], price: int) -> Optional[float]:
    try:
        if old and int(old) > int(price) > 0:
            return round((1 - int(price) / int(old)) * 100.0, 1)
    except (TypeError, ValueError):
        pass
    return None


def won_to_int(s: Any) -> Optional[int]:
    if s is None:
        return None
    m = re.search(r"(\d[\d,]*)", str(s))
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except ValueError:
        return None


def clean_text(s: Any) -> str:
    if s is None:
        return ""
    return re.sub(r"\s+", " ", str(s)).strip()
