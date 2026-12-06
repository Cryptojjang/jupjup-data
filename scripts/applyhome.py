#!/usr/bin/env python3
"""
Korean Housing Subscription (청약홈) APT 무순위/잔여세대 API Client
Site: https://www.applyhome.co.kr
Page: APT 무순위/잔여세대 분양정보/경쟁률

Endpoints discovered by network analysis:
  LIST   POST /ai/aia/selectAPTRemndrLttotPblancListView.do
  DETAIL POST /ai/aia/selectAPTRemndrLttotPblancDetailView.do

Usage:
    python api_client.py              # JSON of all announcements (60-day window)
    python api_client.py --detail     # also fetch detail for first item
"""

import sys
import re
import json
import argparse
import requests
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

BASE_URL = "https://www.applyhome.co.kr"
LIST_URL  = BASE_URL + "/ai/aia/selectAPTRemndrLttotPblancListView.do"
DETAIL_URL = BASE_URL + "/ai/aia/selectAPTRemndrLttotPblancDetailView.do"

ITEMS_PER_PAGE = 10  # fixed by the site

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
    "Referer": LIST_URL,
    "Content-Type": "application/x-www-form-urlencoded",
}

# House type code → Korean label mapping (data-hsecd values)
HSECD_LABEL: Dict[str, str] = {
    "01": "무순위(사후)",
    "02": "무순위(사전)",
    "03": "불법행위재공급",
    "04": "무순위(사후)",   # observed in live data
    "06": "불법행위재공급",
    "11": "임의공급",
}

# Filter checkbox values (passed to beginPd/endPd form)
# When submitting, check chk0 for "전체" (all types)
ALL_TYPES_CHECKBOX = {"chk0": ""}

# Area codes for suplyAreaCode (use "" for all)
AREA_CODES = [
    "", "강원", "경기", "경남", "경북", "광주", "대구", "대전",
    "부산", "서울", "세종", "울산", "인천", "전남", "전북",
    "제주", "충남", "충북",
]


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------

def create_session() -> requests.Session:
    """Create a requests Session with shared headers."""
    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)
    return session


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _strip_tags(text: str) -> str:
    """Remove all HTML tags from a string."""
    return re.sub(r"<[^>]+>", "", text)


def _clean(text: str) -> str:
    """Remove tags and collapse whitespace."""
    return re.sub(r"\s+", " ", _strip_tags(text)).strip()


def _split_period(text: str) -> Tuple[str, str]:
    """Split 'YYYY-MM-DD ~ YYYY-MM-DD' into (start, end)."""
    text = _clean(text)
    if "~" in text:
        parts = text.split("~", 1)
        return parts[0].strip(), parts[1].strip()
    return text, text


def _extract_phone(html: str) -> str:
    """Extract the contact phone number from detail page HTML."""
    # Pattern: 분양사무실 (XXXX-XXXX) or 사업주체 (XXXX-XXXX-XXXX)
    m = re.search(r"분양사무실\s*\(([^)]+)\)", html)
    if m:
        return m.group(1).strip()
    # Fallback: any phone-like pattern
    m = re.search(r"\b(\d{2,4}-\d{3,4}-\d{4}|\d{4}-\d{4})\b", html)
    if m:
        return m.group(1)
    return ""


# ---------------------------------------------------------------------------
# List page
# ---------------------------------------------------------------------------

def _fetch_list_page_html(
    session: requests.Session,
    begin_pd: str,
    end_pd: str,
    suply_area_code: str = "",
    house_nm: str = "",
    page_index: int = 1,
    order_by_secd: str = "",
    order_by_mth: str = "",
) -> str:
    """POST to the list endpoint and return raw HTML."""
    data: Dict[str, str] = {
        "beginPd": begin_pd,
        "endPd": end_pd,
        "suplyAreaCode": suply_area_code,
        "houseNm": house_nm,
        "chk0": "",          # 전체 (all house types)
        "pageIndex": str(page_index),
    }
    if order_by_secd:
        data["orderbySecd"] = order_by_secd
    if order_by_mth:
        data["orderbyMth"] = order_by_mth

    resp = session.post(LIST_URL, data=data, timeout=30)
    resp.encoding = "utf-8"
    return resp.text


