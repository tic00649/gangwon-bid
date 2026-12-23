from datetime import datetime, timedelta, timezone
import os
import re
import time
from urllib.parse import unquote
import numpy as np
import pandas as pd
import requests

KEY = unquote(os.environ.get("G2B_SERVICE_KEY", "")).strip()
REGION = "강원"
KEYWORDS = ["전기공사", "전기안전관리", "기계설비"]
KST = timezone(timedelta(hours=9))
NOW = datetime.now(KST).replace(tzinfo=None)
SESSION = requests.Session()


def get_ranges(days):
  res = []
  cur = NOW - timedelta(days=days)
  while cur < NOW:
    nxt = min(cur + timedelta(days=6), NOW)
    res.append((cur.strftime("%Y%m%d0000"), nxt.strftime("%Y%m%d2359")))
    cur = nxt + timedelta(minutes=1)
  return res


def call_api(url, params, max_pages=3):
  out = []
  for p in range(1, max_pages + 1):
    q = {
        "serviceKey": KEY,
        "pageNo": p,
        "numOfRows": 500,
        "type": "json",
        **params,
    }
    try:
      r = SESSION.get(url, params=q, timeout=8)
      if r.status_code != 200:
        break
      d = r.json()
      resp = d.get("response") or d.get("응답") or {}
      hdr = resp.get("header") or resp.get("헤더") or {}
      if str(hdr.get("resultCode", "")) not in ["", "00"]:
        break
      body = resp.get("body") or {}
      items = body.get("items") or body.get("항목") or []
      if isinstance(items, dict):
        items = items.get("item") or items.get("항목") or []
      if isinstance(items, dict):
        items = [items]
      if not items:
        break
      out.extend(items)
      if len(out) >= int(body.get("totalCount", len(items))):
        break
      time.sleep(0.1)
    except Exception:
      break
  return out


