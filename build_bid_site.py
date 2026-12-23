from datetime import datetime, timedelta, timezone
import os
import re
import time
from urllib.parse import unquote
import numpy as np
import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
import requests

# ==============================================================================
# [검색 조건 설정] 강원특별자치도 + 전기공사·전기안전관리·기계설비
# ==============================================================================
BID_SERVICE_KEY = os.environ.get("G2B_SERVICE_KEY", "").strip()
SCS_SERVICE_KEY = os.environ.get("G2B_SERVICE_KEY", "").strip()

TARGET_REGION = "강원"
KEYWORDS = ["전기공사", "전기안전관리", "기계설비"]
NEW_BID_DAYS = 14
OPENING_LOOKBACK_DAYS = 42  # 해외 서버 빠른 실행을 위해 42일(6주) 최적화
KST = timezone(timedelta(hours=9))
# ==============================================================================


def format_worksheet(ws):
  header_fill = PatternFill(
      start_color="1F4E78", end_color="1F4E78", fill_type="solid"
  )
  header_font = Font(color="FFFFFF", bold=True)
  headers = {}
  for col_idx in range(1, ws.max_column + 1):
    cell = ws.cell(row=1, column=col_idx)
    col_name = str(cell.value or "")
    headers[col_idx] = col_name
    if cell.value is not None:
      cell.fill = header_fill
      cell.font = header_font
      cell.alignment = Alignment(horizontal="center", vertical="center")

  for row_idx in range(2, ws.max_row + 1):
    for col_idx in range(1, ws.max_column + 1):
      cell = ws.cell(row=row_idx, column=col_idx)
      col_name = headers.get(col_idx, "")
      val = cell.value
      if isinstance(val, (int, float)) and not pd.isna(val):
        if any(k in col_name for k in ["금액", "가격", "A값", "투찰"]):
          cell.number_format = "#,##0"
          cell.alignment = Alignment(horizontal="right", vertical="center")
        elif any(k in col_name for k in ["사정율", "하한율", "확률", "비율"]):
          cell.number_format = "0.0000" if "사정율" in col_name else "0.00"
          cell.alignment = Alignment(horizontal="right", vertical="center")
        elif "건수" in col_name or "업체수" in col_name:
          cell.number_format = "#,##0"
          cell.alignment = Alignment(horizontal="right", vertical="center")

  for col_idx in range(1, ws.max_column + 1):
    max_len = 0
    col_letter = get_column_letter(col_idx)
    for row_idx in range(1, ws.max_row + 1):
      val = ws.cell(row=row_idx, column=col_idx).value
      if val is None:
        continue
      text = f"{val:,.0f}" if isinstance(val, (int, float)) else str(val)
      width = sum(2 if ord(ch) > 127 else 1 for ch in text)
      if width > max_len:
        max_len = width
    ws.column_dimensions[col_letter].width = min(max(max_len + 5, 12), 55)


