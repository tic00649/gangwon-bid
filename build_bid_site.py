import sys, os, re, json, time, requests, numpy as np, pandas as pd
import xml.etree.ElementTree as ET
from html import unescape, escape
from datetime import datetime, timedelta, timezone
from statistics import median
from urllib.parse import unquote, urlencode
from openpyxl import load_workbook

import logging
import bid_collect
logging.getLogger('pypdf').setLevel(logging.ERROR)

KEY = unquote(os.environ.get('G2B_SERVICE_KEY', '')).strip()
KW_MAP = {
    '공사': ('전기공사', '기계설비공사'),
    '용역': ('전기안전관리대행',),
    '물품': ('자동제어', '계측제어', '계장', '계측'),
    '국방': ('전기공사', '기계설비공사', '전기안전관리대행', '자동제어', '계측제어')
}
KEYWORDS = tuple(set(sum(KW_MAP.values(), ())))
REGISTRATION_SEARCH_ALIASES = {
    '전기공사업': ('전기공사업',),
    '기계설비공사업': ('기계설비공사업', '기계설비가스공사업', '기계가스설비공사업'),
}
RELATED_SEARCH_TERMS = ('전기안전관리대행', '전기안전관리', '자동제어', '계장', '계측')
NOTICE_BID_DEADLINE = '202612281000'
SEOUL_JV_NOTICE_ID = 'R26BK01915517'
NOTICE_PDF_REVIEWS = {
    SEOUL_JV_NOTICE_ID: {
        'status': 'verified',
        'title': '서남센터 건조시설(대기배출시설) 개선 사업 배관 공사',
        'institution': '서울물재생시설공단',
        'bid_deadline': NOTICE_BID_DEADLINE,
        'agreement_deadline': '202612271800',
        'region_rule': '공동이행 필수: 서울 본점 업체 1개사 이상, 서울 업체 지분 49% 이상',
        'registration_rule': '전문건설업 기계설비·가스공사업(주력분야: 기계설비공사) 또는 종합건설업 산업·환경설비공사업. 후자는 관련 전문건설업 등록기준을 충족·유지해야 함.',
        'profile_note': '보유하신 기계설비공사업은 요건과 관련될 수 있으나, 등록증상 업종·주력분야 확인 전에는 충족을 확정할 수 없습니다. 전기안전관리대행·자동제어·계장·계측 검색어 일치는 이 등록요건을 대체하지 않습니다.',
    },
}
NOW = datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)
SES = requests.Session()
URL_B = 'https://' + 'apis.data.go.kr/1230000/ad/BidPublicInfoService02'
URL_S = 'https://' + 'apis.data.go.kr/1230000/as/ScsbidInfoService'
URL_D = 'https://' + 'apis.data.go.kr/1690000/BidPblancInfoService'
OPENING_ENDPOINTS = {
    '공사': ('Cnstwk', 'getOpengResultListInfoCnstwkPreparPcDetail'),
    '용역': ('Servc', 'getOpengResultListInfoServcPreparPcDetail'),
    '물품': ('Thng', 'getOpengResultListInfoThngPreparPcDetail'),
}
DEFAULT_RECOMMENDATION_RATE = 99.4607
D2B_HOME = 'https://' + 'www.d2b.go.kr'
G2B_HOME = 'https://' + 'www.g2b.go.kr'

FAILED = set()
DIAG = dict()
BLOCKED_OPS = set()
API_BLOCKED = False
DEADLINE = None


def get_ranges(days):
    res, cur = list(), NOW - timedelta(days=days)
    while cur < NOW:
        nxt = min(cur + timedelta(days=6), NOW)
        res.append((cur.strftime('%Y%m%d0000'), nxt.strftime('%Y%m%d2359')))
        cur = nxt + timedelta(minutes=1)
    return res


def diag(name, count=0, note=''):
    d = DIAG.setdefault(name, {'항목': name, '건수': 0, '오류': ''})
    d['건수'] += count
    if note and not d['오류']:
        d['오류'] = note.replace(KEY or ' ', '***')[:200]


