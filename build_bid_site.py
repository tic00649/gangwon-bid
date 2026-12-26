import sys, os, re, json, time, requests, numpy as np, pandas as pd
import xml.etree.ElementTree as ET
from html import unescape, escape
from datetime import datetime, timedelta, timezone
from statistics import median
from urllib.parse import unquote, urlencode
from openpyxl import load_workbook

import logging
import bid_collect
logging.getLogger('pypdf').setLevel(logging.ERROR)  # PDF 경고 숨김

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
BAD_RGNS = ('제주', '경남', '경상남도', '경기도', '서울특별시', '인천광역시', '충청', '충남', '충북', '전라', '전남', '전북', '경북', '경상북도', '부산광역시', '대구광역시', '광주광역시', '대전광역시', '울산광역시', '세종특별자치시')
GW_CITIES = ('강원', '춘천', '원주', '강릉', '동해', '태백', '속초', '삼척', '홍천', '횡성', '영월', '평창', '정선', '철원', '화천', '양구', '인제', '고성', '양양')
OTHER_CITIES = ('춘천', '원주', '강릉', '동해', '태백', '속초', '삼척', '홍천', '횡성', '평창', '정선', '철원', '화천', '양구', '인제', '고성', '양양')
MIL_KEYS = ('육군', '공군', '해군', '국방', '국군', '국방시설본부', '재정관리단', '사단', '군단', '여단', '연대', '대대', '시설단', '사령부', '군지사', '전비', '함대')

def get_ranges(days):
    res, cur = list(), NOW - timedelta(days=days)
    while cur < NOW:
        nxt = min(cur + timedelta(days=6), NOW)
        res.append((cur.strftime('%Y%m%d0000'), nxt.strftime('%Y%m%d2359')))
        cur = nxt + timedelta(minutes=1)
    return res

FAILED = set()
DIAG = dict()
BLOCKED_OPS = set()
API_BLOCKED = False
DEADLINE = None  # 개찰자료 조회에 쓸 수 있는 마지막 시각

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
        for attempt in range(1, 3):  # 최대 2회 재시도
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
                            print(f'HTTP 429 {op}: 5초 대기 후 재시도', flush=True)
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
                    print('API error', op, resp.get('header'), flush=True)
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

def fetch_notices():
    full_refresh = os.environ.get('FULL_REFRESH', '').lower() in ('1', 'true', 'yes')
    try:
        return bid_collect.collect(sys.modules[__name__], full_refresh=full_refresh)
    except TypeError:
        return bid_collect.collect(sys.modules[__name__])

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
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        bid_sheet = workbook['오늘의_입찰공고']
        bid_rows = bid_sheet.iter_rows(values_only=True)
        bid_headers = next(bid_rows)
        bid_index = {name: i for i, name in enumerate(bid_headers)}
        recommendations = {}
        for row in bid_rows:
            bno = str(row[bid_index['공고번호']] or '')
            if bno:
                recommendations[bno] = {
                    'rate': row[bid_index['1순위사정율']],
                    'amount': row[bid_index['1순위투찰가']],
                }
        result_sheet = workbook['강원_개찰가이력']
        result_rows = result_sheet.iter_rows(values_only=True)
        result_headers = next(result_rows)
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

def fetch_yesterday_openings(target_date=None):
    target_date = target_date or (NOW.date() - timedelta(days=1))
    date_start = target_date.strftime('%Y%m%d') + '0000'
    date_end = target_date.strftime('%Y%m%d') + '2359'
    records = []
    for bid_type, (suffix, detail_operation) in OPENING_ENDPOINTS.items():
        operation = f'getOpengResultListInfo{suffix}'
        items = call_api(f'{URL_S}/{operation}', {'inqryDiv': '3', 'inqryBgnDt': date_start, 'inqryEndDt': date_end}, 10)
        candidates = {}
        for item in items:
            opened_at = parse_opening_datetime(item.get('opengDt'))
            title = str(item.get('bidNtceNm') or '')
            bid_no = str(item.get('bidNtceNo') or '')
            if (
                not opened_at or opened_at.date() != target_date or not title or not bid_no
                or not work_match(title, bid_type, ())
                or str(item.get('progrsDivCdNm') or '') not in ('', '개찰완료')
            ):
                continue
            key = (bid_no, str(item.get('bidNtceOrd') or ''))
            candidates.setdefault(key, (item, opened_at))
        for (bid_no, bid_order), (item, opened_at) in candidates.items():
            details = call_api(f'{URL_S}/{detail_operation}', {'inqryDiv': '2', 'bidNtceNo': bid_no, 'bidNtceOrd': bid_order or '000'}, 2)
            detail = None
            for candidate in details:
                candidate_bid_no = str(candidate.get('bidNtceNo') or '')
                candidate_order = str(candidate.get('bidNtceOrd') or '')
                candidate_opened_at = parse_opening_datetime(candidate.get('opengDt'))
                if candidate_bid_no and candidate_bid_no != bid_no:
                    continue
                if bid_order and candidate_order and candidate_order != bid_order:
                    continue
                if candidate_opened_at and candidate_opened_at.date() != target_date:
                    continue
                base = parse_api_number(candidate.get('bssamt'))
                estimated = parse_api_number(candidate.get('plnprc'))
                if base and estimated and base > 0 and estimated > 0:
                    detail = (base, estimated)
                    break
            if not detail:
                diag('개찰 예정가격 상세 누락', 0, f'{bid_no}: 기초금액 또는 예정가격 없음')
                continue
            base, estimated = detail
            records.append({
                '공고번호': bid_no,
                '공고차수': bid_order,
                '개찰일시': opened_at.strftime('%Y-%m-%d %H:%M:%S'),
                '구분': bid_type,
                '공고명': str(item.get('bidNtceNm') or ''),
                '수요기관': str(item.get('dminsttNm') or item.get('ntceInsttNm') or ''),
                '기초금액': base,
                '개찰예정가격': estimated,
                '사정율': round(estimated / base * 100, 4),
            })
    return records