def _parse_total(html: str) -> int:
    """Extract the total number of items from the list page."""
    m = re.search(r"총게시물\s*:\s*<b[^>]*>(\d+)</b>", html)
    return int(m.group(1)) if m else 0


def _parse_list_rows(html: str) -> List[Dict[str, Any]]:
    """
    Parse all <tr data-pbno=... data-hmno=...> rows from the list page.

    Returns list of dicts with these fields:
        house_manage_no, pblanc_no, house_name, house_type_code,
        house_type_label, region, developer,
        announce_date, subscription_start, subscription_end,
        winner_announce_date, detail_url, detail_post_params
    """
    row_re = re.compile(
        r'<tr\s+data-pbno="(\d+)"\s+data-hmno="(\d+)"\s+data-hsecd="(\w+)"\s+'
        r'data-honm="([^"]+)">(.*?)</tr>',
        re.DOTALL,
    )
    td_re = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)

    rows = []
    for m in row_re.finditer(html):
        pbno  = m.group(1)   # 공고번호
        hmno  = m.group(2)   # 주택관리번호
        hsecd = m.group(3)   # house type code
        honm  = m.group(4)   # house name

        tds = [_clean(c) for c in td_re.findall(m.group(5))]
        # Columns: 지역, 구분, 주택명, 시행사, 모집공고일, 청약기간, 당첨자발표, 경쟁률
        region        = tds[0] if len(tds) > 0 else ""
        house_type    = tds[1] if len(tds) > 1 else HSECD_LABEL.get(hsecd, hsecd)
        developer     = tds[3] if len(tds) > 3 else ""
        announce_date = tds[4] if len(tds) > 4 else ""
        sub_period    = tds[5] if len(tds) > 5 else ""
        winner_date   = tds[6] if len(tds) > 6 else ""

        sub_start, sub_end = _split_period(sub_period)

        rows.append({
            "house_manage_no":      hmno,
            "pblanc_no":            pbno,
            "house_name":           honm,
            "house_type_code":      hsecd,
            "house_type_label":     house_type,
            "region":               region,
            "developer":            developer,
            "announce_date":        announce_date,
            "subscription_start":   sub_start,
            "subscription_end":     sub_end,
            "winner_announce_date": winner_date,
            "detail_url":           DETAIL_URL,
            "detail_post_params":   {"houseManageNo": hmno, "pblancNo": pbno},
        })
    return rows


def fetch_list_page(
    session: requests.Session,
    begin_pd: str,
    end_pd: str,
    suply_area_code: str = "",
    house_nm: str = "",
    page_index: int = 1,
) -> Dict[str, Any]:
    """
    Fetch one page of the remaining-units announcement list.

    Args:
        session:          Shared requests.Session.
        begin_pd:         Start year-month, e.g. "202410".
        end_pd:           End year-month,   e.g. "202702".
        suply_area_code:  Region filter, e.g. "서울", or "" for all.
        house_nm:         House name keyword search, or "".
        page_index:       1-based page number.

    Returns:
        {
          "total":         int,          # total items across all pages
          "announcements": [ {...}, ... ] # items on this page
        }
    """
    html = _fetch_list_page_html(
        session, begin_pd, end_pd, suply_area_code, house_nm, page_index
    )
    return {
        "total":         _parse_total(html),
        "announcements": _parse_list_rows(html),
    }


def get_all_announcements(
    begin_pd: Optional[str] = None,
    end_pd:   Optional[str] = None,
    suply_area_code: str = "",
    house_nm: str = "",
) -> List[Dict[str, Any]]:
    """
    Collect every announcement in the given date range across all pages.

    Args:
        begin_pd:  Start year-month "YYYYMM". Default: 60 days ago.
        end_pd:    End year-month   "YYYYMM". Default: 60 days ahead.
                   Note: the site caps the range at 12 months.
        suply_area_code: Region filter (see AREA_CODES list), "" = all.
        house_nm:  Optional keyword to filter by house or developer name.

    Returns:
        List of announcement dicts (see fetch_list_page for field names).
    """
    today = datetime.today()
    if begin_pd is None:
        begin_pd = (today - timedelta(days=60)).strftime("%Y%m")
    if end_pd is None:
        end_pd   = (today + timedelta(days=60)).strftime("%Y%m")

    session = create_session()
    all_items: List[Dict[str, Any]] = []
    page = 1
    total: Optional[int] = None

    while True:
        result = fetch_list_page(
            session, begin_pd, end_pd, suply_area_code, house_nm, page
        )
        if total is None:
            total = result["total"]

        items = result["announcements"]
        all_items.extend(items)

        # Stop when we have fetched all items or got an empty page
        if not items or len(all_items) >= total:
            break
        page += 1

    return all_items


