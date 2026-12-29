import sys, os, re, json, time, requests, numpy as np, pandas as pd
import xml.etree.ElementTree as ET
from html import unescape, escape
from datetime import datetime, timedelta, timezone
from statistics import median
from urllib.parse import unquote, urlencode
from openpyxl import load_workbook

import logging
import math
import bid_collect
import monte_carlo
import hit_tracker
import openings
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

NON_FATAL_429_OPS = {
    'getBidPblancListInfoPrtcptPsblRgn02',
    'getBidPblancListInfoLicenseLimit02',
}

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
        for attempt in range(1, 4):
            if DEADLINE and time.time() > DEADLINE:
                FAILED.add(op)
                return out
            try:
                r = SES.get(
                    url,
                    params={'serviceKey': KEY, 'pageNo': p, 'numOfRows': 500, 'type': 'json', **params},
                    timeout=(15, 35),
                )
                if r.status_code != 200:
                    last_error = f'HTTP {r.status_code}'
                    if r.status_code == 429:
                        if attempt < 3:
                            wait_sec = attempt * 8
                            print(f'HTTP 429 {op}: {wait_sec}초 대기 후 재시도 ({attempt}/3)', flush=True)
                            time.sleep(wait_sec)
                            continue
                        BLOCKED_OPS.add(op)
                        diag(op, 0, 'HTTP 429: 요청 제한(해당 API 건너뜀)')
                        FAILED.add(op)
                        return out
                    if attempt < 3:
                        time.sleep(attempt * 3)
                        continue
                    diag(op, 0, f'HTTP {r.status_code}')
                    FAILED.add(op)
                    break
                try:
                    resp = r.json().get('response') or {}
                except ValueError:
                    last_error = 'JSON 아님'
                    if attempt < 3:
                        time.sleep(attempt * 3)
                        continue
                    diag(op, 0, 'JSON 아님')
                    FAILED.add(op)
                    break
                if not resp:
                    last_error = '예상 밖 응답'
                    FAILED.add(op)
                    break
                if str((resp.get('header') or {}).get('resultCode', '')) not in ('', '00'):
                    last_error = 'API 오류'
                    FAILED.add(op)
                    break
                succeeded = True
                body = resp.get('body') or {}
                items = body.get('items') or list()
                if isinstance(items, dict):
                    items = items.get('item') or [items]
                if not items:
                    stop_paging = True
                    break
                out.extend(items)
                diag(op, len(items))
                total = int(body.get('totalCount', len(items)))
                stop_paging = len(out) >= total
                if p == max_pages and not stop_paging:
                    FAILED.add(op)
                time.sleep(0.55)
                break
            except Exception as ex:
                last_error = type(ex).__name__
                if attempt < 3:
                    wait_sec = attempt * 5
                    print(f'API retry {op} ({attempt}/3): {last_error}, {wait_sec}s 대기', flush=True)
                    time.sleep(wait_sec)
                    continue
                print('API fail', op, last_error, flush=True)
                diag(op, 0, last_error)
                FAILED.add(op)
        if stop_paging or (not succeeded and last_error):
            break
    diag(op)
    return out


def is_failed_notice(item):
    status = str((item or {}).get('bidNtceSttusNm') or '') + str((item or {}).get('ntceKindNm') or '')
    return any(word in status for word in ('취소', '유찰'))


def is_sidam(item):
    keys = (
        'bidNtceNm', 'bidMethdNm', 'cntrctCnclsMthdNm', 'sucsfbidMthdNm',
        'cntrwkNm', 'bidNm', 'pblancNm', 'reprsntPrdlstNm', 'bidStle', 'cntrctMth', 'bidMth'
    )
    return any('시담' in str((item or {}).get(k) or '') for k in keys)


def title_match(title, bt):
    t = re.sub(r'[\W_]+', '', str(title or ''))
    if bt in ('용역', '국방') and '전기안전관리' in t:
        return True
    return any(k in t for k in KW_MAP.get(bt, KEYWORDS))


def work_match(title, bt, lic):
    title_text = re.sub(r'[\W_]+', '', str(title or '')).lower()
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