BACKFILL_DAYS = 180
BACKFILL_MAX_DETAILS = 400
BACKFILL_TERMS = ('전기', '기계', '냉난방', '냉온수', '배관', '환기', '보일러', '계측', '계장', '제어')

def backfill_openings(agencies, history, days=BACKFILL_DAYS, max_details=BACKFILL_MAX_DETAILS):
    norm = lambda v: re.sub(r'\s+', '', str(v or ''))
    wanted = {norm(a) for a in agencies} - {''}
    known = {(str(x.get('공고번호') or ''), str(x.get('공고차수') or '')) for x in history}
    records, used, end = [], 0, NOW.date() - timedelta(days=1)
    first_day = NOW.date() - timedelta(days=days)
    while wanted and end >= first_day and used < max_details and not API_BLOCKED and not (DEADLINE and time.time() > DEADLINE):
        start = max(end - timedelta(days=6), first_day)
        for bid_type, (suffix, detail_operation) in OPENING_ENDPOINTS.items():
            items = call_api(f'{URL_S}/getOpengResultListInfo{suffix}', {'inqryDiv': '3', 'inqryBgnDt': start.strftime('%Y%m%d0000'), 'inqryEndDt': end.strftime('%Y%m%d2359')}, 40)
            for item in items:
                bid_no, order = str(item.get('bidNtceNo') or ''), str(item.get('bidNtceOrd') or '')
                title = str(item.get('bidNtceNm') or '')
                agency = str(item.get('dminsttNm') or item.get('ntceInsttNm') or '')
                opened_at = parse_opening_datetime(item.get('opengDt'))
                if (
                    not bid_no or not opened_at or (bid_no, order) in known or norm(agency) not in wanted
                    or not any(k in title for k in BACKFILL_TERMS)
                    or str(item.get('progrsDivCdNm') or '') not in ('', '개찰완료')
                    or used >= max_details
                ):
                    continue
                known.add((bid_no, order))
                used += 1
                for row in call_api(f'{URL_S}/{detail_operation}', {'inqryDiv': '2', 'bidNtceNo': bid_no, 'bidNtceOrd': order or '000'}, 2):
                    if str(row.get('bidNtceNo') or bid_no) != bid_no or str(row.get('bidNtceOrd') or order) != (order or str(row.get('bidNtceOrd') or '')):
                        continue
                    base, price = parse_api_number(row.get('bssamt')), parse_api_number(row.get('plnprc'))
                    if base and price and base > 0 and price > 0:
                        records.append({
                            '공고번호': bid_no, '공고차수': order, '개찰일시': opened_at.strftime('%Y-%m-%d %H:%M:%S'),
                            '구분': bid_type, '공고명': title, '수요기관': agency, '기초금액': base,
                            '개찰예정가격': price, '사정율': round(price / base * 100, 4)
                        })
                        break
        end = start - timedelta(days=1)
    print(f'개찰 이력 보충: 상세 조회 {used}건, 저장 {len(records)}건', flush=True)
    return records

def load_openings_history(path='openings_history.json'):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8-sig') as history_file:
        history = json.load(history_file)
    if not isinstance(history, list):
        raise ValueError(f'{path} must contain a JSON list')
    return [item for item in history if isinstance(item, dict)]

