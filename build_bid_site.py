import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote
import numpy as np
import pandas as pd
import requests
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

# ==============================================================================
# [검색 조건 설정] 강원특별자치도 + 전기공사·전기안전관리·기계설비
# ==============================================================================
BID_SERVICE_KEY = os.environ.get("G2B_SERVICE_KEY", "").strip()
SCS_SERVICE_KEY = os.environ.get("G2B_SERVICE_KEY", "").strip()

TARGET_REGION = "강원"
KEYWORDS = ["전기공사", "전기안전관리", "기계설비"]
NEW_BID_DAYS = 14
OPENING_LOOKBACK_DAYS = 120
KST = timezone(timedelta(hours=9))
# ==============================================================================


def format_worksheet(ws):
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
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
        self.base_url_bid = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService02"
        self.base_url_scs = "https://apis.data.go.kr/1230000/as/ScsbidInfoService"
        self.now = datetime.now(KST).replace(tzinfo=None)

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

    def _request_api(self, url, service_key, params, max_pages=10):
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
                res = requests.get(url, params=req_params, timeout=20)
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
                time.sleep(0.15)
            except Exception:
                break
        return all_items

    def _match_region(self, text):
        if not TARGET_REGION:
            return True
        if TARGET_REGION == "강원":
            return any(k in text for k in ["강원", "춘천", "원주", "강릉", "동해", "태백", "속초", "삼척", "홍천", "횡성", "영월", "평창", "정선", "철원", "화천", "양구", "인제", "고성", "양양"])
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
        print("[1단계] 강원도 신규 입찰공고(마감 전) 수집 중...")
        ranges = self._split_date_ranges(NEW_BID_DAYS)

        region_map = {}
        for bgn_str, end_str in ranges:
            r_items = self._request_api(
                f"{self.base_url_bid}/getBidPblancListInfoPrtcptPsblRgn02",
                self.bid_key,
                {"inqryDiv": "1", "inqryBgnDt": bgn_str, "inqryEndDt": end_str},
                max_pages=6,
            )
            for r in r_items:
                bno = str(r.get("bidNtceNo") or r.get("입찰 번호") or "")
                rnm = str(r.get("prtcptPsblRgnNm") or r.get("IncntvRgnNm") or "")
                if bno and rnm:
                    region_map.setdefault(bno, set()).add(rnm)

        endpoints = [
            ("공사", "getBidPblancListInfoCnstwk02", "getBidPblancListInfoCnstwkBsisAmount02"),
            ("용역", "getBidPblancListInfoServc02", "getBidPblancListInfoServcBsisAmount02"),
            ("물품", "getBidPblancListInfoThng02", "getBidPblancListInfoThngBsisAmount02"),
        ]

        raw_list = []
        for biz_type, list_op, bsis_op in endpoints:
            for bgn_str, end_str in ranges:
                items = self._request_api(
                    f"{self.base_url_bid}/{list_op}",
                    self.bid_key,
                    {"inqryDiv": "1", "inqryBgnDt": bgn_str, "inqryEndDt": end_str},
                    max_pages=6,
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
                    rgn_str = ", ".join(sorted(rgn_set)) if rgn_set else str(item.get("cnstrtsiteRgnNm", ""))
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
        for biz_type, bsis_op, item, rgn_str in unique_list:
            bno = str(item.get("bidNtceNo", ""))
            bsis_items = self._request_api(
                f"{self.base_url_bid}/{bsis_op}",
                self.bid_key,
                {"inqryDiv": "2", "bidNtceNo": bno},
                max_pages=1,
            )
            bsis_info = bsis_items[0] if bsis_items else {}

            base_amt = pd.to_numeric(
                bsis_info.get("bssamt") or item.get("bssamt") or item.get("presmptPrce"),
                errors="coerce",
            )
            presmpt = pd.to_numeric(item.get("presmptPrce"), errors="coerce")

            lower_rate = pd.to_numeric(item.get("sucsfbidLwltRate"), errors="coerce")
            if pd.isna(lower_rate) or lower_rate <= 0:
                mthd = str(item.get("sucsfbidMthdNm", ""))
                m = re.search(r"(\d{2}(?:\.\d+)?)", mthd)
                lower_rate = float(m.group(1)) if m else 88.0

            a_val = 0.0
            for k in ["sftyMngcst", "sftyChckMngcst", "rtrfundNon", "mrfnHealthInsrprm", "npnInsrprm", "odsnLngtrmrcprInsrprm"]:
                v = pd.to_numeric(bsis_info.get(k), errors="coerce")
                if pd.notna(v) and v > 0:
                    a_val += float(v)

            inst = str(item.get("dminsttNm") or item.get("ntceInsttNm") or "")
            rng_end = pd.to_numeric(
                bsis_info.get("rsrvtnPrceRngEndRate") or item.get("rsrvtnPrceRngEndRate"),
                errors="coerce",
            )
            if pd.notna(rng_end) and abs(rng_end) > 0:
                est_range = int(round(abs(float(rng_end))))
            else:
                est_range = 3 if any(k in inst for k in ["시", "군", "구", "도", "교육청"]) else 2

            notices.append({
                "업무구분": biz_type,
                "공고번호": bno,
                "입찰공고명": str(item.get("bidNtceNm", "")),
                "수요기관": inst,
                "참가가능지역": rgn_str,
                "예가범위": est_range,
                "기초금액": float(base_amt) if pd.notna(base_amt) else 0.0,
                "추정가격": float(presmpt) if pd.notna(presmpt) else 0.0,
                "낙찰하한율": float(lower_rate),
                "A값": a_val,
                "입찰마감일시": str(item.get("bidClseDt", "")),
                "개찰일시": str(item.get("opengDt", "")),
                "상세URL": str(item.get("bidNtceDtlUrl") or "https://www.g2b.go.kr"),
            })

        df_notices = pd.DataFrame(notices)
        if not df_notices.empty:
            df_notices = df_notices.sort_values(by="입찰마감일시", ascending=True).reset_index(drop=True)
        print(f"  -> 신규 공고 {len(df_notices)}건 수집 완료")
        return df_notices

    def fetch_opening_history(self):
        print(f"[2단계] 최근 {OPENING_LOOKBACK_DAYS}일간 개찰가(예정가격) 이력 수집 중...")
        ranges = self._split_date_ranges(OPENING_LOOKBACK_DAYS)
        endpoints = [
            ("공사", "getOpengResultListInfoCnstwk", "getOpengResultListInfoCnstwkPreparatoryPcDetail"),
            ("용역", "getOpengResultListInfoServc", "getOpengResultListInfoServcPreparatoryPcDetail"),
        ]

        candidates = []
        for bgn_str, end_str in ranges:
            for biz_type, list_op, detail_op in endpoints:
                items = self._request_api(
                    f"{self.base_url_scs}/{list_op}",
                    self.scs_key,
                    {"inqryDiv": "1", "inqryBgnDt": bgn_str, "inqryEndDt": end_str},
                    max_pages=5,
                )
                for item in items:
                    title = str(item.get("bidNtceNm", ""))
                    inst = str(item.get("dminsttNm", ""))
                    if not any(kw in title for kw in KEYWORDS):
                        continue
                    if not self._match_region(f"{inst} {title}"):
                        continue
                    prtcpt = pd.to_numeric(item.get("prtcptCnum"), errors="coerce")
                    if pd.notna(prtcpt) and prtcpt < 2:
                        continue
                    candidates.append((biz_type, detail_op, item))

        seen = set()
        unique_cands = []
        for biz_type, detail_op, item in candidates:
            bno = str(item.get("bidNtceNo", ""))
            if bno and bno not in seen:
                seen.add(bno)
                unique_cands.append((biz_type, detail_op, item))
        unique_cands.sort(key=lambda x: str(x[2].get("opengDt", "")), reverse=True)

        target_cands = unique_cands[:120]
        rows = []
        for biz_type, detail_op, item in target_cands:
            bno = str(item.get("bidNtceNo", ""))
            bsis_amt = pd.to_numeric(item.get("bssamt"), errors="coerce")
            pln_prc = pd.to_numeric(item.get("plnprc"), errors="coerce")

            if pd.isna(bsis_amt) or pd.isna(pln_prc) or bsis_amt <= 0 or pln_prc <= 0:
                details = self._request_api(
                    f"{self.base_url_scs}/{detail_op}",
                    self.scs_key,
                    {"inqryDiv": "1", "bidNtceNo": bno},
                    max_pages=1,
                )
                if details:
                    d0 = details[0]
                    bsis_amt = pd.to_numeric(d0.get("bssamt"), errors="coerce")
                    pln_prc = pd.to_numeric(d0.get("plnprc"), errors="coerce")

            if pd.notna(bsis_amt) and pd.notna(pln_prc) and bsis_amt > 0 and pln_prc > 0:
                rate = round((float(pln_prc) / float(bsis_amt)) * 100, 4)
                if 97.0 <= rate <= 103.0:
                    inst = str(item.get("dminsttNm", ""))
                    est_rng = 3 if any(k in inst for k in ["시", "군", "구", "도", "교육청"]) else 2
                    rows.append({
                        "업무구분": biz_type,
                        "공고번호": bno,
                        "개찰일시": str(item.get("opengDt", "")),
                        "입찰공고명": str(item.get("bidNtceNm", "")),
                        "수요기관": inst,
                        "추정예가범위": f"±{est_rng}%",
                        "기초금액": float(bsis_amt),
                        "개찰예정가격": float(pln_prc),
                        "사정율(%)": rate,
                        "참여업체수": int(pd.to_numeric(item.get("prtcptCnum"), errors="coerce") or 0),
                    })

        print(f"  -> 유효 개찰가 표본 {len(rows)}건 수집 완료")
        return pd.DataFrame(rows)

    def compute_top5_rates(self, df_open, est_range=None):
        if df_open.empty:
            return [
                (100.22, "기본 표준 중심값 (표본 부족 시 참고)"),
                (100.12, "기본 약강세 중심값"),
                (100.32, "기본 상단 공략값"),
                (99.88, "기본 약보합 하단값"),
                (100.05, "기본 평균 지지선"),
            ]

        sub = df_open.copy()
        if est_range in [2, 3]:
            low_b, high_b = 100.0 - est_range, 100.0 + est_range
            filtered = sub[(sub["사정율(%)"] >= low_b) & (sub["사정율(%)"] <= high_b)]
            if len(filtered) >= 5:
                sub = filtered

        rates = sub["사정율(%)"]
        bins = np.arange(97.0, 103.2, 0.2)
        labels = [f"{b:.2f}% ~ {b+0.2:.2f}%" for b in bins[:-1]]
        sub["구간"] = pd.cut(rates, bins=bins, labels=labels, right=False)
        vc = sub["구간"].value_counts()

        candidates = []
        for b_label in vc[vc > 0].head(3).index:
            med = float(sub[sub["구간"] == b_label]["사정율(%)"].median())
            candidates.append((round(med, 4), f"최다 밀집 구간({b_label}) 개찰가 중앙값"))

        recent_10 = sub.sort_values(by="개찰일시", ascending=False).head(10)["사정율(%)"]
        candidates.append((round(float(recent_10.median()), 4), f"최근 {len(recent_10)}건 개찰가 최신 추세 중앙값"))
        candidates.append((round(float(rates.mean()), 4), f"전체 개찰 표본({len(sub)}건) 평균 사정율"))

        result = []
        used = set()
        for r_val, reason in candidates:
            if r_val not in used:
                used.add(r_val)
                result.append((r_val, reason))
            if len(result) >= 5:
                break
        return result

    def build_site(self, df_notices, df_open, html_path="index.html", excel_path="latest_bid_report.xlsx"):
        top5_all = self.compute_top5_rates(df_open)
        top5_r2 = self.compute_top5_rates(df_open, est_range=2)
        top5_r3 = self.compute_top5_rates(df_open, est_range=3)

        bid_calc_rows = []
        if not df_notices.empty:
            for _, row in df_notices.iterrows():
                base_amt = float(row["기초금액"])
                lower_rate = float(row["낙찰하한율"])
                a_val = float(row["A값"])
                rng = int(row["예가범위"])
                rec_list = top5_r3 if rng == 3 else top5_r2

                calc_item = {
                    "업무구분": row["업무구분"],
                    "공고번호": row["공고번호"],
                    "입찰공고명": row["입찰공고명"],
                    "수요기관": row["수요기관"],
                    "참가가능지역": row["참가가능지역"],
                    "입찰마감일시": row["입찰마감일시"],
                    "예가범위": f"±{rng}%",
                    "기초금액": base_amt,
                    "낙찰하한율(%)": lower_rate,
                    "A값": a_val,
                    "상세URL": row["상세URL"],
                }
                for idx_r, (r_val, _) in enumerate(rec_list, 1):
                    if base_amt > 0:
                        est_open = base_amt * (r_val / 100.0)
                        bid_amt = int(np.ceil(((est_open - a_val) * (lower_rate / 100.0)) + a_val))
                    else:
                        bid_amt = 0
                    calc_item[f"{idx_r}순위_사정율(%)"] = r_val
                    calc_item[f"{idx_r}순위_투찰금액"] = bid_amt
                bid_calc_rows.append(calc_item)

        df_calc = pd.DataFrame(bid_calc_rows)

        if not df_open.empty:
            bins = np.arange(97.0, 103.2, 0.2)
            labels = [f"{b:.2f}~{b+0.2:.2f}%" for b in bins[:-1]]
            s_cut = pd.cut(df_open["사정율(%)"], bins=bins, labels=labels, right=False)
            dist_df = s_cut.value_counts().reindex(labels, fill_value=0).reset_index()
            dist_df.columns = ["사정율구간", "출현건수"]
            dist_df["출현확률(%)"] = round((dist_df["출현건수"] / len(df_open)) * 100, 2)
        else:
            dist_df = pd.DataFrame(columns=["사정율구간", "출현건수", "출현확률(%)"])

        # 엑셀 파일 저장 (웹페이지에서 다운로드 가능하도록 함께 생성)
        with pd.ExcelWriter(excel_path, engine="openpyxl") as writer:
            if not df_calc.empty:
                df_calc.drop(columns=["상세URL"], errors="ignore").to_excel(writer, sheet_name="오늘의_공고별_투찰금액", index=False)
            else:
                pd.DataFrame([{"안내": "현재 마감 전인 조건 일치 신규 공고가 없습니다."}]).to_excel(writer, sheet_name="오늘의_공고별_투찰금액", index=False)

            pd.DataFrame([{"순위": f"{i}순위", "추천 사정율(%)": r, "선정 근거": msg} for i, (r, msg) in enumerate(top5_all, 1)]).to_excel(
                writer, sheet_name="개찰가_추천사정율5선", index=False
            )
            if not dist_df.empty:
                dist_df[dist_df["출현건수"] > 0].sort_values(by="출현건수", ascending=False).to_excel(
                    writer, sheet_name="사정율_구간분포", index=False
                )
            if not df_open.empty:
                df_open.to_excel(writer, sheet_name="강원_개찰가_원본이력", index=False)

            for sname in writer.sheetnames:
                format_worksheet(writer.sheets[sname])

        update_time_str = self.now.strftime("%Y년 %m월 %d일 %H:%M (KST)")
        avg_rate_str = f"{df_open['사정율(%)'].mean():.4f}%" if not df_open.empty else "-"
        med_rate_str = f"{df_open['사정율(%)'].median():.4f}%" if not df_open.empty else "-"
        plus_ratio_str = f"{(df_open['사정율(%)'] >= 100.0).mean() * 100:.1f}%" if not df_open.empty else "-"

        notice_rows_html = ""
        if not df_calc.empty:
            for _, r in df_calc.iterrows():
                base_disp = f"{int(r['기초금액']):,}원" if r["기초금액"] > 0 else "<span class='badge-gray'>미공개(공고확인)</span>"
                b1 = f"{int(r['1순위_투찰금액']):,}원" if r["1순위_투찰금액"] > 0 else "-"
                b2 = f"{int(r['2순위_투찰금액']):,}원" if r["2순위_투찰금액"] > 0 else "-"
                b3 = f"{int(r['3순위_투찰금액']):,}원" if r["3순위_투찰금액"] > 0 else "-"
                notice_rows_html += f"""
                <tr>
                    <td><span class="badge-type">{r['업무구분']}</span></td>
                    <td><strong>{r['공고번호']}</strong></td>
                    <td class="text-left"><a href="{r['상세URL']}" target="_blank" class="bid-link">{r['입찰공고명']}</a></td>
                    <td>{r['수요기관']}</td>
                    <td>{r['참가가능지역']}</td>
                    <td class="deadline">{r['입찰마감일시']}</td>
                    <td class="text-right">{base_disp}</td>
                    <td>{r['낙찰하한율(%)']}% ({r['예가범위']})</td>
                    <td class="text-right highlight-1">{b1}<br><small>({r['1순위_사정율(%)']}%)</small></td>
                    <td class="text-right highlight-2">{b2}<br><small>({r['2순위_사정율(%)']}%)</small></td>
                    <td class="text-right">{b3}<br><small>({r['3순위_사정율(%)']}%)</small></td>
                </tr>
                """
        else:
            notice_rows_html = """
            <tr>
                <td colspan="11" style="padding: 32px; color: #64748b;">
                    현재 시점 기준 마감 전인 [강원특별자치도 · 전기공사/전기안전관리/기계설비] 신규 공고가 없습니다.
                </td>
            </tr>
            """

        open_rows_html = ""
        if not df_open.empty:
            for _, r in df_open.head(30).iterrows():
                rate_cls = "rate-plus" if r["사정율(%)"] >= 100.0 else "rate-minus"
                open_rows_html += f"""
                <tr>
                    <td>{r['개찰일시']}</td>
                    <td>{r['업무구분']}</td>
                    <td class="text-left">{r['입찰공고명']}</td>
                    <td>{r['수요기관']}</td>
                    <td class="text-right">{int(r['기초금액']):,}원</td>
                    <td class="text-right">{int(r['개찰예정가격']):,}원</td>
                    <td class="text-right {rate_cls}"><strong>{r['사정율(%)']:.4f}%</strong></td>
                    <td>{r['참여업체수']}개사</td>
                </tr>
                """

        active_dist = dist_df[(dist_df["출현건수"] > 0)].copy()
        chart_labels = active_dist["사정율구간"].tolist()
        chart_counts = active_dist["출현건수"].tolist()

        html_content = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>강원도 입찰 모닝 브리핑 (GitHub 자동갱신)</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; }}
    body {{ background-color: #f1f5f9; color: #1e293b; padding: 18px; }}
    .container {{ max-width: 1440px; margin: 0 auto; }}
    .header {{ background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%); color: #fff; padding: 24px 28px; border-radius: 14px; margin-bottom: 20px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 14px; box-shadow: 0 4px 12px rgba(15,23,42,0.12); }}
    .header h1 {{ font-size: 23px; font-weight: 700; margin-bottom: 6px; }}
    .header p {{ font-size: 13px; color: #cbd5e1; }}
    .header-actions {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
    .update-badge {{ background: rgba(255,255,255,0.15); padding: 8px 14px; border-radius: 999px; font-size: 12px; font-weight: 600; }}
    .btn-excel {{ background: #10b981; color: #fff; text-decoration: none; padding: 8px 16px; border-radius: 8px; font-size: 13px; font-weight: 700; transition: 0.2s; }}
    .btn-excel:hover {{ background: #059669; }}
    .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 14px; margin-bottom: 22px; }}
    .kpi-card {{ background: #fff; padding: 18px; border-radius: 12px; box-shadow: 0 2px 6px rgba(0,0,0,0.04); border-left: 5px solid #2563eb; }}
    .kpi-card.green {{ border-left-color: #059669; }}
    .kpi-card.amber {{ border-left-color: #d97706; }}
    .kpi-card.purple {{ border-left-color: #7c3aed; }}
    .kpi-title {{ font-size: 13px; color: #64748b; font-weight: 600; margin-bottom: 6px; }}
    .kpi-value {{ font-size: 22px; font-weight: 800; color: #0f172a; }}
    .kpi-sub {{ font-size: 12px; color: #94a3b8; margin-top: 4px; }}
    .section {{ background: #fff; border-radius: 12px; padding: 20px; margin-bottom: 22px; box-shadow: 0 2px 8px rgba(0,0,0,0.04); }}
    .section-header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; border-bottom: 2px solid #f1f5f9; padding-bottom: 10px; flex-wrap: wrap; gap: 8px; }}
    .section-title {{ font-size: 17px; font-weight: 700; color: #0f172a; }}
    .table-wrap {{ overflow-x: auto; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; text-align: center; }}
    th {{ background-color: #f8fafc; color: #334155; font-weight: 700; padding: 11px 9px; border-bottom: 2px solid #e2e8f0; white-space: nowrap; }}
    td {{ padding: 10px 9px; border-bottom: 1px solid #f1f5f9; vertical-align: middle; }}
    tr:hover {{ background-color: #f8fafc; }}
    .text-left {{ text-align: left; }}
    .text-right {{ text-align: right; font-variant-numeric: tabular-nums; }}
    .bid-link {{ color: #1d4ed8; text-decoration: none; font-weight: 600; }}
    .bid-link:hover {{ text-decoration: underline; }}
    .badge-type {{ background: #e0e7ff; color: #1e40af; padding: 3px 8px; border-radius: 6px; font-weight: 700; font-size: 11px; }}
    .badge-gray {{ background: #f1f5f9; color: #64748b; padding: 3px 8px; border-radius: 6px; font-size: 11px; }}
    .deadline {{ color: #dc2626; font-weight: 700; white-space: nowrap; }}
    .highlight-1 {{ background-color: #eff6ff; color: #1d4ed8; font-weight: 800; }}
    .highlight-2 {{ background-color: #f0fdf4; color: #15803d; font-weight: 700; }}
    .rate-plus {{ color: #dc2626; }}
    .rate-minus {{ color: #2563eb; }}
    .grid-2 {{ display: grid; grid-template-columns: 1.4fr 1fr; gap: 18px; margin-bottom: 22px; }}
    @media (max-width: 1024px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}
    .rec-item {{ display: flex; justify-content: space-between; align-items: center; padding: 11px 12px; border-bottom: 1px solid #f1f5f9; }}
    .rec-rank {{ font-weight: 800; color: #1e3a8a; width: 55px; }}
    .rec-rate {{ font-size: 15px; font-weight: 800; color: #0f172a; width: 95px; }}
    .rec-reason {{ font-size: 12px; color: #64748b; flex: 1; text-align: right; }}
</style>
</head>
<body>
<div class="container">
    <div class="header">
        <div>
            <h1>강원도 입찰 모닝 브리핑 홈페이지</h1>
            <p>검색 조건: <strong>강원특별자치도</strong> | 종목: <strong>{', '.join(KEYWORDS)}</strong> | 기준: <strong>개찰예정가격(복수예비가)</strong></p>
        </div>
        <div class="header-actions">
            <span class="update-badge">자동 갱신: {update_time_str}</span>
            <a href="./{excel_path}" download class="btn-excel">📥 엑셀 리포트 다운로드</a>
        </div>
    </div>

    <div class="kpi-grid">
        <div class="kpi-card">
            <div class="kpi-title">투찰 가능 신규 공고 (마감 전)</div>
            <div class="kpi-value">{len(df_calc)}건</div>
            <div class="kpi-sub">최근 {NEW_BID_DAYS}일 등록 · 마감 경과 자동 제외</div>
        </div>
        <div class="kpi-card green">
            <div class="kpi-title">1순위 추천 사정율 (개찰가 기준)</div>
            <div class="kpi-value">{top5_all[0][0]:.4f}%</div>
            <div class="kpi-sub">{top5_all[0][1]}</div>
        </div>
        <div class="kpi-card amber">
            <div class="kpi-title">강원 동일업종 평균 / 중앙 사정율</div>
            <div class="kpi-value">{avg_rate_str}</div>
            <div class="kpi-sub">중앙값: {med_rate_str} (표본 {len(df_open)}건)</div>
        </div>
        <div class="kpi-card purple">
            <div class="kpi-title">100% 이상(+) 예가 출현 비율</div>
            <div class="kpi-value">{plus_ratio_str}</div>
            <div class="kpi-sub">최근 {OPENING_LOOKBACK_DAYS}일 개찰예정가격 분석</div>
        </div>
    </div>

    <div class="section">
        <div class="section-header">
            <div class="section-title">📋 오늘의 강원도 입찰공고 및 1~3순위 추천 투찰금액 (마감임박순)</div>
            <span style="font-size:12px; color:#64748b;">※ 예가범위(±2% / ±3%) 및 공고별 기초금액·낙찰하한율·A값 자동 반영</span>
        </div>
        <div class="table-wrap">
            <table>
                <thead>
                    <tr>
                        <th>구분</th>
                        <th>공고번호</th>
                        <th>입찰공고명 (클릭 시 이동)</th>
                        <th>수요기관</th>
                        <th>참가지역</th>
                        <th>입찰마감일시</th>
                        <th>기초금액</th>
                        <th>하한율(범위)</th>
                        <th>1순위 추천투찰가</th>
                        <th>2순위 추천투찰가</th>
                        <th>3순위 추천투찰가</th>
                    </tr>
                </thead>
                <tbody>
                    {notice_rows_html}
                </tbody>
            </table>
        </div>
    </div>

    <div class="grid-2">
        <div class="section" style="margin-bottom:0;">
            <div class="section-header">
                <div class="section-title">📊 강원도 개찰예정가격 사정율 구간 분포 (0.2% 단위)</div>
            </div>
            <canvas id="rateChart" height="140"></canvas>
        </div>
        <div class="section" style="margin-bottom:0;">
            <div class="section-header">
                <div class="section-title">🎯 개찰가 기준 추천 사정율 TOP 5</div>
            </div>
            <div>
                {''.join([f'<div class="rec-item"><span class="rec-rank">{i}순위</span><span class="rec-rate">{r:.4f}%</span><span class="rec-reason">{msg}</span></div>' for i, (r, msg) in enumerate(top5_all, 1)])}
            </div>
        </div>
    </div>

    <div class="section">
        <div class="section-header">
            <div class="section-title">🕒 최근 강원도 동일업종 개찰결과 이력 (최신 30건 · 개찰가 기준)</div>
        </div>
        <div class="table-wrap">
            <table>
                <thead>
                    <tr>
                        <th>개찰일시</th>
                        <th>구분</th>
                        <th>입찰공고명</th>
                        <th>수요기관</th>
                        <th>기초금액</th>
                        <th>개찰예정가격</th>
                        <th>사정율(%)</th>
                        <th>참여업체</th>
                    </tr>
                </thead>
                <tbody>
                    {open_rows_html if open_rows_html else '<tr><td colspan="8" style="padding:24px; color:#64748b;">수집된 개찰 이력이 없습니다.</td></tr>'}
                </tbody>
            </table>
        </div>
    </div>
</div>

<script>
const ctx = document.getElementById('rateChart').getContext('2d');
new Chart(ctx, {{
    type: 'bar',
    data: {{
        labels: {chart_labels},
        datasets: [{{
            label: '개찰 출현 건수',
            data: {chart_counts},
            backgroundColor: 'rgba(37, 99, 235, 0.75)',
            borderColor: 'rgba(29, 78, 216, 1)',
            borderWidth: 1,
            borderRadius: 4
        }}]
    }},
    options: {{
        responsive: true,
        plugins: {{ legend: {{ display: false }} }},
        scales: {{
            y: {{ beginAtZero: true, ticks: {{ stepSize: 1 }} }},
            x: {{ ticks: {{ maxRotation: 45, minRotation: 45, font: {{ size: 11 }} }} }}
        }}
    }}
}});
</script>
</body>
</html>
"""

        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html_content)
        print("[완료] index.html 및 latest_bid_report.xlsx 생성 완료")


def main():
    if not BID_SERVICE_KEY:
        raise ValueError("GitHub Secrets에 G2B_SERVICE_KEY가 설정되지 않았습니다.")
    dashboard = GitHubBidDashboard(BID_SERVICE_KEY, SCS_SERVICE_KEY)
    df_notices = dashboard.fetch_active_notices()
    df_open = dashboard.fetch_opening_history()
    dashboard.build_site(df_notices, df_open)


if __name__ == "__main__":
    main()