def region_label(regs):
    regs = [x.strip() for x in (regs or ()) if x and x.strip()]
    if not regs or any('전국' in x or '제한없음' in x.replace(' ', '') for x in regs):
        return '전국'
    keep = [x for x in regs if '영월' in x or '강원' in x]
    return ', '.join(sorted({' '.join(x.split()[:2]) for x in keep})) or None


def region_review_label(regs):
    regions = [x.strip() for x in (regs or ()) if x and x.strip()]
    if not regions:
        return '확인필요'
    if any('영월' in x or '강원' in x for x in regions):
        return f"확인필요 ({', '.join(sorted(set(regions)))})"
    return None


def d2b_fallback_url(bno, title=''):
    no = str(bno or '').strip()
    if not no:
        return D2B_HOME
    q = {'searchBidNo': no}
    if title:
        q['bidNm'] = str(title)[:40]
    return f'{D2B_HOME}/peb/bid/announceList.do?{urlencode(q)}'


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


def load_openings_history(path='openings_history.json'):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8-sig') as history_file:
        history = json.load(history_file)
    return [item for item in history if isinstance(item, dict)] if isinstance(history, list) else []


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


def _norm_inst(name):
    return re.sub(r'\s+', '', str(name or '')).lower()


def analysis_group(kind):
    """분석에서는 용역과 물품을 한 범주로 본다."""
    return '용역·물품' if kind in ('용역', '물품') else kind


def recommendation_rate_for(bid_type, history, as_of_date, institution=''):
    bid_type = analysis_group(bid_type)
    recent_start = as_of_date - timedelta(days=90)
    inst_norm = _norm_inst(institution)
    samples = []
    for item in history:
        opened_at = parse_opening_datetime(item.get('개찰일시'))
        rate = parse_api_number(item.get('사정율'))
        if rate is None or not 80 <= rate <= 120:
            continue
        day = opened_at.date() if opened_at else (as_of_date - timedelta(days=1))
        kind = analysis_group(str(item.get('구분') or ''))
        inst = _norm_inst(item.get('수요기관') or '')
        samples.append((day, kind, inst, rate))

    if inst_norm:
        agency_rates = [r for _, k, inst, r in samples if inst == inst_norm and (not bid_type or k == bid_type)]
        if agency_rates:
            return round(float(median(agency_rates)), 4), f'동일기관 {len(agency_rates)}건', len(agency_rates)

    type_recent = [r for d, k, _, r in samples if d >= recent_start and k == bid_type]
    if type_recent:
        return round(float(median(type_recent)), 4), f'최근90일 {bid_type} {len(type_recent)}건', len(type_recent)

    type_all = [r for _, k, _, r in samples if k == bid_type]
    if type_all:
        return round(float(median(type_all)), 4), f'전체 {bid_type} {len(type_all)}건', len(type_all)

    all_rates = [r for _, _, _, r in samples]
    if all_rates:
        return round(float(median(all_rates)), 4), f'전체이력 {len(all_rates)}건', len(all_rates)

    return DEFAULT_RECOMMENDATION_RATE, '기본값', 0


def floor_bid(base, rate, lower_rate, a_value):
    """사정율 rate(%)일 때의 낙찰하한 금액. 1원이라도 모자라지 않게 올림."""
    est = base * rate / 100.0
    if a_value > 0 and est > a_value:
        amount = a_value + (est - a_value) * lower_rate / 100.0
    else:
        amount = est * lower_rate / 100.0
    return math.ceil(round(amount, 4))  # 부동소수 오차 제거 후 올림