def call_api(url, params, max_pages=10):
    global API_BLOCKED
    op = url.split('/')[-1]
    if API_BLOCKED or op in BLOCKED_OPS:
        return []
    out = list()
    for p in range(1, max_pages + 1):
        succeeded = False
        last_error = ''
        stop_paging = False
        for attempt in range(1, 3):
            if DEADLINE and time.time() > DEADLINE:
                FAILED.add(op)
                return out
            try:
                r = SES.get(
                    url,
                    params={'serviceKey': KEY, 'pageNo': p, 'numOfRows': 500, 'type': 'json', **params},
                    timeout=20,
                )
                if r.status_code != 200:
                    last_error = f'HTTP {r.status_code}'
                    print('HTTP error', op, r.status_code, f'(시도 {attempt}/2)', flush=True)
                    if r.status_code == 429:
                        if attempt < 2:
                            time.sleep(5)
                            continue
                        BLOCKED_OPS.add(op)
                        diag(op, 0, 'HTTP 429: 요청 제한(해당 API 건너뜀)')
                        FAILED.add(op)
                        return out
                    if attempt < 2:
                        time.sleep(attempt * 2)
                        continue
                    diag(op, 0, f'HTTP {r.status_code} {r.text[:120]}')
                    FAILED.add(op)
                    break
                try:
                    resp = r.json().get('response') or {}
                except ValueError:
                    last_error = 'JSON 아님'
                    if attempt < 2:
                        time.sleep(attempt * 2)
                        continue
                    diag(op, 0, 'JSON 아님: ' + r.text[:150])
                    FAILED.add(op)
                    break
                if not resp:
                    last_error = '예상 밖 응답'
                    diag(op, 0, '예상 밖 응답: ' + r.text[:150])
                    FAILED.add(op)
                    break
                if str((resp.get('header') or {}).get('resultCode', '')) not in ('', '00'):
                    last_error = 'API 오류'
                    diag(op, 0, f"API {resp.get('header')}")
                    FAILED.add(op)
                    break
                succeeded = True
                body = resp.get('body') or {}
                items = body.get('items') or list()
                if isinstance(items, dict):
                    items = items.get('item') or [items]
                if isinstance(items, dict):
                    items = [items]
                if not items:
                    stop_paging = True
                    break
                out.extend(items)
                diag(op, len(items))
                total = int(body.get('totalCount', len(items)))
                stop_paging = len(out) >= total
                if p == max_pages and not stop_paging:
                    print('Truncated', op, total, flush=True)
                    FAILED.add(op)
                time.sleep(0.3)
                break
            except Exception as ex:
                last_error = type(ex).__name__
                if attempt < 2:
                    print('API retry', op, attempt, last_error, flush=True)
                    time.sleep(attempt * 2)
                    continue
                print('API fail', op, last_error, flush=True)
                diag(op, 0, last_error)
                FAILED.add(op)
        if stop_paging or (not succeeded and last_error):
            break
    diag(op)
    return out


def title_match(title, bt):
    t = re.sub(r'[\W_]+', '', title)
    if bt in ('용역', '국방') and '전기안전관리' in t:
        return True
    return any(k in t for k in KW_MAP.get(bt, KEYWORDS))


def is_sidam(item):
    keys = ('bidNtceNm', 'bidMethdNm', 'cntrctCnclsMthdNm', 'sucsfbidMthdNm', 'cntrwkNm', 'bidNm', 'pblancNm', 'reprsntPrdlstNm', 'bidStle', 'cntrctMth', 'bidMth')
    return any('시담' in str(item.get(k) or '') for k in keys)


def is_failed_notice(item):
    status = str(item.get('bidNtceSttusNm') or '') + str(item.get('ntceKindNm') or '')
    return any(word in status for word in ('취소', '유찰'))


def work_match(title, bt, lic):
    title_text = re.sub(r'[\W_]+', '', str(title)).lower()
    lic_text = re.sub(r'[\W_]+', '', ' '.join(lic or ())).lower()
    has_registration = any(
        alias in lic_text
        for aliases in REGISTRATION_SEARCH_ALIASES.values()
        for alias in aliases
    )
    has_related_term = any(
        re.sub(r'[\W_]+', '', term).lower() in title_text + lic_text
        for term in RELATED_SEARCH_TERMS
    )
    return title_match(title, bt) or has_registration or has_related_term


def is_open(dt_str):
    c = re.sub(r'[^0-9]', '', str(dt_str or ''))
    try:
        if len(c) >= 12:
            return datetime.strptime(c[:12], '%Y%m%d%H%M') > NOW
        if len(c) >= 8:
            return datetime.strptime(c[:8], '%Y%m%d').replace(hour=23, minute=59) > NOW
    except ValueError:
        return False
    return False