def opening_history_keys(item):
    opened_at = parse_opening_datetime(item.get('개찰일시'))
    opened_day = opened_at.strftime('%Y-%m-%d') if opened_at else ''
    bid_no = str(item.get('공고번호') or '')
    order = str(item.get('공고차수') or '')
    notice_key = (bid_no, order, str(item.get('개찰일시') or '')) if bid_no else None
    text_key = (
        opened_day,
        str(item.get('구분') or ''),
        re.sub(r'[\W_]+', '', str(item.get('공고명') or '')).lower(),
        re.sub(r'[\W_]+', '', str(item.get('수요기관') or '')).lower(),
    )
    return notice_key, text_key

def merge_openings_history(existing, fresh, as_of_date=None):
    as_of_date = as_of_date or NOW.date()
    merged = list(existing)
    notice_keys, legacy_text_keys = set(), set()
    for item in merged:
        notice_key, text_key = opening_history_keys(item)
        if notice_key:
            notice_keys.add(notice_key)
        else:
            legacy_text_keys.add(text_key)
    for item in fresh:
        notice_key, text_key = opening_history_keys(item)
        if (
            (notice_key and notice_key in notice_keys)
            or (notice_key and text_key in legacy_text_keys)
            or (not notice_key and text_key in legacy_text_keys)
        ):
            continue
        merged.append(item)
        if notice_key:
            notice_keys.add(notice_key)
        else:
            legacy_text_keys.add(text_key)
    cutoff = as_of_date - timedelta(days=180)
    merged = [
        item for item in merged
        if not (parse_opening_datetime(item.get('개찰일시')) and
                parse_opening_datetime(item.get('개찰일시')).date() < cutoff)
    ]
    return sorted(merged, key=lambda item: str(item.get('개찰일시') or ''), reverse=True)

def save_openings_history(history, path='openings_history.json'):
    with open(path, 'w', encoding='utf-8') as history_file:
        records = (json.dumps(item, ensure_ascii=False, separators=(',', ':')) for item in history)
        history_file.write('[\n' + ',\n'.join(records) + '\n]\n' if history else '[]\n')

def recommendation_rate_for(bid_type, history, as_of_date, institution=''):
    previous_day = as_of_date - timedelta(days=1)
    recent_start = as_of_date - timedelta(days=30)
    samples, agency = [], []
    for item in history:
        opened_at = parse_opening_datetime(item.get('개찰일시'))
        rate = parse_api_number(item.get('사정율'))
        if not opened_at or rate is None or not 80 <= rate <= 120 or opened_at.date() >= as_of_date:
            continue
        samples.append((opened_at.date(), str(item.get('구분') or ''), rate))
        if institution and str(item.get('수요기관') or '').replace(' ', '') == institution.replace(' ', '') and str(item.get('구분') or '') == bid_type:
            agency.append(rate)
    if agency:
        return median(agency), f'동일 발주처 {len(agency)}건', len(agency)
    yesterday = [rate for day, kind, rate in samples if day == previous_day and kind == bid_type]
    if yesterday:
        return median(yesterday), f'전일 {previous_day:%m-%d} {len(yesterday)}건', len(yesterday)
    recent_type = [rate for day, kind, rate in samples if recent_start <= day < as_of_date and kind == bid_type]
    if recent_type:
        return median(recent_type), f'최근 30일 {bid_type} {len(recent_type)}건', len(recent_type)
    recent_all = [rate for day, _, rate in samples if recent_start <= day < as_of_date]
    if recent_all:
        return median(recent_all), f'최근 30일 전체 {len(recent_all)}건', len(recent_all)
    return None, '기존 기본 추천율 사용', 0

def build_daily_recommendations(today_df, existing_recommendations, history, as_of_date=None):
    as_of_date = as_of_date or NOW.date()
    recommendations = dict(existing_recommendations or {})
    rates = {bid_type: recommendation_rate_for(bid_type, history, as_of_date) for bid_type in OPENING_ENDPOINTS}
    if today_df is not None and not today_df.empty:
        for _, row in today_df.iterrows():
            bid_no = str(row.get('공고번호') or '')
            bid_type = str(row.get('구분') or '')
            base = parse_api_number(row.get('기초금액'))
            lower_rate = parse_api_number(row.get('하한율')) or 88.0
            a_value = parse_api_number(row.get('A값')) or 0.0
            if not bid_no or not base or base <= 0:
                continue
            rate, _, _ = rates.get(bid_type, (None, '', 0))
            institution = str(row.get('수요기관') or '')
            if institution and bid_type in rates:
                rate, _, _ = recommendation_rate_for(bid_type, history, as_of_date, institution)
            previous = recommendations.get(bid_no, {})
            if rate is None:
                rate = parse_api_number(previous.get('rate')) or DEFAULT_RECOMMENDATION_RATE
            estimated_price = base * rate / 100
            if a_value > 0 and estimated_price > a_value:
                amount = a_value + (estimated_price - a_value) * lower_rate / 100
            else:
                amount = estimated_price * lower_rate / 100
            recommendations[bid_no] = {'rate': rate, 'amount': round(amount)}
    by_type = {bid_type: {'rate': r, 'source': s, 'count': c} for bid_type, (r, s, c) in rates.items()}
    yesterday = as_of_date - timedelta(days=1)
    yesterday_count = sum(
        1 for item in history
        if parse_opening_datetime(item.get('개찰일시')) and parse_opening_datetime(item.get('개찰일시')).date() == yesterday
    )
    latest_date = max(
        (parse_opening_datetime(item.get('개찰일시')).date()
         for item in history
         if parse_opening_datetime(item.get('개찰일시')) and parse_opening_datetime(item.get('개찰일시')).date() < as_of_date),
        default=None,
    )
    return recommendations, {
        'as_of_date': yesterday.strftime('%Y-%m-%d'),
        'yesterday_count': yesterday_count,
        'latest_history_date': latest_date.strftime('%Y-%m-%d') if latest_date else None,
        'by_type': by_type,
    }

