# -*- coding: utf-8 -*-
"""줍줍 공고 텔레그램 알림 (GitHub Actions에서 build_lots.py 다음에 실행)

- 새 공고 알림: 수도권(서울·경기·인천) 공고가 data/lots.json 에 처음 보이면 채널에 한 건씩 올린다.
- 아침 요약: 한국시간 06~09시 실행에서 하루 한 번 "오늘 접수 / 내일 접수 / 오늘 당첨 발표"를 올린다.
- 상태: data/notified.json (알린 공고 id, 마지막 요약 날짜). 처음 실행이면 지금 있는 공고는 알린 것으로만 표시하고 요약 1건만 올린다.
환경변수: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (@채널아이디 또는 숫자 id). 없으면 아무것도 보내지 않는다.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

KST = timezone(timedelta(hours=9))
METRO = ("서울", "경기", "인천")
SITE = "https://jupjup-today.pages.dev"
WD = "월화수목금토일"


def md(d: str | None) -> str:
    if not d:
        return "미정"
    dt = datetime.strptime(d, "%Y-%m-%d")
    return f"{dt.month}/{dt.day}({WD[dt.weekday()]})"


def manwon(v: float) -> str:
    v = int(v)
    e, r = divmod(v, 10000)
    if e and r:
        return f"{e}억 {r:,}만원"
    return f"{e}억원" if e else f"{r:,}만원"


def price(lot: dict) -> str:
    ps = [m["priceMax"] for m in lot.get("models") or [] if m.get("priceMax")]
    if not ps:
        return "분양가 공고문 확인"
    lo, hi = min(ps), max(ps)
    return f"분양가 {manwon(hi)}" if lo == hi else f"분양가 {manwon(lo)}~{manwon(hi)}"


def area(lot: dict) -> str | None:
    a = [m["area"] for m in lot.get("models") or [] if m.get("area")]
    if not a:
        return None
    lo, hi = round(min(a)), round(max(a))
    return f"전용 {lo}㎡" if lo == hi else f"전용 {lo}~{hi}㎡"


def rcept(lot: dict) -> str:
    s, e = lot.get("rceptStart"), lot.get("rceptEnd")
    return md(s) if not e or e == s else f"{md(s)}~{md(e)}"


def new_post(lot: dict) -> str:
    lines = [f"[새 줍줍 공고] {lot['name']} ({lot['kind']})"]
    if lot.get("address"):
        lines.append(lot["address"])
    parts = [f"접수 {rcept(lot)}", f"발표 {md(lot.get('winnerDate'))}"]
    if lot.get("households"):
        parts.append(f"{lot['households']}세대")
    lines.append(" · ".join(parts))
    lines.append(" · ".join(x for x in [area(lot), price(lot)] if x))
    lines.append(f"자세히 보기 {SITE}/?lot={lot['id']}")
    lines.append("신청 자격은 청약홈 공고문을 꼭 확인하세요.")
    return "\n".join(lines)


def digest(items: list[dict], today: str) -> str | None:
    tmr = (datetime.strptime(today, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    metro = [x for x in items if x.get("sido") in METRO]
    open_today = [x for x in metro if x.get("rceptStart") and x["rceptStart"] <= today <= (x.get("rceptEnd") or x["rceptStart"])]
    open_tmr = [x for x in metro if x.get("rceptStart") == tmr]
    winners = [x for x in metro if x.get("winnerDate") == today]
    if not (open_today or open_tmr or winners):
        return None
    out = [f"[줍줍 오늘의 일정] {md(today)} 수도권"]

    def block(title: str, rows: list[dict], fmt):
        if rows:
            out.append("")
            out.append(f"■ {title} {len(rows)}건")
            out.extend(fmt(x) for x in rows[:12])
            if len(rows) > 12:
                out.append(f"  외 {len(rows) - 12}건")

    block("오늘 접수", open_today, lambda x: f"- {x['name']} ({x['sido']}, {x['kind']}{', ' + str(x['households']) + '세대' if x.get('households') else ''})")
    block("내일 접수", open_tmr, lambda x: f"- {x['name']} ({x['sido']}, {x['kind']})")
    block("오늘 당첨 발표", winners, lambda x: f"- {x['name']}")
    out.append("")
    out.append(f"전체 일정·분양가 {SITE}")
    return "\n".join(out)


def send(token: str, chat: str, text: str) -> bool:
    for attempt in range(3):
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", json={"chat_id": chat, "text": text, "disable_web_page_preview": True}, timeout=20)
        if r.status_code == 429:
            wait = (r.json().get("parameters") or {}).get("retry_after", 10)
            time.sleep(min(int(wait) + 1, 40))
            continue
        if not r.ok:
            print(f"텔레그램 실패 {r.status_code}: {r.text[:200]}", file=sys.stderr)
        return r.ok
    return False


def main() -> None:
    data_path = Path(sys.argv[1] if len(sys.argv) > 1 else "data/lots.json")
    state_path = data_path.with_name("notified.json")
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("텔레그램 설정 없음: 건너뜀", file=sys.stderr)
        return
    items = json.loads(data_path.read_text(encoding="utf-8"))["items"]
    first = not state_path.exists()
    st = json.loads(state_path.read_text(encoding="utf-8")) if not first else {"notified": [], "digestDate": None}
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    seen = set(st.get("notified") or [])
    sent = 0

    if first:
        seen |= {x["id"] for x in items}
    else:
        for x in items:
            if x["id"] in seen:
                continue
            seen.add(x["id"])
            if x.get("sido") not in METRO:
                continue
            end = x.get("rceptEnd") or x.get("rceptStart") or today
            if end < today:  # 이미 접수가 끝난 공고는 알리지 않음
                continue
            if send(token, chat, new_post(x)):
                sent += 1
            time.sleep(1.5)

    if (first or 6 <= now.hour <= 9) and st.get("digestDate") != today:
        msg = digest(items, today)
        if msg and send(token, chat, msg):
            sent += 1
        st["digestDate"] = today

    st["notified"] = sorted(seen)
    state_path.write_text(json.dumps(st, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"텔레그램 {sent}건 발송 (처음 실행: {first})", file=sys.stderr)


if __name__ == "__main__":
    main()