def build_daily_recommendations(today_df, existing_recommendations, history, as_of_date=None):
    as_of_date = as_of_date or NOW.date()
    recommendations = dict(existing_recommendations or {})
    sources_by_bid = {}
    type_summary = {}

    for bt in ('공사', '용역', '물품', '국방'):
        rate, src, cnt = recommendation_rate_for(bt, history, as_of_date)
        type_summary[bt] = {'rate': rate, 'source': src, 'count': cnt}

    if today_df is not None and not today_df.empty:
        for _, row in today_df.iterrows():
            bid_no = str(row.get('공고번호') or '')
            bid_type = str(row.get('구분') or '')
            inst = str(row.get('수요기관') or '')
            base = parse_api_number(row.get('기초금액'))
            lower_rate = parse_api_number(row.get('하한율')) or 88.0
            a_value = parse_api_number(row.get('A값')) or 0.0
            if not bid_no:
                continue
            rate, src, _ = recommendation_rate_for(bid_type, history, as_of_date, inst)
            sources_by_bid[bid_no] = src
            if base and base > 0:
                rec = {'rate': rate, 'amount': floor_bid(base, rate, lower_rate, a_value)}
                low, high = parse_api_number(row.get('범위하한')), parse_api_number(row.get('범위상한'))
                if low is not None and high is not None and low < high:
                    rec['sim'] = (base, lower_rate, a_value, low, high)
                    rec['range'] = (low, high, floor_bid(base, 100 + low, lower_rate, a_value),
                                    floor_bid(base, 100 + high, lower_rate, a_value))
                recommendations[bid_no] = rec
            else:
                recommendations[bid_no] = {'rate': rate, 'amount': 0}

    return recommendations, sources_by_bid, {'by_type': type_summary, 'history_count': len(history)}