# ---------------------------------------------------------------------------
# Detail page
# ---------------------------------------------------------------------------

def _fetch_detail_html(
    session: requests.Session,
    house_manage_no: str,
    pblanc_no: str,
) -> str:
    """POST to the detail endpoint and return raw HTML."""
    data = {
        "houseManageNo": house_manage_no,
        "pblancNo":      pblanc_no,
    }
    resp = session.post(DETAIL_URL, data=data, timeout=30)
    resp.encoding = "utf-8"
    return resp.text


def _parse_detail_html(
    html: str,
    house_manage_no: str,
    pblanc_no: str,
) -> Dict[str, Any]:
    """
    Parse the detail popup HTML into a structured dict.

    Fields returned:
        house_manage_no, pblanc_no, house_name,
        supply_address, total_supply_households,
        announce_date, subscription_start, subscription_end,
        winner_announce_date, contract_start, contract_end,
        contact_phone, move_in_month,
        housing_types: [ { housing_type, exclusive_area,
                           supply_count, price_or_notes } ]
    """
    # House name (in the <th colspan="2"> header)
    nm_m = re.search(r'<th[^>]+colspan="2"[^>]*>\s*([^<]+?)\s*</th>', html, re.DOTALL)
    house_name = _clean(nm_m.group(1)) if nm_m else ""

    # Supply address
    addr_m = re.search(r"공급위치</td>\s*<td[^>]*>([^<]+)</td>", html, re.DOTALL)
    supply_address = _clean(addr_m.group(1)) if addr_m else ""

    # Supply scale (공급규모) → total households
    scale_m = re.search(r"공급규모</td>\s*<td[^>]*>([^<]+)</td>", html, re.DOTALL)
    total_supply = _clean(scale_m.group(1)) if scale_m else ""

    # Schedule fields
    ann_m = re.search(r"모집공고일</th>\s*<td[^>]*>([^<]+)</td>", html, re.DOTALL)
    announce_date = _clean(ann_m.group(1)) if ann_m else ""

    sub_m = re.search(
        r'청약접수</th>\s*<td[^>]*id="subscrptRceptPd"[^>]*>(.*?)</td>', html, re.DOTALL
    )
    sub_text = _clean(_strip_tags(sub_m.group(1))) if sub_m else ""
    sub_start, sub_end = _split_period(sub_text)

    win_m = re.search(r"당첨자 발표일</th>\s*<td[^>]*>([^<]+)</td>", html, re.DOTALL)
    winner_date = _clean(win_m.group(1)) if win_m else ""

    con_m = re.search(r"계약일</th>\s*<td[^>]*>([^<]+)</td>", html, re.DOTALL)
    contract_text = _clean(con_m.group(1)) if con_m else ""
    contract_start, contract_end = _split_period(contract_text)

    # Contact phone
    contact_phone = _extract_phone(html)

    # Move-in month
    mi_m = re.search(r"입주예정월\s*:\s*([\d.]+)", html)
    move_in_month = mi_m.group(1) if mi_m else ""

    # Housing type table (주택형, 공급세대수, 분양가 or 비고)
    housing_types: List[Dict[str, str]] = []

    # Identify the supply section table (after "공급내역 및 입주예정월" heading)
    supply_section = re.search(
        r"공급내역 및 입주예정월.*?<tbody>(.*?)</tbody>",
        html,
        re.DOTALL,
    )
    if supply_section:
        tbody = supply_section.group(1)
        # Determine column header: 분양가 or 비고
        price_header_m = re.search(r"<th[^>]*>(분양가|비고)</th>", html)
        price_col_name = price_header_m.group(1) if price_header_m else "비고"

        # Extract rows; handle rowspan (some rows lack the 3rd cell)
        last_notes = ""
        for tr_m in re.finditer(r"<tr>(.*?)</tr>", tbody, re.DOTALL):
            cells = [_clean(_strip_tags(c)) for c in
                     re.findall(r"<td[^>]*>(.*?)</td>", tr_m.group(1), re.DOTALL)]
            if not cells:
                continue
            h_type    = cells[0] if len(cells) > 0 else ""
            sup_count = cells[1] if len(cells) > 1 else ""
            # 3rd cell may be missing due to rowspan
            if len(cells) > 2:
                last_notes = cells[2]
            housing_types.append({
                "housing_type":   h_type,
                "exclusive_area": h_type,   # 주택형 label already encodes area
                "supply_count":   sup_count,
                price_col_name:   last_notes,
            })

    return {
        "house_manage_no":        house_manage_no,
        "pblanc_no":              pblanc_no,
        "house_name":             house_name,
        "supply_address":         supply_address,
        "total_supply_households": total_supply,
        "announce_date":          announce_date,
        "subscription_start":     sub_start,
        "subscription_end":       sub_end,
        "winner_announce_date":   winner_date,
        "contract_start":         contract_start,
        "contract_end":           contract_end,
        "contact_phone":          contact_phone,
        "move_in_month":          move_in_month,
        "housing_types":          housing_types,
        "detail_url":             DETAIL_URL,
        "detail_post_params":     {
            "houseManageNo": house_manage_no,
            "pblancNo":      pblanc_no,
        },
    }