def within_one_week(dt_str, days=7):
    digits = re.sub(r'\D', '', str(dt_str or ''))
    try:
        if len(digits) >= 12:
            dt = datetime.strptime(digits[:12], '%Y%m%d%H%M')
        elif len(digits) >= 8:
            dt = datetime.strptime(digits[:8], '%Y%m%d').replace(hour=23, minute=59)
        else:
            return False
    except ValueError:
        return False
    return NOW <= dt <= (NOW + timedelta(days=days))


def fetch_notices():
    full_refresh = os.environ.get('FULL_REFRESH', '').lower() in ('1', 'true', 'yes')
    try:
        df = bid_collect.collect(sys.modules[__name__], full_refresh=full_refresh)
    except TypeError:
        df = bid_collect.collect(sys.modules[__name__])
    if df is not None and not df.empty and '공고번호' in df:
        df = df.drop_duplicates(subset=['공고번호'], keep='first').reset_index(drop=True)
    return df


def fmt_num(v):
    try:
        n = float(v)
        return f'{int(round(n)):,}' if np.isfinite(n) else '0'
    except Exception:
        return '0'


def deadline_sort_key(value):
    digits = re.sub(r'\D', '', str(value or ''))
    if len(digits) >= 14:
        return digits[:14]
    if len(digits) >= 12:
        return digits[:12] + '00'
    if len(digits) >= 8:
        return digits[:8] + '235959'
    return '99999999999999'


def load_report_data(path='latest_bid_report.xlsx'):
    if not os.path.exists(path):
        return {}, []
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        recommendations, results = {}, []
        if '오늘의_입찰공고' in workbook.sheetnames:
            bid_sheet = workbook['오늘의_입찰공고']
            bid_rows = bid_sheet.iter_rows(values_only=True)
            bid_headers = next(bid_rows, None) or ()
            bid_index = {name: i for i, name in enumerate(bid_headers)}
            for row in bid_rows:
                bno = str(row[bid_index['공고번호']] or '') if '공고번호' in bid_index else ''
                if bno:
                    recommendations[bno] = {
                        'rate': row[bid_index['1순위사정율']] if '1순위사정율' in bid_index else None,
                        'amount': row[bid_index['1순위투찰가']] if '1순위투찰가' in bid_index else None,
                    }
        if '강원_개찰가이력' in workbook.sheetnames:
            result_sheet = workbook['강원_개찰가이력']
            result_rows = result_sheet.iter_rows(values_only=True)
            result_headers = next(result_rows, None) or ()
            results = [dict(zip(result_headers, row)) for row in result_rows]
        return recommendations, results
    finally:
        workbook.close()


def parse_opening_datetime(value):
    text = str(value if value is not None else '').strip()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y%m%d%H%M%S', '%Y%m%d%H%M'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def parse_api_number(value):
    try:
        text = str(value if value is not None else '').replace(',', '').replace('%', '').strip()
        if text.lower() in ('', 'nan', 'none', '<na>'):
            return None
        number = float(text)
        return number if np.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def result_proximity(item):
    try:
        actual_rate = float(item.get('사정율'))
    except (TypeError, ValueError):
        return '-'
    match = re.search(r'\((\d+(?:\.\d+)?)%\)', str(item.get('추천내역') or ''))
    if not np.isfinite(actual_rate) or not match:
        return '-'
    recommended_rate = float(match.group(1))
    if recommended_rate == 0:
        return '-'
    difference = abs(actual_rate - recommended_rate)
    proximity = max(0.0, (1 - difference / abs(recommended_rate)) * 100)
    return f'{proximity:.4f}% ({difference:.4f}%p 차이)'


