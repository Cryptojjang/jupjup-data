# -*- coding: utf-8 -*-
"""청약홈 무순위·잔여세대·임의공급 공고 → data/lots.json (줍줍 청약 일정 앱 데이터)

수집 코드(applyhome.py)는 reverse-api-engineer로 만든 것(2026-12-06). 청약홈 공개 화면만 읽고,
상세는 접수가 끝난 지 14일이 안 된 공고만 1초 간격으로 조회한다.
사용: python build_lots.py [출력경로 ...]  (기본 ../data/lots.json)
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import applyhome  # noqa: E402

KST = timezone(timedelta(hours=9))
SIDO = ["서울", "경기", "인천", "부산", "대구", "광주", "대전", "울산", "세종", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주"]


def quiet(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **k)


def num(v) -> float | None:
    m = re.search(r"(\d[\d,]*\.?\d*)", str(v or ""))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def sido_of(region: str | None, address: str | None) -> str | None:
    for s in SIDO:
        if (region or "").startswith(s):
            return s
    a = address or ""
    for full, s in [("서울", "서울"), ("경기", "경기"), ("인천", "인천"), ("부산", "부산"), ("대구", "대구"), ("광주", "광주"), ("대전", "대전"), ("울산", "울산"), ("세종", "세종"), ("강원", "강원"), ("충청북", "충북"), ("충청남", "충남"), ("전라북", "전북"), ("전북", "전북"), ("전라남", "전남"), ("경상북", "경북"), ("경상남", "경남"), ("제주", "제주")]:
        if a.startswith(full):
            return s
    return region or None


def price_of(row: dict) -> float | None:
    """주택형 행에서 공급금액(만원) 최고액. '사업주체 문의' 등은 None"""
    best = None
    for k, v in row.items():
        if k in ("housing_type", "exclusive_area", "supply_count"):
            continue
        s = str(v or "")
        if "금액" not in k and "금액" not in s and "분양가" not in k:
            continue
        for m in re.finditer(r"(\d[\d,]{3,})\s*(만원|천원|원)?", s):
            x = float(m.group(1).replace(",", ""))
            unit = m.group(2) or ("원" if x > 10_000_000 else "만원")
            if unit == "원":
                x /= 10000
            elif unit == "천원":
                x /= 10
            if 1000 <= x <= 1_000_000:
                best = max(best or 0, x)
    return round(best) if best else None


def kind_of(label: str | None) -> str:
    s = label or ""
    for k in ("계약취소", "임의공급", "불법행위", "잔여세대", "무순위"):
        if k in s:
            return {"계약취소": "계약취소주택", "불법행위": "불법행위 재공급"}.get(k, k)
    return s or "무순위"


def main() -> None:
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    cutoff = (now - timedelta(days=14)).strftime("%Y-%m-%d")
    s = applyhome.create_session()
    try:
        rows = quiet(applyhome.get_all_announcements, s)
    except TypeError:
        rows = quiet(applyhome.get_all_announcements)
    items = []
    for r in rows:
        end = r.get("subscription_end") or r.get("subscription_start") or r.get("announce_date") or ""
        if end and end < cutoff:
            continue
        d = {}
        try:
            d = quiet(applyhome.get_detail, r["house_manage_no"], r["pblanc_no"])
        except Exception as e:  # 상세가 실패해도 목록 정보로 넣는다
            print(f"상세 실패 {r.get('house_name')}: {e}", file=sys.stderr)
        time.sleep(1)
        models = []
        for m in d.get("housing_types") or []:
            area = num(re.sub(r"[A-Za-z]+$", "", str(m.get("exclusive_area") or m.get("housing_type") or "")))
            models.append({"type": str(m.get("housing_type") or ""), "area": area if area and 10 < area < 400 else None, "households": int(num(m.get("supply_count")) or 0) or None, "priceMax": price_of(m)})
        hh = num(d.get("total_supply_households"))
        if not hh and models:
            hh = sum(x["households"] or 0 for x in models) or None
        address = d.get("supply_address")
        items.append(
            {
                "id": f"{r['house_manage_no']}-{r['pblanc_no']}",
                "houseNo": str(r["house_manage_no"]),
                "pblancNo": str(r["pblanc_no"]),
                "name": r.get("house_name") or d.get("house_name") or "",
                "kind": kind_of(r.get("house_type_label")),
                "sido": sido_of(r.get("region"), address),
                "address": address,
                "pblancDate": r.get("announce_date") or d.get("announce_date"),
                "rceptStart": r.get("subscription_start") or d.get("subscription_start"),
                "rceptEnd": r.get("subscription_end") or d.get("subscription_end"),
                "winnerDate": r.get("winner_announce_date") or d.get("winner_announce_date"),
                "contractStart": d.get("contract_start"),
                "contractEnd": d.get("contract_end"),
                "households": int(hh) if hh else None,
                "developer": r.get("developer"),
                "phone": d.get("contact_phone") or None,
                "homepage": None,
                "models": models,
            }
        )
    items.sort(key=lambda x: (x["rceptStart"] or "9", x["name"]))
    data = {"updatedAt": now.strftime("%Y-%m-%d %H:%M"), "source": "한국부동산원 청약홈 APT 무순위/잔여세대 공개 공고", "items": items}
    outs = [Path(p) for p in sys.argv[1:]] or [HERE.parent / "data" / "lots.json"]
    for o in outs:
        o.parent.mkdir(parents=True, exist_ok=True)
        o.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"공고 {len(items)}건 (목록 {len(rows)}건, 오늘 {today})", file=sys.stderr)


if __name__ == "__main__":
    main()