def get_detail(house_manage_no: str, pblanc_no: str) -> Dict[str, Any]:
    """
    Fetch and parse the detail popup for one announcement.

    Args:
        house_manage_no: 주택관리번호 (from list row's data-hmno / house_manage_no field).
        pblanc_no:       공고번호     (from list row's data-pbno / pblanc_no field).

    Returns:
        Dict with per-housing-type breakdown and full schedule.

    Example:
        detail = get_detail("2026940271", "2026940271")
        for ht in detail["housing_types"]:
            print(ht["housing_type"], ht["supply_count"], ht.get("분양가", ht.get("비고", "")))
    """
    session = create_session()
    html = _fetch_detail_html(session, house_manage_no, pblanc_no)
    return _parse_detail_html(html, house_manage_no, pblanc_no)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch APT 무순위/잔여세대 announcements from 청약홈"
    )
    parser.add_argument(
        "--begin", metavar="YYYYMM",
        help="Start year-month (default: 60 days ago)"
    )
    parser.add_argument(
        "--end", metavar="YYYYMM",
        help="End year-month (default: 60 days ahead)"
    )
    parser.add_argument(
        "--region", default="",
        help="Region filter, e.g. 서울 (default: all)"
    )
    parser.add_argument(
        "--name", default="",
        help="House/developer name keyword (default: all)"
    )
    parser.add_argument(
        "--detail", action="store_true",
        help="Also fetch and print detail for the first announcement"
    )
    parser.add_argument(
        "--detail-id", metavar="NO",
        help="Fetch detail for a specific 주택관리번호 (requires --detail-pbno)"
    )
    parser.add_argument(
        "--detail-pbno", metavar="NO",
        help="공고번호 for --detail-id"
    )
    args = parser.parse_args()

    # Standalone detail fetch
    if args.detail_id and args.detail_pbno:
        detail = get_detail(args.detail_id, args.detail_pbno)
        print(json.dumps(detail, ensure_ascii=False, indent=2))
        return

    # Fetch list
    print("Fetching announcements...", file=sys.stderr)
    announcements = get_all_announcements(
        begin_pd=args.begin,
        end_pd=args.end,
        suply_area_code=args.region,
        house_nm=args.name,
    )
    print(f"Found {len(announcements)} announcements.", file=sys.stderr)

    if args.detail and announcements:
        first = announcements[0]
        print("Fetching detail for first item...", file=sys.stderr)
        detail = get_detail(first["house_manage_no"], first["pblanc_no"])
        output = {
            "announcements": announcements,
            "sample_detail": detail,
        }
        print(json.dumps(output, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(announcements, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