class GitHubBidDashboard:

  def __init__(self, bid_key, scs_key):
    self.bid_key = unquote(bid_key).strip()
    self.scs_key = unquote(scs_key).strip()
    self.base_url_bid = (
        "https://data.go.kr"
    )
    self.base_url_scs = "https://data.go.kr"
    self.now = datetime.now(KST).replace(tzinfo=None)
    self.session = requests.Session()

  def _split_date_ranges(self, days):
    end_dt = self.now
    start_dt = end_dt - timedelta(days=days)
    ranges = []
    curr = start_dt
    while curr < end_dt:
      nxt = min(curr + timedelta(days=6), end_dt)
      ranges.append((curr.strftime("%Y%m%d0000"), nxt.strftime("%Y%m%d2359")))
      curr = nxt + timedelta(minutes=1)
    return ranges

  def _extract_items(self, data):
    resp = data.get("response") or data.get("응답") or {}
    header = resp.get("header") or resp.get("헤더") or {}
    code = str(header.get("resultCode", ""))
    if code and code != "00":
      return None, header.get("resultMsg", "오류")
    body = resp.get("body") or {}
    items = body.get("items") or body.get("항목") or []
    if isinstance(items, dict):
      items = items.get("item") or items.get("항목") or []
    if isinstance(items, dict):
      items = [items]
    total_count = int(body.get("totalCount", len(items)))
    return items, total_count

  def _request_api(self, url, service_key, params, max_pages=4):
    all_items = []
    page_no = 1
    while page_no <= max_pages:
      req_params = {
          "serviceKey": service_key,
          "pageNo": page_no,
          "numOfRows": 500,
          "type": "json",
          **params,
      }
      try:
        res = self.session.get(url, params=req_params, timeout=8)
        if res.status_code != 200:
          break
        data = res.json()
        items, info = self._extract_items(data)
        if items is None or not items:
          break
        all_items.extend(items)
        if len(all_items) >= info:
          break
        page_no += 1
        time.sleep(0.1)
      except Exception:
        break
    return all_items

  def _match_region(self, text):
    if not TARGET_REGION:
      return True
    if TARGET_REGION == "강원":
      return any(
          k in text
          for k in [
              "강원",
              "춘천",
              "원주",
              "강릉",
              "동해",
              "태백",
              "속초",
              "삼척",
              "홍천",
              "횡성",
              "영월",
              "평창",
              "정선",
              "철원",
              "화천",
              "양구",
              "인제",
              "고성",
              "양양",
          ]
      )
    return TARGET_REGION in text

  def _is_active_deadline(self, close_str):
    if not close_str:
      return True
    clean = re.sub(r"[^0-9]", "", str(close_str))
    try:
      if len(clean) >= 12:
        dt = datetime.strptime(clean[:12], "%Y%m%d%H%M")
      elif len(clean) >= 8:
        dt = datetime.strptime(clean[:8], "%Y%m%d").replace(hour=23, minute=59)
      else:
        return True
      return dt > self.now
    except Exception:
      return True

  def fetch_active_notices(self):
    print("[1단계] 강원도 신규 입찰공고(마감 전) 수집 중...", flush=True)
    ranges = self._split_date_ranges(NEW_BID_DAYS)

    region_map = {}
    for bgn_str, end_str in ranges:
      r_items = self._request_api(
          f"{self.base_url_bid}/getBidPblancListInfoPrtcptPsblRgn02",
          self.bid_key,
          {"inqryDiv": "1", "inqryBgnDt": bgn_str, "inqryEndDt": end_str},
          max_pages=4,
      )
      for r in r_items:
        bno = str(r.get("bidNtceNo") or r.get("입찰 번호") or "")
        rnm = str(r.get("prtcptPsblRgnNm") or r.get("IncntvRgnNm") or "")
        if bno and rnm:
          region_map.setdefault(bno, set()).add(rnm)

    endpoints = [
        (
            "공사",
            "getBidPblancListInfoCnstwk02",
            "getBidPblancListInfoCnstwkBsisAmount02",
        ),
        (
            "용역",
            "getBidPblancListInfoServc02",
            "getBidPblancListInfoServcBsisAmount02",
        ),
        (
            "물품",
            "getBidPblancListInfoThng02",
            "getBidPblancListInfoThngBsisAmount02",
        ),
    ]

    raw_list = []
    for biz_type, list_op, bsis_op in endpoints:
      for bgn_str, end_str in ranges:
        items = self._request_api(
            f"{self.base_url_bid}/{list_op}",
            self.bid_key,
            {"inqryDiv": "1", "inqryBgnDt": bgn_str, "inqryEndDt": end_str},
            max_pages=4,
        )
        for item in items:
          bno = str(item.get("bidNtceNo", ""))
          title = str(item.get("bidNtceNm", ""))
          inst = str(item.get("dminsttNm") or item.get("ntceInsttNm") or "")
          close_dt = str(item.get("bidClseDt", ""))

          if not any(kw in title for kw in KEYWORDS):
            continue
          if not self._is_active_deadline(close_dt):
            continue

          rgn_set = region_map.get(bno, set())
          rgn_str = (
              ", ".join(sorted(rgn_set))
              if rgn_set
              else str(item.get("cnstrtsiteRgnNm", ""))
          )
          if not self._match_region(f"{inst} {rgn_str} {title}"):
            continue

          raw_list.append((biz_type, bsis_op, item, rgn_str or "공고문참조"))

    seen = set()
    unique_list = []
    for entry in raw_list:
      bno = str(entry[2].get("bidNtceNo", ""))
      if bno and bno not in seen:
        seen.add(bno)
        unique_list.append(entry)

    notices = []
    for biz_type, bsis_op, item, rgn_str in unique_list[:30]:
      bno = str(item.get("bidNtceNo", ""))
      bsis_items = self._request_api(
          f"{self.base_url_bid}/{bsis_op}",
          self.bid_key,
          {"inqryDiv": "2", "bidNtceNo": bno},
          max_pages=1,
      )
      bsis_info = bsis_items[0] if bsis_items else {}

      base_amt = pd.to_numeric(
          bsis_info.get("bssamt")
          or item.get("bssamt")
          or item.get("presmptPrce"),
          errors="coerce",
      )
      presmpt = pd.to_numeric(item.get("presmptPrce"), errors="coerce")

      lower_rate = pd.to_numeric(item.get("sucsfbidLwltRate"), errors="coerce")
      if pd.isna(lower_rate) or lower_rate <= 0:
        mthd = str(item.get("sucsfbidMthdNm", ""))
        m = re.search(r"(\d{2}(?:\.\d+)?)", mthd)
        lower_rate = float(m.group(1)) if m else 88.0

      a_val = 0.0
      for k in [
          "sftyMngcst",
          "sftyChckMngcst",
          "rtrfundNon",
          "mrfnHealthInsrprm",
          "npnInsrprm",
          "odsnLngtrmrcprInsrprm",
      ]:
        v = pd.to_numeric(bsis_info.get(k), errors="coerce")
        if pd.notna(v) and v > 0:
          a_val += float(v)

      inst = str(item.get("dminsttNm") or item.get("ntceInsttNm") or "")
      rng_end = pd.to_numeric(
          bsis_info.get("rsrvtnPrceRngEndRate")
          or item.get("rsrvtnPrceRngEndRate"),
          errors="coerce",
      )
      if pd.notna(rng_end) and abs(rng_end) > 0:
        est_range = int(round(abs(float(rng_end))))
      else:
        est_range = (
            3
            if any(k in inst for k in ["시", "군", "구", "도", "교육청"])
            else 2
        )

      notices.append({