def render_opening_results(results):
    results = list(results or [])
    recommended_results = [
        item for item in results
        if str(item.get('추천내역') or '').strip() not in ('', '-')
    ]
    hit_results = [
        item for item in recommended_results
        if '적중' in str(item.get('적중결과') or '')
    ]
    first_rank_hits = [
        item for item in recommended_results
        if '1순위' in str(item.get('적중결과') or '') and '적중' in str(item.get('적중결과') or '')
    ]
    near_hits = [
        item for item in recommended_results
        if '근접' in str(item.get('적중결과') or '')
    ]
    headers = ('개찰일시', '구분', '공고명', '수요기관', '기초금액', '개찰예정가격', '실제 사정율', '추천 내역', '근접도', '1순위 적중')
    if recommended_results:
        hit_rate = len(hit_results) / len(recommended_results) * 100
        first_rank_rate = len(first_rank_hits) / len(recommended_results) * 100
        summary = (
            '<div class="recommendation-summary">'
            f'<strong>개찰 완료 추천 {len(recommended_results)}건 · 추천 적중 {len(hit_results)}건 ({hit_rate:.1f}%)</strong>'
            f'<small>1순위 적중 {len(first_rank_hits)}건 ({first_rank_rate:.1f}%) · 근접 {len(near_hits)}건</small></div>'
        )
    else:
        summary = '<div class="recommendation-summary">적중률을 계산할 개찰 완료 추천 결과가 없습니다.</div>'

    display_items = first_rank_hits[:30]
    fallback_note = ''
    if not display_items:
        if hit_results:
            display_items = hit_results[:30]
            fallback_note = '<p class="fallback-note">1순위 적중 건이 없어 추천 적중/근접 개찰 결과를 표시합니다.</p>'
        elif recommended_results:
            display_items = recommended_results[:30]
            fallback_note = '<p class="fallback-note">1순위 적중 건이 없어 최근 추천 반영 개찰 결과를 표시합니다.</p>'
        elif results:
            display_items = results[:30]
            fallback_note = '<p class="fallback-note">1순위 적중·추천 데이터가 없어 최근 개찰 이력을 표시합니다.</p>'

    rows = []
    for item in display_items:
        rate_val = parse_api_number(item.get('사정율'))
        cells = (
            item.get('개찰일시', ''),
            item.get('구분', ''),
            item.get('공고명', ''),
            item.get('수요기관', ''),
            fmt_num(item.get('기초금액')),
            fmt_num(item.get('개찰예정가격')),
            f'{rate_val:.4f}%' if rate_val is not None else '-',
            item.get('추천내역', '-'),
            result_proximity(item),
            item.get('적중결과', '-'),
        )
        rows.append('<tr>' + ''.join(f'<td>{escape(str(v or "-"))}</td>' for v in cells) + '</tr>')
    if not rows:
        rows.append(f'<tr><td colspan="{len(headers)}" class="empty">표시할 개찰 결과가 없습니다.</td></tr>')
    ths = ''.join(f'<th>{escape(h)}</th>' for h in headers)
    return summary + fallback_note + f'<div class="table-scroll"><table id="openingResultsTable" class="bid-table"><thead><tr>{ths}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def build_html(today_df, recommendations=None, results=None, recommendation_info=None, updated_at=None):
    updated_at = updated_at or NOW
    headers = ['구분', '공고번호', '공고명', '수요기관', '업종제한', '지역', '기초금액', '하한율', 'A값', '1순위 추천 사정율', '1순위 추천 투찰가', '마감일시', '링크', '추론근거', '공고서 확인', '적격심사']
    ths = ''.join(f'<th>{escape(h)}</th>' for h in headers)
    trs = []

    if today_df is not None and not today_df.empty:
        week_df = today_df[today_df['마감일시'].apply(lambda v: within_one_week(v, 7))].copy()
        ordered = sorted(week_df.iterrows(), key=lambda item: deadline_sort_key(item[1].get('마감일시')))
        soonest_key = deadline_sort_key(ordered[0][1].get('마감일시')) if ordered else None
    else:
        ordered, soonest_key = [], None

    if not ordered:
        msg = '데이터 수집 오류로 입찰공고를 확인할 수 없습니다.' if FAILED else '일주일 이내 마감 진행 중인 입찰공고가 없습니다.'
        trs.append(f'<tr><td colspan="{len(headers)}" class="empty">{escape(msg)}</td></tr>')
    else:
        for _, r in ordered:
            amt = float(r.get('기초금액') or 0)
            lr = float(r.get('하한율') or 88.0)
            aval = float(r.get('A값') or 0)
            bt = str(r.get('구분') or '')
            bno = str(r.get('공고번호') or '')
            title = str(r.get('공고명') or '')
            inst = str(r.get('수요기관') or '')
            lic = str(r.get('업종제한') or '')
            reg = str(r.get('지역') or '')
            due = str(r.get('마감일시') or '')
            url = str(r.get('URL') or G2B_HOME)
            rec = (recommendations or {}).get(bno, {})
            rec_rate = f'{float(rec["rate"]):.4f}%' if rec.get('rate') is not None else '-'
            rec_amt = fmt_num(rec['amount']) if rec.get('amount') is not None else '-'
            is_soonest = soonest_key is not None and deadline_sort_key(due) == soonest_key
            badge = '<span class="soonest-badge">최단마감</span>' if is_soonest else ''
            cells = [
                f'<td>{escape(bt)}</td>', f'<td>{escape(bno)}</td>', f'<td class="title">{escape(title)}</td>',
                f'<td>{escape(inst)}</td>', f'<td class="license">{escape(lic)}</td>', f'<td>{escape(reg)}</td>',
                f'<td class="num">{fmt_num(amt)}</td>', f'<td class="num">{lr:.2f}%</td>', f'<td class="num">{fmt_num(aval)}</td>',
                f'<td class="num">{rec_rate}</td>', f'<td class="num">{rec_amt}</td>', f'<td>{escape(due)}{badge}</td>',
                f'<td><a href="{escape(url)}" target="_blank" rel="noopener">보기</a></td>',
                '<td>-</td>', '<td>미확인</td>', '<td>-</td>',
            ]
            row_cls = ' class="soonest-row"' if is_soonest else ''
            trs.append(f'<tr{row_cls}>' + ''.join(cells) + '</tr>')

    results_html = render_opening_results(results or [])
    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>강원 입찰공고 현황</title>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;margin:0;padding:12px;background:#f8fafc;color:#0f172a}}