def build_html(today_df, recommendations=None, results=None, recommendation_info=None, updated_at=None):
    updated_at = updated_at or NOW
    headers = ['구분', '공고번호', '공고명', '수요기관', '업종제한', '지역', '기초금액', '하한율', 'A값', '1순위 추천 사정율', '1순위 추천 투찰가', '마감일시', '링크', '추론근거', '공고서 확인', '적격심사']
    ths = ''.join(f'<th>{escape(h)}</th>' for h in headers)
    trs = []
    if today_df is None or today_df.empty:
        msg = '데이터 수집 오류로 입찰공고를 확인할 수 없습니다. 잠시 후 다시 갱신됩니다.' if FAILED else '오늘 진행 중인 입찰공고가 없습니다.'
        trs.append(f'<tr><td colspan="{len(headers)}" class="empty">{escape(msg)}</td></tr>')
    else:
        for _, r in sorted(today_df.iterrows(), key=lambda item: deadline_sort_key(item[1].get('마감일시'))):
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
            cells = [
                f'<td>{escape(bt)}</td>', f'<td>{escape(bno)}</td>', f'<td class="title">{escape(title)}</td>',
                f'<td>{escape(inst)}</td>', f'<td class="license">{escape(lic)}</td>', f'<td>{escape(reg)}</td>',
                f'<td class="num">{fmt_num(amt)}</td>', f'<td class="num">{lr:.2f}%</td>', f'<td class="num">{fmt_num(aval)}</td>',
                f'<td class="num">{rec_rate}</td>', f'<td class="num">{rec_amt}</td>', f'<td>{escape(due)}</td>',
                f'<td><a href="{escape(url)}" target="_blank" rel="noopener">보기</a></td>',
                '<td>-</td>', '<td>미확인</td>', '<td>-</td>',
            ]
            trs.append('<tr>' + ''.join(cells) + '</tr>')
    return f"""<!doctype html>
<html lang="ko">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>강원 입찰공고 현황</title></head>
<body>
<p>마지막 업데이트: {escape(updated_at.strftime('%Y-%m-%d %H:%M KST'))}</p>
<h2>오늘의 입찰공고</h2>
{bid_collect.unverified_box()}
<table id="todayBidTable"><thead><tr>{ths}</tr></thead><tbody>{''.join(trs)}</tbody></table>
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

    DEADLINE = time.time() + 300
    yesterday_openings = fetch_yesterday_openings()
    if FAILED:
        print('전일 개찰자료 일부 실패: 저장된 자료를 사용합니다.', sorted(FAILED), flush=True)
    FAILED.clear()
    opening_history = merge_openings_history(load_openings_history(), yesterday_openings)
    API_BLOCKED = False
    agencies = set(df['수요기관'].dropna().astype(str)) if not df.empty and '수요기관' in df else set()
    backfilled = backfill_openings(agencies, opening_history) if agencies else []
    FAILED.clear()
    DEADLINE = None
    opening_history = merge_openings_history(opening_history, backfilled)
    if yesterday_openings or backfilled:
        save_openings_history(opening_history)
    recommendations, recommendation_info = build_daily_recommendations(df, recommendations, opening_history)
    updated_at = datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)
    html = build_html(df, recommendations, results, recommendation_info, updated_at)
    with open('index.html', 'w', encoding='utf-8') as f:
        f.write(html)
    print(f'Wrote index.html at {updated_at:%Y-%m-%d %H:%M} KST; yesterday opening records: {len(yesterday_openings)}', flush=True)

if __name__ == '__main__':
    main()