def fetch_opening_price(kind, bid_no):
    """판정용 (개찰일시, 예정가격). 실패해도 갱신은 계속한다."""
    if kind not in OPENING_ENDPOINTS:
        return '', 0.0
    before = set(FAILED)
    rows = call_api(f'{URL_S}/{OPENING_ENDPOINTS[kind][1]}', {'inqryDiv': '2', 'bidNtceNo': bid_no}, 1)
    FAILED.clear()
    FAILED.update(before)
    for row in reversed(rows):
        price = parse_api_number(row.get('plnprc'))
        if str(row.get('bidNtceNo')) == bid_no and price:
            return row.get('rlOpengDt') or row.get('opengDt') or row.get('compnoRsrvtnPrceMkngDt'), price
    return '', 0.0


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
    recommended_results = [item for item in results if str(item.get('추천내역') or '').strip() not in ('', '-')]
    hit_results = [item for item in recommended_results if '적중' in str(item.get('적중결과') or '')]
    first_rank_hits = [item for item in recommended_results if '1순위' in str(item.get('적중결과') or '') and '적중' in str(item.get('적중결과') or '')]
    near_hits = [item for item in recommended_results if '근접' in str(item.get('적중결과') or '')]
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
            item.get('개찰일시', ''), item.get('구분', ''), item.get('공고명', ''), item.get('수요기관', ''),
            fmt_num(item.get('기초금액')), fmt_num(item.get('개찰예정가격')),
            f'{rate_val:.4f}%' if rate_val is not None else '-',
            item.get('추천내역', '-'), result_proximity(item), item.get('적중결과', '-'),
        )
        rows.append('<tr>' + ''.join(f'<td>{escape(str(v or "-"))}</td>' for v in cells) + '</tr>')
    if not rows:
        rows.append(f'<tr><td colspan="{len(headers)}" class="empty">표시할 개찰 결과가 없습니다.</td></tr>')
    ths = ''.join(f'<th>{escape(h)}</th>' for h in headers)
    return summary + fallback_note + f'<div class="table-scroll"><table id="openingResultsTable" class="bid-table"><thead><tr>{ths}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def build_html(today_df, recommendations=None, sources_by_bid=None, results=None, recommendation_info=None, updated_at=None, partial_warning='', rec_log=None):
    updated_at = updated_at or NOW
    sources_by_bid = sources_by_bid or {}
    headers = ['구분', '공고번호', '공고명', '수요기관', '업종제한', '지역', '기초금액', '하한율', 'A값', '마감일시', '링크', '추론근거', '공고서 확인', '적격심사']
    ths = ''.join(f'<th>{escape(h)}</th>' for h in headers)
    trs = []

    if today_df is not None and not today_df.empty:
        week_df = today_df[today_df['마감일시'].apply(lambda v: within_one_week(v, 7))].copy()
        ordered = sorted(week_df.iterrows(), key=lambda item: deadline_sort_key(item[1].get('마감일시')))
        soonest_key = deadline_sort_key(ordered[0][1].get('마감일시')) if ordered else None
    else:
        ordered, soonest_key = [], None

    if not ordered:
        msg = '데이터 수집 오류(ConnectTimeout)로 입찰공고를 확인할 수 없습니다.' if FAILED else '일주일 이내 마감 진행 중인 입찰공고가 없습니다.'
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
            if bt == '국방' and (not url or url.rstrip('/') == D2B_HOME or 'index.do' in url):
                url = d2b_fallback_url(bno, title)
            rec = (recommendations or {}).get(bno, {})
            rec_rate = f'{float(rec["rate"]):.4f}%' if rec.get('rate') is not None else '-'
            rec_amt = f'{fmt_num(rec["amount"])}원' if rec.get('amount') else '산정 불가(공고문 확인)'
            rec_inline = f'<span class="recommendation-inline">1순위 추천 {escape(rec_rate)} · {escape(rec_amt)}</span>'
            rng = rec.get('range')
            range_text = (f'예비가격 {rng[0]:+g}%~{rng[1]:+g}% 하한금액 {fmt_num(rng[2])}원 ~ {fmt_num(rng[3])}원'
                          if rng else '예비가격 범위 확인 필요')
            if rec.get('sim'):
                rec_inline += monte_carlo.button(*rec['sim'])
            rec_inline += f'<div class="recommendation-range" style="font-size:12px;color:#64748b">{escape(range_text)}</div>'
            reason = sources_by_bid.get(bno) or '기본값'
            reason_cell = (
                f'<div class="reason-box">'
                f'<span>{escape(reason)}</span>'
                f'<button type="button" class="btn-excel-dl" '
                f'data-bno="{escape(bno)}" data-bt="{escape(bt)}" data-inst="{escape(inst)}" '
                f'data-reason="{escape(reason)}" data-rec-rate="{escape(rec_rate)}" data-rec-amt="{escape(rec_amt)}" '
                f'onclick="downloadReasonExcel(this)">엑셀다운</button>'
                f'</div>'
            )
            is_soonest = soonest_key is not None and deadline_sort_key(due) == soonest_key
            badge = '<span class="soonest-badge">최단마감</span>' if is_soonest else ''
            cells = [
                f'<td>{escape(bt)}</td>',
                f'<td>{escape(bno)}</td>',
                f'<td class="title">{escape(title)}{rec_inline}</td>',
                f'<td>{escape(inst)}</td>',
                f'<td class="license">{escape(lic)}</td>',
                f'<td>{escape(reg)}</td>',
                f'<td class="num">{fmt_num(amt)}</td>',
                f'<td class="num">{lr:.2f}%</td>',
                f'<td class="num">{fmt_num(aval)}</td>',
                f'<td>{escape(due)}{badge}</td>',
                f'<td><a href="{escape(url)}" target="_blank" rel="noopener">보기</a></td>',
                f'<td class="reason-cell">{reason_cell}</td>',
                '<td>미확인</td>',
                '<td>-</td>',
            ]
            row_cls = ' class="soonest-row"' if is_soonest else ''
            trs.append(f'<tr{row_cls}>' + ''.join(cells) + '</tr>')

    by_type = (recommendation_info or {}).get('by_type') or {}
    summary_parts = [f'{k}: {v["rate"]:.4f}% ({v["source"]})' for k, v in by_type.items() if v.get('rate') is not None]
    rec_banner = ' · '.join(summary_parts) if summary_parts else '개찰이력 없음(기본값)'
    warn_html = f'<p class="fallback-note">{escape(partial_warning)}</p>' if partial_warning else ''
    results_html = hit_tracker.render_recent(results or []) + hit_tracker.render(rec_log or {})
    compact_history = [
        {
            '개찰일시': str(x.get('개찰일시') or ''),
            '구분': str(x.get('구분') or ''),
            '공고명': str(x.get('공고명') or ''),
            '수요기관': str(x.get('수요기관') or ''),
            '기초금액': x.get('기초금액', ''),
            '개찰예정가격': x.get('개찰예정가격', ''),
            '사정율': x.get('사정율', ''),
            '추천내역': str(x.get('추천내역') or ''),
            '적중결과': str(x.get('적중결과') or ''),
        }
        for x in (results or [])[:1500]
    ]
    history_json = json.dumps(compact_history, ensure_ascii=False).replace('</', '<\/')
    banner_json = json.dumps(rec_banner, ensure_ascii=False).replace('</', '<\/')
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
.recommendation-inline{{display:block;margin-top:4px;color:#1d4ed8;font-weight:700;font-size:13px}}
.reason-box{{display:flex;flex-direction:column;gap:5px;align-items:flex-start}}
.btn-excel-dl{{display:inline-block;padding:4px 8px;border:1px solid #0f766e;border-radius:4px;background:#0f766e;color:#fff;font-size:12px;font-weight:700;cursor:pointer}}
.btn-excel-dl:hover{{background:#115e59}}
.soonest-row td{{background:#fef2f2;color:#7f1d1d;font-weight:800}}
.soonest-badge{{display:inline-block;margin-left:6px;padding:2px 6px;border-radius:4px;background:#dc2626;color:#fff;font-size:11px;font-weight:800}}
.recommendation-summary{{padding:10px 12px;background:#eff6ff;border-left:4px solid #2563eb;margin-bottom:8px}}
.fallback-note{{margin:6px 0 10px;padding:8px 12px;background:#fffbeb;border-left:4px solid #d97706;color:#78350f;font-size:13px}}
.rec-banner{{padding:8px 12px;background:#f1f5f9;border-left:4px solid #0f766e;margin-bottom:12px;font-size:13px}}
</style>
</head>
<body>
<p>마지막 업데이트: {escape(updated_at.strftime('%Y-%m-%d %H:%M KST'))} (일주일 이내 마감 기준)</p>
<div class="rec-banner"><strong>공종별 사정율 추론 기준:</strong> {escape(rec_banner)}</div>
{warn_html}
<h2>오늘의 입찰공고</h2>
{bid_collect.yeongwol_links()}
{bid_collect.unverified_box()}
{monte_carlo.SCRIPT}
<table id="todayBidTable" class="bid-table"><thead><tr>{ths}</tr></thead><tbody>{''.join(trs)}</tbody></table>
{results_html}
<script>
const OPENING_HISTORY = {history_json};
const REC_BANNER = {banner_json};
function normAgency(name) {{
  return String(name || '').replace(/\s+/g, '').toLowerCase();
}}
function parseRateNum(v) {{
  const n = parseFloat(String(v ?? '').replace(/[,%]/g, '').trim());
  return Number.isFinite(n) && n >= 80 && n <= 120 ? n : null;
}}
function medianNum(arr) {{
  if (!arr.length) return null;
  const s = [...arr].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}}
function downloadReasonExcel(btn) {{
  const tr = btn.closest('tr');
  if (!tr) return;
  const tds = Array.from(tr.children);
  const esc = s => String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  const toRowsXml = rows => rows.map(row =>
    '<Row>' + row.map(v => `<Cell><Data ss:Type="String">${{esc(v)}}</Data></Cell>`).join('') + '</Row>'
  ).join('');

  const bt = btn.dataset.bt || '';
  const instRaw = btn.dataset.inst || tds[3]?.textContent.trim() || '';
  const instNorm = normAgency(instRaw);
  const reason = btn.dataset.reason || tds[11]?.textContent.trim() || '기본값';

  // 사정율 추론에 사용된 '동일 발주처(수요기관)' 이력만 추출 (타 발주처 섞지 않음)
  const sameAgencyType = OPENING_HISTORY.filter(x => normAgency(x.수요기관) === instNorm && (!bt || x.구분 === bt || (['용역', '물품'].includes(bt) && ['용역', '물품'].includes(x.구분))));
  const sameAgencyAll = sameAgencyType.length ? sameAgencyType : OPENING_HISTORY.filter(x => normAgency(x.수요기관) === instNorm);
  const matchedRows = sameAgencyAll.slice(0, 100);

  const rates = matchedRows.map(x => parseRateNum(x.사정율)).filter(n => n !== null);
  const medRate = medianNum(rates);
  const avgRate = rates.length ? rates.reduce((a, b) => a + b, 0) / rates.length : null;
  const minRate = rates.length ? Math.min(...rates) : null;
  const maxRate = rates.length ? Math.max(...rates) : null;

  const bidHeaders = ['구분','공고번호','공고명','수요기관','업종제한','지역','기초금액','하한율','A값','마감일시','링크','추론근거','동일발주처_개찰건수','1순위추천사정율','1순위추천투찰가','공고서확인','적격심사'];
  const bidVals = [
    tds[0]?.textContent.trim() || '',
    tds[1]?.textContent.trim() || '',
    (tds[2]?.childNodes[0]?.textContent || tds[2]?.textContent || '').trim(),
    instRaw,
    tds[4]?.textContent.trim() || '',
    tds[5]?.textContent.trim() || '',
    tds[6]?.textContent.trim() || '',
    tds[7]?.textContent.trim() || '',
    tds[8]?.textContent.trim() || '',
    (tds[9]?.textContent || '').replace(/최단마감/g, '').trim(),
    tds[10]?.querySelector('a')?.href || '',
    reason,
    String(matchedRows.length),
    btn.dataset.recRate || '-',
    btn.dataset.recAmt || '-',
    tds[12]?.textContent.trim() || '',
    tds[13]?.textContent.trim() || '',
  ];

  const histHeaders = ['개찰일시','구분','공고명','수요기관','기초금액','개찰예정가격','사정율','추천내역','적중결과'];
  const histRows = matchedRows.length
    ? matchedRows.map(x => histHeaders.map(h => x[h] ?? ''))
    : [['-', bt, '동일 발주처 과거 개찰이력 없음', instRaw, '-', '-', '-', reason, '공종/전체 기준 추론 적용']];
  const histXml = [histHeaders, ...histRows];

  const summaryRows = [
    ['항목', '내용'],
    ['공고번호', btn.dataset.bno || ''],
    ['수요기관(발주처)', instRaw],
    ['구분', bt],
    ['추론근거', reason],
    ['동일발주처 개찰이력 건수', matchedRows.length ? `${{matchedRows.length}}건` : '0건 (타 발주처 이력 미포함)'],
    ['동일발주처 사정율 중앙값', medRate !== null ? `${{medRate.toFixed(4)}}%` : '-'],
    ['동일발주처 사정율 평균', avgRate !== null ? `${{avgRate.toFixed(4)}}%` : '-'],
    ['동일발주처 사정율 최소/최대', (minRate !== null && maxRate !== null) ? `${{minRate.toFixed(4)}}% ~ ${{maxRate.toFixed(4)}}%` : '-'],
    ['1순위 추천 사정율', btn.dataset.recRate || '-'],
    ['1순위 추천 투찰가', btn.dataset.recAmt || '-'],
    ['전체 공종별 사정율 추론 기준(참고)', REC_BANNER],
    ['산출식', '예정가격 = 기초금액 × (추천사정율/100), A값 반영 시 A값 + (예정가격 - A값) × (하한율/100)'],
  ];

  const xls = `<?xml version="1.0"?>
<?mso-application progid="Excel.Sheet"?>
<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"
 xmlns:ss="urn:schemas-microsoft-com:spreadsheet">
 <Worksheet ss:Name="공고정보">
  <Table>${{toRowsXml([bidHeaders, bidVals])}}</Table>
 </Worksheet>
 <Worksheet ss:Name="사정율_분석요약">
  <Table>${{toRowsXml(summaryRows)}}</Table>
 </Worksheet>
 <Worksheet ss:Name="과거_개찰이력">
  <Table>${{toRowsXml(histXml)}}</Table>
 </Worksheet>
</Workbook>`;
  const blob = new Blob([xls], {{ type: 'application/vnd.ms-excel;charset=utf-8;' }});
  const a = document.createElement('a');
  const bno = btn.dataset.bno || 'bid';
  a.href = URL.createObjectURL(blob);
  a.download = `추론근거_${{bno}}.xls`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1500);
}}
</script>
</body>
</html>"""


def write_failure_notice(failed, path='index.html'):
    now = datetime.now(timezone(timedelta(hours=9))).strftime('%Y-%m-%d %H:%M KST')
    try:
        with open(path, encoding='utf-8') as f:
            page = f.read()
    except OSError:
        page = ''
    page = re.sub(r'(?s)<!--fail-->.*?<!--/fail-->', '', page)
    good = '<body' in page and '기존 엑셀 공고 데이터' not in page and 'data-failed-only' not in page
    updated = re.search(r'마지막 업데이트: ([\d\- :]+KST)', page)
    last = f'아래는 {updated.group(1)}에 만든 마지막 정상 화면입니다. 마감이 지난 공고가 있을 수 있습니다.' if good and updated else '표시할 정상 화면이 없습니다.'
    banner = ('<!--fail--><div role="alert" style="margin:12px;padding:14px;border:3px solid #b91c1c;background:#fee2e2;color:#7f1d1d;font-weight:bold">'
              f'{now} 공고 수집에 실패했습니다. {last}</div><!--/fail-->')
    if good:
        page = re.sub(r'(<body[^>]*>)', lambda m: m.group(1) + banner, page, count=1)
    else:
        page = f'<!doctype html><html lang="ko"><meta charset="utf-8"><title>수집 실패</title><body data-failed-only>{banner}</body></html>'
    with open(path, 'w', encoding='utf-8') as f:
        f.write(page)
    print('수집 실패 안내를 기록했습니다:', ', '.join(failed), flush=True)


def main():
    global API_BLOCKED, DEADLINE
    FAILED.clear()
    DIAG.clear()
    BLOCKED_OPS.clear()
    API_BLOCKED = False
    DEADLINE = None

    excel_recs, excel_results = load_report_data()
    history = load_openings_history()
    df = fetch_notices()

    fatal_failed = sorted(op for op in FAILED if op not in NON_FATAL_429_OPS)
    non_fatal_failed = sorted(op for op in FAILED if op in NON_FATAL_429_OPS)
    partial_warning = ''

    if fatal_failed:
        for name in fatal_failed:
            print('실패한 API:', name, '|', DIAG.get(name, {}).get('오류') or '목록이 잘렸거나 오류 내용 없음', flush=True)
        if df is None or df.empty:
            # 옛 엑셀 자료는 보여주지 않는다. 마지막 정상 화면에 실패 안내만 덧붙인다.
            write_failure_notice(fatal_failed)
            return
        else:
            partial_warning = f'일부 API 접속 오류로 부분 수집됨: {", ".join(fatal_failed)}'

    if non_fatal_failed:
        details = ', '.join(f"{n}({DIAG.get(n, {}).get('오류') or '429'})" for n in non_fatal_failed)
        msg = f'일부 부가 API 요청 제한으로 캐시/부분 데이터로 갱신됨: {details}'
        partial_warning = f'{partial_warning} | {msg}' if partial_warning else msg

    history = openings.update(sys.modules[__name__], history)  # 개찰자료 수집(빠진 날짜 포함)
    recommendations, sources_by_bid, rec_info = build_daily_recommendations(df, excel_recs, history)
    combined_results = list(excel_results)
    for item in history:
        if not any(
            str(x.get('공고번호') or '') == str(item.get('공고번호') or '')
            and str(x.get('개찰일시') or '') == str(item.get('개찰일시') or '')
            for x in combined_results
        ):
            combined_results.append(item)

    updated_at = datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)
    rec_log = hit_tracker.update(df, recommendations, history, fetch_opening_price)
    html = build_html(df, recommendations, sources_by_bid, combined_results, rec_info, updated_at, partial_warning=partial_warning, rec_log=rec_log)
    with open('index.html', 'w', encoding='utf-8') as f:
        f.write(html)
    print(f'Wrote index.html at {updated_at:%Y-%m-%d %H:%M} KST (history: {len(history)})', flush=True)


if __name__ == '__main__':
    main()