def is_gangwon(txt):
  cities = [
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
  return any(c in txt for c in cities)


def is_open_deadline(dt_str):
  c = re.sub(r"[^0-9]", "", str(dt_str or ""))
  try:
    if len(c) >= 12:
      return datetime.strptime(c[:12], "%Y%m%d%H%M") > NOW
    if len(c) >= 8:
      return (
          datetime.strptime(c[:8], "%Y%m%d").replace(hour=23, minute=59) > NOW
      )
  except Exception:
    pass
  return True


def fetch_notices():
  base = "https://data.go.kr"
  ranges = get_ranges(14)
  rgn_map = {}
  for s, e in ranges:
    for r in call_api(
        f"{base}/getBidPblancListInfoPrtcptPsblRgn02",
        {"inqryDiv": "1", "inqryBgnDt": s, "inqryEndDt": e},
        3,
    ):
      bno = str(r.get("bidNtceNo") or r.get("입찰 번호") or "")
      rnm = str(r.get("prtcptPsblRgnNm") or r.get("IncntvRgnNm") or "")
      if bno and rnm:
        rgn_map.setdefault(bno, set()).add(rnm)

  ops = [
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
  raw = []
  seen = set()
  for btype, lop, bop in ops:
    for s, e in ranges:
      for it in call_api(
          f"{base}/{lop}",
          {"inqryDiv": "1", "inqryBgnDt": s, "inqryEndDt": e},
          3,
      ):
        bno = str(it.get("bidNtceNo", ""))
        title = str(it.get("bidNtceNm", ""))
        inst = str(it.get("dminsttNm") or it.get("ntceInsttNm") or "")
        if not bno or bno in seen or not any(k in title for k in KEYWORDS):
          continue
        if not is_open_deadline(it.get("bidClseDt")):
          continue
        r_str = ", ".join(sorted(rgn_map.get(bno, set()))) or str(
            it.get("cnstrtsiteRgnNm", "")
        )
        if not is_gangwon(f"{inst} {r_str} {title}"):
          continue
        seen.add(bno)
        raw.append((btype, bop, it, r_str or "공고문참조"))

  rows = []
  for btype, bop, it, r_str in raw[:25]:
    bno = str(it.get("bidNtceNo", ""))
    binfo = call_api(
        f"{base}/{bop}", {"inqryDiv": "2", "bidNtceNo": bno}, 1
    )
    bi = binfo[0] if binfo else {}
    amt = pd.to_numeric(
        bi.get("bssamt") or it.get("bssamt") or it.get("presmptPrce"),
        errors="coerce",
    )
    lrate = pd.to_numeric(it.get("sucsfbidLwltRate"), errors="coerce")
    if pd.isna(lrate) or lrate <= 0:
      m = re.search(r"(\d{2}(?:\.\d+)?)", str(it.get("sucsfbidMthdNm", "")))
      lrate = float(m.group(1)) if m else 88.0
    aval = sum(
        float(pd.to_numeric(bi.get(k), errors="coerce") or 0)
        for k in [
            "sftyMngcst",
            "sftyChckMngcst",
            "rtrfundNon",
            "mrfnHealthInsrprm",
            "npnInsrprm",
            "odsnLngtrmrcprInsrprm",
        ]
    )
    inst = str(it.get("dminsttNm") or it.get("ntceInsttNm") or "")
    rng = (
        3 if any(k in inst for k in ["시", "군", "구", "도", "교육청"]) else 2
    )
    rows.append({
        "업무구분": btype,
        "공고번호": bno,
        "입찰공고명": str(it.get("bidNtceNm", "")),
        "수요기관": inst,
        "참가가능지역": r_str,
        "예가범위": rng,
        "기초금액": float(amt) if pd.notna(amt) else 0.0,
        "낙찰하한율": float(lrate),
        "A값": aval,
        "입찰마감일시": str(it.get("bidClseDt", "")),
        "상세URL": str(it.get("bidNtceDtlUrl") or "https://g2b.go.kr"),
    })
  df = pd.DataFrame(rows)
  return (
      df.sort_values("입찰마감일시").reset_index(drop=True)
      if not df.empty
      else df
  )


def fetch_openings():
  base = "https://data.go.kr"
  ranges = get_ranges(42)
  ops = [
      (
          "공사",
          "getOpengResultListInfoCnstwk",
          "getOpengResultListInfoCnstwkPreparatoryPcDetail",
      ),
      (
          "용역",
          "getOpengResultListInfoServc",
          "getOpengResultListInfoServcPreparatoryPcDetail",
      ),
  ]
  cands = []
  seen = set()
  for s, e in ranges:
    for btype, lop, dop in ops:
      for it in call_api(
          f"{base}/{lop}",
          {"inqryDiv": "1", "inqryBgnDt": s, "inqryEndDt": e},
          2,
      ):
        bno = str(it.get("bidNtceNo", ""))
        title = str(it.get("bidNtceNm", ""))
        inst = str(it.get("dminsttNm", ""))
        if not bno or bno in seen or not any(k in title for k in KEYWORDS):
          continue
        if not is_gangwon(f"{inst} {title}"):
          continue
        seen.add(bno)
        cands.append((btype, dop, it))

  cands.sort(key=lambda x: str(x[2].get("opengDt", "")), reverse=True)
  rows = []
  for btype, dop, it in cands[:35]:
    bno = str(it.get("bidNtceNo", ""))
    b_amt = pd.to_numeric(it.get("bssamt"), errors="coerce")
    p_prc = pd.to_numeric(it.get("plnprc"), errors="coerce")
    if pd.isna(b_amt) or pd.isna(p_prc) or b_amt <= 0 or p_prc <= 0:
      det = call_api(f"{base}/{dop}", {"inqryDiv": "1", "bidNtceNo": bno}, 1)
      if det:
        b_amt = pd.to_numeric(det[0].get("bssamt"), errors="coerce")
        p_prc = pd.to_numeric(det[0].get("plnprc"), errors="coerce")
    if pd.notna(b_amt) and pd.notna(p_prc) and b_amt > 0 and p_prc > 0:
      rate = round((float(p_prc) / float(b_amt)) * 100, 4)
      if 97.0 <= rate <= 103.0:
        rows.append({
            "개찰일시": str(it.get("opengDt", "")),
            "업무구분": btype,
            "입찰공고명": str(it.get("bidNtceNm", "")),
            "수요기관": str(it.get("dminsttNm", "")),
            "기초금액": float(b_amt),
            "개찰예정가격": float(p_prc),
            "사정율": rate,
        })
  return pd.DataFrame(rows)


def top5_rates(df, rng=None):
  if df.empty:
    return [
        (100.22, "표준 중심"),
        (100.12, "약강세"),
        (100.32, "상단 공략"),
        (99.88, "하단 방어"),
        (100.05, "평균 지지"),
    ]
  sub = df.copy()
  if rng in:
    f = sub[
        (sub["사정율"] >= 100.0 - rng) & (sub["사정율"] <= 100.0 + rng)
    ]
    if len(f) >= 5:
      sub = f
  bins = np.arange(97.0, 103.2, 0.2)
  labels = [f"{b:.2f}~{b+0.2:.2f}%" for b in bins[:-1]]
  sub["bin"] = pd.cut(sub["사정율"], bins=bins, labels=labels, right=False)
  vc = sub["bin"].value_counts()
  cands = [
      (
          round(float(sub[sub["bin"] == b]["사정율"].median()), 4),
          f"최다밀집({b})",
      )
      for b in vc[vc > 0].head(3).index
  ]
  cands.append(
      (round(float(sub.head(10)["사정율"].median()), 4), "최근10건 추세")
  )
  cands.append((round(float(sub["사정율"].mean()), 4), "전체 평균"))
  out, used = [], set()
  for r, m in cands:
    if r not in used:
      used.add(r)
      out.append((r, m))
    if len(out) >= 5:
      break
  return out


def main():
  if not KEY:
    raise RuntimeError("G2B_SERVICE_KEY missing")
  df_n = fetch_notices()
  df_o = fetch_openings()
  t_all = top5_rates(df_o)
  t_r2 = top5_rates(df_o, 2)
  t_r3 = top5_rates(df_o, 3)

  calc_rows = []
  for _, r in df_n.iterrows():
    rec = t_r3 if r["예가범위"] == 3 else t_r2
    item = {
        "구분": r["업무구분"],
        "공고번호": r["공고번호"],
        "공고명": r["입찰공고명"],
        "수요기관": r["수요기관"],
        "지역": r["참가가능지역"],
        "마감일시": r["입찰마감일시"],
        "기초금액": r["기초금액"],
        "하한율": r["낙찰하한율"],
        "URL": r["상세URL"],
    }
    for i, (rv, _) in enumerate(rec, 1):
      bid = (
          int(
              np.ceil(
                  ((r["기초금액"] * rv / 100.0 - r["A값"]) * r["낙찰하한율"] / 100.0)
                  + r["A값"]
              )
          )
          if r["기초금액"] > 0
          else 0
      )
      item[f"{i}순위사정율"] = rv
      item[f"{i}순위투찰가"] = bid
    calc_rows.append(item)
  df_c = pd.DataFrame(calc_rows)

  with pd.ExcelWriter("latest_bid_report.xlsx", engine="openpyxl") as w:
    (
        df_c.drop(columns=["URL"], errors="ignore")
        if not df_c.empty
        else pd.DataFrame([{"안내": "마감 전 신규 공고 없음"}])
    ).to_excel(w, sheet_name="오늘의_입찰공고", index=False)
    pd.DataFrame(
        [{"순위": f"{i}순위", "사정율(%)": r, "근거": m} for i, (r, m) in enumerate(t_all, 1)