.table-scroll{{width:100%;overflow-x:auto;margin-bottom:18px}}
.bid-table{{width:100%;border-collapse:collapse;background:#fff}}
.bid-table th,.bid-table td{{border:1px solid #94a3b8;padding:8px 7px;font-size:14px;vertical-align:middle}}
.bid-table th{{background:#0f172a;color:#fff;border-bottom:2px solid #0f172a;text-align:left}}
.bid-table td.num{{text-align:right;white-space:nowrap}}
.soonest-row td{{background:#fef2f2;color:#7f1d1d;font-weight:800}}
.soonest-badge{{display:inline-block;margin-left:6px;padding:2px 6px;border-radius:4px;background:#dc2626;color:#fff;font-size:11px;font-weight:800}}
.recommendation-summary{{padding:10px 12px;background:#eff6ff;border-left:4px solid #2563eb;margin-bottom:8px}}
.fallback-note{{margin:6px 0 10px;padding:8px 12px;background:#fffbeb;border-left:4px solid #d97706;color:#78350f;font-size:13px}}
</style>
</head>
<body>
<p>마지막 업데이트: {escape(updated_at.strftime('%Y-%m-%d %H:%M KST'))} (일주일 이내 마감 기준)</p>
<h2>오늘의 입찰공고</h2>
{bid_collect.unverified_box()}
<table id="todayBidTable" class="bid-table"><thead><tr>{ths}</tr></thead><tbody>{''.join(trs)}</tbody></table>
<h2>최근 개찰 결과 및 추천 적중</h2>
{results_html}
</body>
</html>"""


def main():
    global API_BLOCKED, DEADLINE
    FAILED.clear()
    DIAG.clear()
    BLOCKED_OPS.clear()
    API_BLOCKED = False
    DEADLINE = None

    recommendations, results = load_report_data()
    df = fetch_notices()
    FAILED.discard('getBidPblancListInfoPrtcptPsblRgn02')
    if FAILED:
        for name in sorted(FAILED):
            print('실패한 API:', name, '|', DIAG.get(name, {}).get('오류') or '목록이 잘렸거나 오류 내용 없음', flush=True)
        raise RuntimeError('나라장터 API 수집에 실패하여 index.html을 기존 버전으로 보존합니다.')

    updated_at = datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)
    html = build_html(df, recommendations, results, {}, updated_at)
    with open('index.html', 'w', encoding='utf-8') as f:
        f.write(html)
    print(f'Wrote index.html at {updated_at:%Y-%m-%d %H:%M} KST', flush=True)


if __name__ == '__main__':
    main()
