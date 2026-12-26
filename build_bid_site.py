import os, re, json, time, requests, numpy as np, pandas as pd
import xml.etree.ElementTree as ET
from html import unescape, escape
from datetime import datetime, timedelta, timezone
from statistics import median
from urllib.parse import unquote, urlencode
from openpyxl import load_workbook

from notice_review import review_notice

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
API_BLOCKED = False

def diag(name, count=0, note=''):
    d = DIAG.setdefault(name, {'항목': name, '건수': 0, '오류': ''})
    d['건수'] += count
    if note and not d['오류']: d['오류'] = note.replace(KEY or ' ', '***')[:200]

# build_bid_site.py - 수정된 핵심 함수 모음 (call_api & main)
# GitHub의 build_bid_site.py에서 아래 두 함수(call_api, main)만 교체하여 사용하세요.
# 전체 파일(1,320줄)의 나머지 로직은 그대로 유지됩니다.
BLOCKED_OPS = set()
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
        for attempt in range(1, 3):  # 최대 2회만 재시도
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
                        BLOCKED_OPS.add(op)  # 이 API만 즉시 차단
                        diag(op, 0, 'HTTP 429: 요청 제한(해당 API 건너뜀)')
                        FAILED.add(op)
                        return out
                    if attempt < 2:
                        time.sleep(2)
                        continue
                    diag(op, 0, f'HTTP {r.status_code} {r.text[:120]}')
                    FAILED.add(op)
                    break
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
                    if attempt < 4:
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
                if len(out) >= total:
                    stop_paging = True
                else:
                    stop_paging = False
                if p == max_pages:
                    print('Truncated', op, total, flush=True)
                    FAILED.add(op)
                time.sleep(0.3)  # 연속 요청 간 0.3초 대기
                break
            except Exception as ex:
                last_error = type(ex).__name__
                if attempt < 4:
                    print('API retry', op, attempt, last_error, flush=True)
                    time.sleep(attempt * 2)
                    continue
                print('API fail', op, last_error, flush=True)
                diag(op, 0, last_error)
                FAILED.add(op)
        if stop_paging:
            break
        if not succeeded and last_error:
            break
    diag(op)
    return out

def title_match(title, bt):
    t = re.sub(r'[\W_]+', '', title)
    if bt in ('용역', '국방') and '전기안전관리' in t: return True
    return any(k in t for k in KW_MAP.get(bt, KEYWORDS))

def is_sidam(item):
    """전자시담·수의시담 공고: 제목이나 입찰·계약 방식에 '시담'이 있으면 제외"""
    keys = ('bidNtceNm', 'bidMethdNm', 'cntrctCnclsMthdNm', 'sucsfbidMthdNm', 'cntrwkNm', 'bidNm', 'pblancNm', 'reprsntPrdlstNm', 'bidStle', 'cntrctMth', 'bidMth')
    return any('시담' in str(item.get(k) or '') for k in keys)

def is_failed_notice(item):
    status = str(item.get('bidNtceSttusNm') or '') + str(item.get('ntceKindNm') or '')
    return any(word in status for word in ('취소', '유찰'))

def work_match(title, bt, lic):
    """Match a notice when any registration or related work-search term matches."""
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

def region_label(regs):
    """Label unrestricted or Gangwon/Yeongwol-eligible regions only."""
    regs = [x.strip() for x in regs if x and x.strip()]
    if not regs or any('전국' in x or '제한없음' in x.replace(' ', '') for x in regs):
        return '전국'
    keep = [x for x in regs if '영월' in x or '강원' in x]
    return ', '.join(sorted({' '.join(x.split()[:2]) for x in keep})) or None


def region_review_label(regs):
    """Return None for non-Gangwon regions so they are hidden unless PDF review approves."""
    regions = [x.strip() for x in regs if x and x.strip()]
    if not regions:
        return '확인필요'
    if any('영월' in x or '강원' in x for x in regions):
        return f"확인필요 ({', '.join(sorted(set(regions)))})"
    return None

def is_open(dt_str):
    c = re.sub(r'[^0-9]', '', str(dt_str or ''))
    try:
        if len(c) >= 12: return datetime.strptime(c[:12], '%Y%m%d%H%M') > NOW
        if len(c) >= 8: return datetime.strptime(c[:8], '%Y%m%d').replace(hour=23, minute=59) > NOW
    except ValueError:
        return False
    return False

def render_notice_eligibility():
    cards = []
    for bno, review in NOTICE_PDF_REVIEWS.items():
        if review.get('status') != 'verified' or not is_open(review.get('bid_deadline')):
            continue
        title = escape(review['title'])
        institution = escape(review['institution'])
        cards.append(
            '<aside class="notice-eligibility" aria-label="공고서 참여 조건">'
            f'<strong>{escape(bno)} · {title}</strong>'
            f'<p>발주기관: {institution}. 일반경쟁이며, 영월 업체는 단독 참여할 수 없습니다. {escape(review["region_rule"])}.</p>'
            f'<p>필수 등록: {escape(review["registration_rule"])}</p>'
            f'<p>{escape(review["profile_note"])} 공동수급협정서 마감: {datetime.strptime(review["agreement_deadline"], "%Y%m%d%H%M").strftime("%Y-%m-%d %H:%M")} · 입찰 마감: {datetime.strptime(review["bid_deadline"], "%Y%m%d%H%M").strftime("%Y-%m-%d %H:%M")}.</p>'
            '</aside>'
        )
    return ''.join(cards)

def render_bid_search_filters():
    return (
        '<section class="bid-search" aria-label="공고 검색 기준">'
        '<strong>공고 검색 기준 (각 항목 OR)</strong>'
        '<label>보유 면허·등록 검색어 '
        '<input id="licenseSearchTerms" type="text" value="전기공사업,기계설비공사업" '
        'aria-label="보유 면허 및 등록 검색어"></label>'
        '<label>관심 공종 키워드 '
        '<input id="workSearchTerms" type="text" value="전기안전관리대행,자동제어,계장,계측,전기공사,기계설비공사,계측제어" '
        'aria-label="관심 공종 키워드"></label>'
        '<button type="button" onclick="applyBidFilters()">적용</button>'
        '<button type="button" class="secondary" onclick="resetBidFilters()">초기화</button>'
        '<small>모든 공고의 참가자격은 변환 PDF 확인 전까지 미확인입니다. 각 행의 “보기”에서 공고서 PDF를 확인하세요. 확인 완료는 실제 공고서 검토 기록이 있는 공고에만 표시합니다. 공종 키워드 일치는 법정 면허·등록 요건 충족을 뜻하지 않습니다.</small>'
        '</section>'
        '<p id="bidFilterEmpty" class="filter-empty" hidden>검색 조건에 맞는 공고가 없습니다.</p>'
    )

def render_bid_filter_script():
    return """
<script>
function normalizeBidSearch(value) {
  return String(value || '').replace(/[^\\uAC00-\\uD7A3A-Za-z0-9]+/g, '').toLowerCase();
}
function applyBidFilters() {
  const registrations = document.getElementById('licenseSearchTerms').value
    .split(',').map(normalizeBidSearch).filter(Boolean);
  const keywords = document.getElementById('workSearchTerms').value
    .split(',').map(normalizeBidSearch).filter(Boolean);
  const rows = Array.from(document.querySelectorAll('#todayBidTable tbody tr'))
    .filter(row => !row.querySelector('.empty'));
  rows.forEach(row => {
    const title = normalizeBidSearch(row.querySelector('[data-label="공고명"]')?.textContent);
    const license = normalizeBidSearch(row.querySelector('[data-label="업종제한"]')?.textContent);
    const registrationMatch = registrations.some(term => {
      if (term === '기계설비공사업') {
        return /기계설비(?:가스)?공사업|기계가스설비공사업/.test(license);
      }
      return license.includes(term);
    });
    const keywordMatch = keywords.some(term => title.includes(term) || license.includes(term));
    const hidden = (registrations.length + keywords.length) > 0 && !registrationMatch && !keywordMatch;
    row.hidden = hidden;
    row.style.display = hidden ? 'none' : '';
  });
  const empty = document.getElementById('bidFilterEmpty');
  if (empty) empty.hidden = rows.length === 0 || !rows.every(row => row.style.display === 'none');
}
function resetBidFilters() {
  document.getElementById('licenseSearchTerms').value = '전기공사업,기계설비공사업';
  document.getElementById('workSearchTerms').value = '전기안전관리대행,자동제어,계장,계측,전기공사,기계설비공사,계측제어';
  applyBidFilters();
}
function highlightNearDeadlines() {
  const now = Date.now();
  document.querySelectorAll('#todayBidTable tbody tr').forEach(row => {
    const cell = row.querySelector('[data-label="마감일시"]');
    const match = cell?.textContent.match(/(\\d{4}-\\d{2}-\\d{2})\\s+(\\d{2}:\\d{2})(?::(\\d{2}))?/);
    if (!match) return;
    const deadline = Date.parse(`${match[1]}T${match[2]}:${match[3] || '00'}+09:00`);
    const remaining = deadline - now;
    if (!Number.isFinite(deadline) || remaining <= 0 || remaining > 86400000) return;
    cell.classList.add('deadline-urgent');
    if (!cell.querySelector('.deadline-urgent-label')) {
      const label = document.createElement('small');
      label.className = 'deadline-urgent-label';
      label.textContent = '마감 임박 (24시간 이내)';
      cell.appendChild(label);
    }
  });
}
highlightNearDeadlines();
applyBidFilters();
</script>
"""

def fetch_notices():
    rgn_map = {}
    rgn_op = 'getBidPblancListInfoPrtcptPsblRgn02'
    for s, e in get_ranges(21):
        for r in call_api(f'{URL_B}/{rgn_op}', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 40):
            bno, rnm = str(r.get('bidNtceNo') or ''), str(r.get('prtcptPsblRgnNm') or '')
            if bno and rnm: rgn_map.setdefault(bno, set()).add(rnm)
    lic_map = {}
    for s, e in get_ranges(21):
        for r in call_api(f'{URL_B}/getBidPblancListInfoLicenseLimit02', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 40):
            names = [str(r.get(k) or '') for k in ('lcnsLmtNm', 'permsnIndstrytyList')]
            lic_map.setdefault(str(r.get('bidNtceNo', '')), set()).update(n for n in names if n)
    rows, seen = list(), set()
    for bt, suffix in (('공사', 'Cnstwk'), ('용역', 'Servc'), ('물품', 'Thng')):
        found, basis = list(), {}
        for s, e in get_ranges(21):
            q = {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}
            for it in call_api(f'{URL_B}/getBidPblancListInfo{suffix}02', q, 30):
                bno, title = str(it.get('bidNtceNo', '')), str(it.get('bidNtceNm', ''))
                if is_failed_notice(it) or not bno or bno in seen or '소방' in title or '산업안전' in title or not work_match(title, bt, lic_map.get(bno)) or not is_open(it.get('bidClseDt')): continue
                diag(f'{bt} 검색어·마감 통과', 1)
                if is_sidam(it): diag('시담 제외', 1); continue
                regions = rgn_map.get(bno, set())
                region = region_label(regions)
                if region is None: region = region_review_label(regions)
                if bno not in rgn_map and rgn_op in FAILED: region = '확인필요'
                review = NOTICE_PDF_REVIEWS.get(bno)
                if review and review.get('status') == 'verified':
                    region = review['region_rule']
                if region is None:
                    continue
                seen.add(bno); found.append((it, region))
            for b in call_api(f'{URL_B}/getBidPblancListInfo{suffix}BsisAmount02', q, 20):
                basis[str(b.get('bidNtceNo', ''))] = b
        for it, region in found:
            bno = str(it.get('bidNtceNo', ''))
            if region in ('전국', '확인필요'):
                before = set(FAILED)
                FAILED.discard(rgn_op)
                again = {str(r.get('prtcptPsblRgnNm') or '') for r in call_api(f'{URL_B}/{rgn_op}', {'inqryDiv': '2', 'bidNtceNo': bno}, 2) if str(r.get('bidNtceNo', bno)) == bno} - {''}
                region = '확인필요' if rgn_op in FAILED else region_label(again)
                FAILED.clear(); FAILED.update(before)
                if region is None: region = region_review_label(again)
            if NOTICE_PDF_REVIEWS.get(bno, {}).get('status') != 'verified':
                status, label, evidence = review_notice(it, SES)
                if status == 'no':
                    DIAG[f'공고서 타지역 제외 {bno}'] = {'항목': f'공고서 타지역 제외 {bno}', '건수': 1, '오류': evidence[:300]}
                    continue
                if status == 'ok':
                    region = f'{label} · 확인'
                    diag('공고서 확인 완료', 1)
                else:
                    diag('공고서 미확인', 1, evidence)
                    if region == '전국':
                        region = '전국 · 미확인'
                    elif region == '확인필요':
                        region = '지역 미확인'
            if region is None or str(region).startswith('확인필요 ('):  # 타 시·도 제한
                diag('타지역 제외', 1)
                continue
            bi = basis.get(bno, {})
            br, pr = pd.to_numeric(bi.get('bssamt') or it.get('bssamt'), errors='coerce'), pd.to_numeric(it.get('presmptPrce'), errors='coerce')
            amt = float(br) if (pd.notna(br) and br > 0) else (round(float(pr) * 1.1) if (pd.notna(pr) and pr > 0) else 0.0)
            lr = pd.to_numeric(it.get('sucsfbidLwltRate'), errors='coerce')
            if pd.isna(lr) or lr <= 0:
                m = re.search(r'(\d{2}(?:\.\d+)?)', str(it.get('sucsfbidMthdNm', '')))
                lr = float(m.group(1)) if m else 88.0
            vals = (pd.to_numeric(bi.get(k), errors='coerce') for k in ('sftyMngcst', 'sftyChckMngcst', 'rtrfundNon', 'mrfnHealthInsrprm', 'npnInsrprm', 'odsnLngtrmrcprInsrprm'))
            aval = sum(float(v) for v in vals if pd.notna(v) and v > 0)
            inst = str(it.get('dminsttNm') or it.get('ntceInsttNm') or '')
            rows.append({'구분': bt, '공고번호': bno, '공고명': str(it.get('bidNtceNm', '')), '수요기관': inst, '업종제한': ', '.join(sorted(lic_map.get(bno, set())))[:150] or '확인 필요', '지역': region, '범위': 3 if any(k in inst for k in ('시', '군', '구', '도', '교육청')) else 2, '기초금액': amt, '하한율': float(lr), 'A값': aval, '마감일시': str(it.get('bidClseDt', '')), 'URL': str(it.get('bidNtceDtlUrl') or G2B_HOME), '상세내용': ''})
    for name, d in DIAG.items():  # 공고서 확인 결과를 실행 기록에 남김
        if name.startswith('공고서'): print(name, d['건수'], d['오류'], flush=True)
    print('지역 API 조회', len(rgn_map), '건', '(실패)' if rgn_op in FAILED else '', flush=True)
    for name, d in DIAG.items():  # 단계별 건수를 실행 기록에 남김
        if not name.startswith('공고서 타지역'):
            print('점검', name, d['건수'], d['오류'], flush=True)
    print('표시 공고', len(rows), '건', flush=True)
    df = pd.DataFrame(rows)
    if df.empty: return df
    df['yw'] = df.apply(lambda x: 0 if '영월' in str(x['수요기관']) + str(x['지역']) + str(x['공고명']) else 1, axis=1)
    return df.sort_values(['yw', '마감일시']).drop(columns=['yw']).reset_index(drop=True)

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
        results = [
            dict(zip(result_headers, row))
            for row in result_rows
        ]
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
        items = call_api(
            f'{URL_S}/{operation}',
            {'inqryDiv': '3', 'inqryBgnDt': date_start, 'inqryEndDt': date_end},
            10,
        )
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
            details = call_api(
                f'{URL_S}/{detail_operation}',
                {
                    'inqryDiv': '2',
                    'bidNtceNo': bid_no,
                    'bidNtceOrd': bid_order or '000',
                },
                2,
            )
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
BACKFILL_MAX_DETAILS = 400  # 한 번 실행당 상세 조회 상한(하루 호출 한도 보호)
BACKFILL_TERMS = ('전기', '기계', '냉난방', '냉온수', '배관', '환기', '보일러', '계측', '계장', '제어')

def backfill_openings(agencies, history, days=BACKFILL_DAYS, max_details=BACKFILL_MAX_DETAILS):
    """오늘 공고의 발주처에 대해 과거 개찰자료를 최신순으로 모은다. 저장된 건은 건너뛴다."""
    norm = lambda v: re.sub(r'\s+', '', str(v or ''))
    wanted = {norm(a) for a in agencies} - {''}
    known = {(str(x.get('공고번호') or ''), str(x.get('공고차수') or '')) for x in history}
    records, used, end = [], 0, NOW.date() - timedelta(days=1)
    first_day = NOW.date() - timedelta(days=days)
    while wanted and end >= first_day and used < max_details and not API_BLOCKED:
        start = max(end - timedelta(days=6), first_day)
        for bid_type, (suffix, detail_operation) in OPENING_ENDPOINTS.items():
            items = call_api(f'{URL_S}/getOpengResultListInfo{suffix}', {
                'inqryDiv': '3', 'inqryBgnDt': start.strftime('%Y%m%d0000'), 'inqryEndDt': end.strftime('%Y%m%d2359')}, 40)
            for item in items:
                bid_no, order = str(item.get('bidNtceNo') or ''), str(item.get('bidNtceOrd') or '')
                title = str(item.get('bidNtceNm') or '')
                agency = str(item.get('dminsttNm') or item.get('ntceInsttNm') or '')
                opened_at = parse_opening_datetime(item.get('opengDt'))
                if (not bid_no or not opened_at or (bid_no, order) in known or norm(agency) not in wanted
                        or not any(k in title for k in BACKFILL_TERMS)
                        or str(item.get('progrsDivCdNm') or '') not in ('', '개찰완료')
                        or used >= max_details):
                    continue
                known.add((bid_no, order))
                used += 1
                for row in call_api(f'{URL_S}/{detail_operation}', {'inqryDiv': '2', 'bidNtceNo': bid_no, 'bidNtceOrd': order or '000'}, 2):
                    if str(row.get('bidNtceNo') or bid_no) != bid_no or str(row.get('bidNtceOrd') or order) != (order or str(row.get('bidNtceOrd') or '')):
                        continue
                    base, price = parse_api_number(row.get('bssamt')), parse_api_number(row.get('plnprc'))
                    if base and price and base > 0 and price > 0:
                        records.append({'공고번호': bid_no, '공고차수': order, '개찰일시': opened_at.strftime('%Y-%m-%d %H:%M:%S'),
                                        '구분': bid_type, '공고명': title, '수요기관': agency, '기초금액': base,
                                        '개찰예정가격': price, '사정율': round(price / base * 100, 4)})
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
        records = (
            json.dumps(item, ensure_ascii=False, separators=(',', ':'))
            for item in history
        )
        history_file.write('[\n' + ',\n'.join(records) + '\n]\n' if history else '[]\n')

def recommendation_rate_for(bid_type, history, as_of_date, institution=''):
    previous_day = as_of_date - timedelta(days=1)
    recent_start = as_of_date - timedelta(days=30)
    samples, agency = [], []
    for item in history:
        opened_at = parse_opening_datetime(item.get('개찰일시'))
        rate = parse_api_number(item.get('사정율'))
        if (
            not opened_at or rate is None or not 80 <= rate <= 120
            or opened_at.date() >= as_of_date
        ):
            continue
        samples.append((opened_at.date(), str(item.get('구분') or ''), rate))
        if (institution and str(item.get('수요기관') or '').replace(' ', '') == institution.replace(' ', '')
                and str(item.get('구분') or '') == bid_type):
            agency.append(rate)

    if agency:  # 동일 발주처 이력이 있으면 우선 사용
        return median(agency), f'동일 발주처 {len(agency)}건', len(agency)

    yesterday = [rate for day, kind, rate in samples if day == previous_day and kind == bid_type]
    if yesterday:
        return median(yesterday), f'전일 {previous_day:%m-%d} {len(yesterday)}건', len(yesterday)

    recent_type = [
        rate for day, kind, rate in samples
        if recent_start <= day < as_of_date and kind == bid_type
    ]
    if recent_type:
        return median(recent_type), f'최근 30일 {bid_type} {len(recent_type)}건', len(recent_type)

    recent_all = [
        rate for day, _, rate in samples
        if recent_start <= day < as_of_date
    ]
    if recent_all:
        return median(recent_all), f'최근 30일 전체 {len(recent_all)}건', len(recent_all)
    return None, '기존 기본 추천율 사용', 0

def build_daily_recommendations(today_df, existing_recommendations, history, as_of_date=None):
    as_of_date = as_of_date or NOW.date()
    recommendations = dict(existing_recommendations or {})
    rates = {
        bid_type: recommendation_rate_for(bid_type, history, as_of_date)
        for bid_type in OPENING_ENDPOINTS
    }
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

    by_type = {}
    for bid_type, (rate, source, count) in rates.items():
        by_type[bid_type] = {
            'rate': rate,
            'source': source,
            'count': count,
        }
    yesterday = as_of_date - timedelta(days=1)
    yesterday_count = sum(
        1 for item in history
        if (parse_opening_datetime(item.get('개찰일시')) and
            parse_opening_datetime(item.get('개찰일시')).date() == yesterday)
    )
    latest_date = max(
        (
            parse_opening_datetime(item.get('개찰일시')).date()
            for item in history
            if parse_opening_datetime(item.get('개찰일시')) and
            parse_opening_datetime(item.get('개찰일시')).date() < as_of_date
        ),
        default=None,
    )
    return recommendations, {
        'as_of_date': yesterday.strftime('%Y-%m-%d'),
        'yesterday_count': yesterday_count,
        'latest_history_date': latest_date.strftime('%Y-%m-%d') if latest_date else None,
        'by_type': by_type,
    }

def render_today_table(df, recommendations=None, recommendation_sources=None):
    recommendations = recommendations or {}
    recommendation_sources = recommendation_sources or {}
    headers = [
        '구분', '공고번호', '공고명', '수요기관', '업종제한',
        '지역', '기초금액', '하한율', 'A값', '1순위 추천 사정율',
        '1순위 추천 투찰가', '마감일시', '링크', '추론근거',
        '공고서 확인', '적격심사'
    ]
    ths = ''.join(f'<th>{escape(h)}</th>' for h in headers)
    trs = []
    if df is None or df.empty:
        if FAILED:
            message = '데이터 수집 오류로 입찰공고를 확인할 수 없습니다. 잠시 후 다시 갱신됩니다.'
        else:
            message = '오늘 진행 중인 입찰공고가 없습니다.'
        trs.append(f'<tr><td colspan="{len(headers)}" class="empty">{escape(message)}</td></tr>')
    else:
        ordered_rows = sorted(
            df.iterrows(),
            key=lambda item: deadline_sort_key(item[1].get('마감일시'))
        )
        for _, r in ordered_rows:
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
            recommendation = recommendations.get(bno, {})
            review = NOTICE_PDF_REVIEWS.get(bno, {})
            pdf_verified = review.get('status') == 'verified'
            verified_note = ''
            if pdf_verified:
                reg = review['region_rule']
                verified_note = (
                    f'<small class="review-summary">PDF 기준 등록요건: '
                    f'{escape(review["registration_rule"])} {escape(review["profile_note"])}</small>'
                )
            region_review = (
                '<small class="region-review">공고서 변환 PDF 개별 확인 필요</small>'
                if not pdf_verified and ('확인필요' in reg or '확인 필요' in reg) else
                '<small class="region-verified">공고서 변환 PDF 확인</small>' if verified_note else ''
            )
            pdf_status = (
                '<span class="notice-pdf-status notice-pdf-verified">PDF 확인완료</span>'
                if pdf_verified else
                '<span class="notice-pdf-status notice-pdf-verified" title="공고서 지역 문구 자동 판정">확인</span>'
                if '· 확인' in reg else
                '<span class="notice-pdf-status notice-pdf-pending" title="공고서 원문 PDF 미검토">'
                '미확인</span>'
            )
            inline_recommendation = ''
            if recommendation.get('rate') is not None and recommendation.get('amount') is not None:
                inline_recommendation = (
                    f'<small class="recommendation-inline">1순위 추천 '
                    f'{float(recommendation["rate"]):.4f}% · {fmt_num(recommendation["amount"])}원</small>'
                )
            recommended_rate = (
                f'{float(recommendation["rate"]):.4f}'
                if recommendation.get('rate') is not None else ''
            )
            recommended_amount = (
                f'{float(recommendation["amount"]):.0f}'
                if recommendation.get('amount') is not None else ''
            )
            recommendation_source = str(
                (recommendation_sources.get(bt) or {}).get('source') or ''
            )
            inference_button = (
                f'<button type="button" class="btn-inference" '
                f'data-bid-no="{escape(bno)}" data-type="{escape(bt)}" '
                f'data-title="{escape(title)}" data-institution="{escape(inst)}" '
                f'data-license="{escape(lic)}" data-region="{escape(reg)}" '
                f'data-base="{amt:.0f}" data-lower-rate="{lr:.3f}" '
                f'data-a-value="{aval:.0f}" data-recommended-rate="{recommended_rate}" '
                f'data-recommended-amount="{recommended_amount}" '
                f'data-recommendation-source="{escape(recommendation_source)}" '
                f'data-deadline="{escape(due)}">추론</button>'
            )
            btn = (
                f'<button type="button" class="btn-qual" '
                f'data-bno="{escape(bno)}" '
                f'data-type="{escape(bt)}" '
                f'data-title="{escape(title)}" '
                f'data-inst="{escape(inst)}" '
                f'data-lic="{escape(lic)}" '
                f'data-region="{escape(reg)}" '
                f'data-base="{amt:.0f}" '
                f'data-low="{lr:.3f}" '
                f'data-a="{aval:.0f}" '
                f'onclick="openQualModal(this)">적격심사</button>'
            )
            cells = [
                f'<td data-label="{escape(headers[0])}">{escape(bt)}</td>',
                f'<td data-label="{escape(headers[1])}">{escape(bno)}</td>',
                f'<td class="title" data-label="{escape(headers[2])}">{escape(title)}{inline_recommendation}{verified_note}</td>',
                f'<td data-label="{escape(headers[3])}">{escape(inst)}</td>',
                f'<td class="license" data-label="{escape(headers[4])}">{escape(lic)}</td>',
                f'<td data-label="{escape(headers[5])}">{escape(reg)}{region_review}</td>',
                f'<td class="num" data-label="{escape(headers[6])}">{fmt_num(amt)}</td>',
                f'<td class="num" data-label="{escape(headers[7])}">{lr:.2f}%</td>',
                f'<td class="num" data-label="{escape(headers[8])}">{fmt_num(aval)}</td>',
                f'<td class="num" data-label="{escape(headers[9])}">{float(recommendation["rate"]):.4f}%</td>' if recommendation.get('rate') is not None else f'<td class="num" data-label="{escape(headers[9])}">-</td>',
                f'<td class="num" data-label="{escape(headers[10])}">{fmt_num(recommendation["amount"])}</td>' if recommendation.get('amount') is not None else f'<td class="num" data-label="{escape(headers[10])}">-</td>',
                f'<td data-label="{escape(headers[11])}">{escape(due)}</td>',
                f'<td data-label="{escape(headers[12])}"><a href="{escape(url)}" target="_blank" rel="noopener">보기</a></td>',
                f'<td class="action-cell" data-label="{escape(headers[13])}">{inference_button}</td>',
                f'<td class="notice-pdf-status-cell" data-label="{escape(headers[14])}">{pdf_status}</td>',
                f'<td class="action-cell" data-label="{escape(headers[15])}">{btn}</td>',
            ]
            trs.append('<tr>' + ''.join(cells) + '</tr>')
    return (
        '<div class="table-scroll bid-list-scroll"><table id="todayBidTable" class="bid-table">'
        f'<thead><tr>{ths}</tr></thead>'
        f'<tbody>{"".join(trs)}</tbody>'
        '</table></div>'
    )

def render_notice_pdf_summary(df):
    bid_numbers = {
        str(value).strip()
        for value in (df['공고번호'].dropna() if df is not None and not df.empty and '공고번호' in df else [])
        if str(value).strip()
    }
    verified = sum(
        1 for bid_number in bid_numbers
        if NOTICE_PDF_REVIEWS.get(bid_number, {}).get('status') == 'verified'
        or (df['지역'][df['공고번호'].astype(str).str.strip() == bid_number].astype(str).str.contains('· 확인').any() if '지역' in df else False)
    )
    pending = len(bid_numbers) - verified
    return (
        '<aside id="noticePdfReviewSummary" class="notice-pdf-summary" '
        'aria-label="공고서 PDF 확인 현황">'
        f'<strong>공고서(변환 PDF) 확인 현황: {verified}/{len(bid_numbers)}건 완료</strong>'
        f'<span>미확인 {pending}건은 참가자격을 아직 검토하지 않았습니다. 각 공고의 “보기”에서 PDF를 확인하고, 실제 검토 기록이 등록된 경우에만 완료로 표시합니다.</span>'
        '</aside>'
    )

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
    recommended_results = [
        item for item in results
        if str(item.get('추천내역') or '').strip() not in ('', '-')
    ]
    hit_results = [
        item for item in recommended_results
        if '적중' in str(item.get('적중결과') or '')
    ]
    headers = ('개찰일시', '구분', '공고명', '수요기관', '기초금액', '개찰예정가격', '실제 사정율', '추천 내역', '근접도', '1순위 적중')
    rows = []
    first_rank_hits = [
        item for item in recommended_results
        if '1순위' in str(item.get('적중결과') or '') and '적중' in str(item.get('적중결과') or '')
    ]
    near_hits = [
        item for item in recommended_results
        if '근접' in str(item.get('적중결과') or '')
    ]
    if recommended_results:
        hit_rate = len(hit_results) / len(recommended_results) * 100
        first_rank_rate = len(first_rank_hits) / len(recommended_results) * 100
        summary = (
            '<div class="recommendation-summary" aria-label="추천 적중 통계">'
            f'<strong>개찰 완료 추천 {len(recommended_results)}건 · '
            f'추천 적중 {len(hit_results)}건 ({hit_rate:.1f}%)</strong>'
            f'<small>1순위 적중 {len(first_rank_hits)}건 ({first_rank_rate:.1f}%) · '
            f'근접 {len(near_hits)}건</small></div>'
        )
    else:
        summary = (
            '<div class="recommendation-summary" aria-label="추천 적중 통계">'
            '적중률을 계산할 개찰 완료 추천 결과가 없습니다.</div>'
        )
    for item in first_rank_hits[:30]:
        cells = (
            item.get('개찰일시', ''),
            item.get('구분', ''),
            item.get('공고명', ''),
            item.get('수요기관', ''),
            fmt_num(item.get('기초금액')),
            fmt_num(item.get('개찰예정가격')),
            f'{float(item["사정율"]):.4f}%' if item.get('사정율') is not None else '-',
            item.get('추천내역', '-'),
            result_proximity(item),
            item.get('적중결과', '-'),
        )
        rows.append('<tr>' + ''.join(
            f'<td data-label="{escape(header)}">{escape(str(value or "-"))}</td>'
            for header, value in zip(headers, cells)
        ) + '</tr>')
    if not rows:
        rows.append(f'<tr><td colspan="{len(headers)}" class="empty">1순위 적중 결과가 없습니다.</td></tr>')
    ths = ''.join(f'<th>{escape(header)}</th>' for header in headers)
    return (
        summary + '<div class="table-scroll"><table id="openingResultsTable" class="bid-table"><thead><tr>' + ths + '</tr></thead><tbody>'
        + ''.join(rows) + '</tbody></table></div>'
    )

QUAL_MODAL_ASSET = """
<style>
.btn-qual{background:#1d4ed8;color:#fff;border:none;border-radius:6px;padding:5px 10px;font-size:12px;font-weight:600;cursor:pointer;white-space:nowrap}
.btn-qual:hover{background:#1e40af}
.qual-backdrop{display:none;position:fixed;inset:0;background:rgba(15,23,42,.55);z-index:9999;align-items:center;justify-content:center;padding:16px}
.qual-backdrop.open{display:flex}
.qual-modal{background:#fff;color:#0f172a;width:100%;max-width:620px;border-radius:12px;box-shadow:0 20px 50px rgba(0,0,0,.28);overflow:hidden;font-family:system-ui,-apple-system,sans-serif}
.qual-head{display:flex;justify-content:space-between;align-items:center;padding:14px 18px;background:#0f172a;color:#fff}
.qual-head h3{margin:0;font-size:16px}
.qual-close{background:transparent;border:none;color:#cbd5e1;font-size:22px;cursor:pointer;line-height:1}
.qual-body{padding:18px;display:grid;gap:14px;max-height:80vh;overflow-y:auto}
.qual-meta{background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:12px;font-size:13px;line-height:1.55}
.qual-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.qual-field label{display:block;font-size:12px;color:#475569;margin-bottom:4px;font-weight:600}
.qual-field input,.qual-field select,.qual-field textarea{width:100%;box-sizing:border-box;padding:8px 10px;border:1px solid #cbd5e1;border-radius:6px;font-size:14px}
.qual-field textarea{min-height:100px;resize:vertical;font-family:inherit}
.qual-history-status{display:block;margin-top:5px;font-size:11px;color:#64748b}
.qual-verdict{padding:14px;border-radius:8px;border:1px solid #cbd5e1;background:#f8fafc}
.qual-verdict.pass{background:#ecfdf5;border-color:#10b981;color:#065f46}
.qual-verdict.warn{background:#fffbeb;border-color:#f59e0b;color:#92400e}
.qual-verdict.fail{background:#fef2f2;border-color:#ef4444;color:#991b1b}
.qual-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-top:10px}
.qual-metric{background:rgba(255,255,255,.85);border-radius:6px;padding:8px;font-size:12px}
.qual-metric strong{display:block;font-size:15px;margin-top:2px}
.qual-foot{display:flex;justify-content:flex-end;gap:8px;padding:12px 18px;border-top:1px solid #e2e8f0;background:#f8fafc}
.qual-btn{padding:8px 14px;border-radius:6px;border:1px solid #cbd5e1;background:#fff;cursor:pointer;font-size:13px;font-weight:600}
.qual-btn.primary{background:#1d4ed8;color:#fff;border-color:#1d4ed8}
</style>
<div id="qualModalBackdrop" class="qual-backdrop" onclick="if(event.target===this)closeQualModal()">
  <div class="qual-modal" role="dialog" aria-modal="true" aria-labelledby="qualModalTitle">
    <div class="qual-head">
      <h3 id="qualModalTitle">적격심사 자동 판정</h3>
      <button type="button" class="qual-close" onclick="closeQualModal()" aria-label="닫기">&times;</button>
    </div>
    <div class="qual-body">
      <div id="qualMeta" class="qual-meta"></div>
      <div class="qual-grid">
        <div class="qual-field">
          <label for="qualAssessRate">예정가격 사정율 (%)</label>
          <input type="number" id="qualAssessRate" step="0.01" value="99.80" oninput="syncBidFromRate()">
        </div>
        <div class="qual-field">
          <label for="qualBidAmt">투찰금액 (원)</label>
          <input type="number" id="qualBidAmt" step="1000" oninput="syncRateFromBid()">
        </div>
        <div class="qual-field">
          <label for="qualPerfScore">수행능력·경영상태 점수 (환산)</label>
          <input type="number" id="qualPerfScore" step="0.5" min="0" max="60" value="42.0" oninput="runQualJudge()">
        </div>
        <div class="qual-field">
          <label for="qualRegionBonus">지역업체 참여 가점</label>
          <select id="qualRegionBonus" onchange="runQualJudge()">
            <option value="auto">공고 지역 자동 반영</option>
            <option value="3">강원/영월 단독·주관 (+3.0)</option>
            <option value="1.5">공동수급 참여 (+1.5)</option>
            <option value="0">가점 없음 (0.0)</option>
          </select>
        </div>
      </div>
      <div class="qual-field">
        <label for="qualCompanyHistory">회사 이력 및 주요 실적</label>
        <textarea id="qualCompanyHistory" rows="4" maxlength="3000" placeholder="회사 연혁, 주요 실적, 보유 인증·면허 등을 입력하세요." oninput="saveCompanyHistory()"></textarea>
        <small id="qualCompanyHistoryStatus" class="qual-history-status">입력 내용은 이 브라우저에 자동 저장됩니다.</small>
      </div>
      <div id="qualVerdict" class="qual-verdict"></div>
    </div>
    <div class="qual-foot">
      <button type="button" class="qual-btn" onclick="applyLowLimitBid()">하한율 투찰금액 적용</button>
      <button type="button" class="qual-btn primary" onclick="closeQualModal()">확인</button>
    </div>
  </div>
</div>
<script>
let QUAL_CTX = null;
const QUAL_COMPANY_HISTORY_KEY = 'gangwonBidCompanyHistory';
const fmtKRW = n => Math.round(Number(n || 0)).toLocaleString('ko-KR') + '원';

function loadCompanyHistory() {
  const status = document.getElementById('qualCompanyHistoryStatus');
  try {
    document.getElementById('qualCompanyHistory').value =
      localStorage.getItem(QUAL_COMPANY_HISTORY_KEY) || '';
  } catch (error) {
    status.textContent = '저장된 회사 이력을 불러오지 못했습니다.';
    console.error('회사 이력 불러오기 실패', error);
  }
}

function saveCompanyHistory() {
  const status = document.getElementById('qualCompanyHistoryStatus');
  try {
    localStorage.setItem(
      QUAL_COMPANY_HISTORY_KEY,
      document.getElementById('qualCompanyHistory').value
    );
    status.textContent = '입력 내용이 이 브라우저에 저장되었습니다.';
  } catch (error) {
    status.textContent = '저장하지 못했습니다. 브라우저 저장공간을 확인하세요.';
    console.error('회사 이력 저장 실패', error);
  }
}

function openQualModal(btn) {
  QUAL_CTX = {
    bno: btn.dataset.bno || '',
    type: btn.dataset.type || '',
    title: btn.dataset.title || '',
    inst: btn.dataset.inst || '',
    lic: btn.dataset.lic || '',
    region: btn.dataset.region || '',
    base: Number(btn.dataset.base || 0),
    lowRate: Number(btn.dataset.low || 88),
    aVal: Number(btn.dataset.a || 0)
  };
  document.getElementById('qualMeta').innerHTML =
    `<div><strong>[${QUAL_CTX.type}] ${QUAL_CTX.bno}</strong> · ${QUAL_CTX.title}</div>` +
    `<div>기관: ${QUAL_CTX.inst} | 지역: ${QUAL_CTX.region} | 업종: ${QUAL_CTX.lic}</div>` +
    `<div>기초금액: <strong>${fmtKRW(QUAL_CTX.base)}</strong> | 낙찰하한율: <strong>${QUAL_CTX.lowRate.toFixed(2)}%</strong> | A값: <strong>${fmtKRW(QUAL_CTX.aVal)}</strong></div>`;
  loadCompanyHistory();
  document.getElementById('qualAssessRate').value = '99.80';
  applyLowLimitBid();
  document.getElementById('qualModalBackdrop').classList.add('open');
}

function closeQualModal() {
  document.getElementById('qualModalBackdrop').classList.remove('open');
}

function calcEstPrice() {
  const rate = Number(document.getElementById('qualAssessRate').value || 100) / 100;
  const base = QUAL_CTX ? QUAL_CTX.base : 0;
  const aVal = QUAL_CTX ? QUAL_CTX.aVal : 0;
  if (aVal > 0 && base > aVal) {
    return aVal + (base - aVal) * rate;
  }
  return base * rate;
}

function applyLowLimitBid() {
  if (!QUAL_CTX) return;
  const est = calcEstPrice();
  const aVal = QUAL_CTX.aVal;
  const lr = QUAL_CTX.lowRate / 100;
  const bid = (aVal > 0 && est > aVal) ? (aVal + (est - aVal) * lr) : (est * lr);
  document.getElementById('qualBidAmt').value = Math.round(bid);
  runQualJudge();
}

function syncBidFromRate() { applyLowLimitBid(); }

function syncRateFromBid() {
  const est = calcEstPrice();
  const bid = Number(document.getElementById('qualBidAmt').value || 0);
  if (est > 0 && bid > 0) {
    const rate = (bid / est) * 100;
    if (rate > 50 && rate < 120) {
      QUAL_CTX.lowRate = Number(rate.toFixed(3));
    }
  }
  runQualJudge();
}

function runQualJudge() {
  if (!QUAL_CTX) return;
  const est = calcEstPrice();
  const bid = Number(document.getElementById('qualBidAmt').value || 0);
  const perf = Number(document.getElementById('qualPerfScore').value || 0);
  const rMode = document.getElementById('qualRegionBonus').value;
  let rBonus = 0;
  if (rMode === 'auto') {
    if (QUAL_CTX.region.includes('영월')) rBonus = 3.0;
    else if (QUAL_CTX.region.includes('강원')) rBonus = 1.5;
  } else {
    rBonus = Number(rMode);
  }
  const bidRate = est > 0 ? (bid / est) * 100 : 0;
  const cutoff = QUAL_CTX.type === '공사' ? 95.0 : 85.0;
  const priceScore = Math.max(0, Math.min(45, 35 + (bidRate - QUAL_CTX.lowRate) * 2.5));
  const total = Math.min(100, priceScore + perf + rBonus);

  let cls = 'pass', label = '적격 통과 유력';
  if (bidRate < QUAL_CTX.lowRate - 0.05) {
    cls = 'fail'; label = '하한율 미달 (자동 탈락 주의)';
  } else if (total < cutoff) {
    cls = 'warn'; label = `기준점(${cutoff.toFixed(1)}점) 미달 가능성`;
  }

  const box = document.getElementById('qualVerdict');
  box.className = `qual-verdict ${cls}`;
  box.innerHTML =
    `<div><strong>자동 판정: ${label}</strong> (예정가격 환산 ${fmtKRW(est)})</div>` +
    `<div class="qual-metrics">` +
      `<div class="qual-metric">투찰률(대비 예가)<strong>${bidRate.toFixed(2)}%</strong></div>` +
      `<div class="qual-metric">지역가점 반영<strong>+${rBonus.toFixed(1)}점</strong></div>` +
      `<div class="qual-metric">예상 총점<strong>${total.toFixed(1)}점</strong></div>` +
    `</div>`;
}
</script>
"""

def render_update_banner(recommendation_info=None, updated_at=None, active_types=None):
    updated_at = updated_at or NOW
    timestamp = updated_at.strftime('%Y-%m-%d %H:%M KST')
    recommendation_info = recommendation_info or {}
    by_type = recommendation_info.get('by_type') or {}
    active_types = active_types or tuple(by_type)
    sources = [
        f'{escape(bid_type)}: {escape(by_type[bid_type]["source"])}'
        for bid_type in active_types
        if bid_type in by_type
    ]
    source_text = ' · '.join(sources) or '기존 기본 추천율 사용'
    previous_date = escape(str(recommendation_info.get('as_of_date') or '전일'))
    latest_date = recommendation_info.get('latest_history_date')
    if recommendation_info.get('yesterday_count'):
        opening_text = (
            f'전일({previous_date}) 개찰 예정가격 자료 '
            f'{int(recommendation_info["yesterday_count"])}건 반영'
        )
    elif latest_date:
        opening_text = f'전일 자료 없음 · 최근 개찰 기록 {escape(str(latest_date))} 기준'
    else:
        opening_text = '개찰 이력 부족 · 기존 기본 추천율 사용'
    return (
        '<aside class="site-update" aria-label="사이트 및 추천금액 업데이트 정보">'
        f'<strong>마지막 업데이트: {escape(timestamp)}</strong>'
        f'<p>추천 기준: {opening_text}</p>'
        f'<small>공종별 사정율 자료: {source_text}. 전일 동일 공종의 예정가격/기초금액 비율 중앙값을 우선 사용하고, 표본이 없으면 최근 30일 중앙값을 사용합니다. 추천금액은 하한율과 A값을 반영한 참고치이며 낙찰을 보장하지 않습니다.</small>'
        '</aside>'
    )

def render_recommendation_method():
    return (
        '<details class="recommendation-method" open>'
        '<summary>1순위 추천금액 산출 조건</summary>'
        '<ol>'
        '<li>전일 개찰 완료된 같은 구분(공사·용역·물품)의 예정가격 ÷ 기초금액 × 100 비율의 중앙값을 추천 사정율로 사용합니다.</li>'
        '<li>전일 같은 구분의 자료가 없으면 최근 30일 같은 구분의 중앙값, 그마저 없으면 최근 30일 전체 중앙값을 사용합니다. 이력이 없으면 기존 공고별 추천율, 없을 경우 기본 99.4607%를 사용합니다.</li>'
        '<li>예정가격 추정액 = 기초금액 × 추천 사정율 ÷ 100입니다. 투찰 추천가는 A값이 예정가격 추정액보다 작으면 A값 + (예정가격 추정액 − A값) × 하한율 ÷ 100, A값이 없거나 예정가격 추정액 이상이면 예정가격 추정액 × 하한율 ÷ 100으로 계산하고 원 단위 반올림합니다.</li>'
        '<li>개찰 자료를 이용한 참고 계산이며 낙찰을 보장하지 않습니다. 추천율 보정은 실제 추천과 1순위 결과가 충분히 쌓인 뒤 검증합니다. 공고별 참가자격은 변환 PDF를 확인하기 전까지 미확인입니다.</li>'
        '</ol>'
        '</details>'
    )

def build_html(today_df, recommendations=None, results=None, recommendation_info=None, updated_at=None):
    recommendation_info = recommendation_info or {}
    table_html = render_today_table(
        today_df, recommendations, recommendation_info.get('by_type', {})
    )
    notice_pdf_summary = render_notice_pdf_summary(today_df)
    results_html = render_opening_results(results or [])
    active_types = tuple(
        sorted({str(value) for value in today_df['구분'].dropna()})
    ) if today_df is not None and not today_df.empty and '구분' in today_df else ()
    update_banner = render_update_banner(recommendation_info, updated_at, active_types)
    recommendation_method = render_recommendation_method()
    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>강원 입찰공고 현황</title>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;margin:0;padding:10px;box-sizing:border-box;width:100%;color:#0f172a;background:#f8fafc}}
.table-scroll{{width:100%;max-width:100%;overflow-x:auto;margin-bottom:18px}}
.bid-list-scroll{{max-height:68vh;overflow:auto;overscroll-behavior:contain}}
.bid-table{{width:100%;min-width:1200px;table-layout:fixed;border-collapse:collapse;background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.08)}}
.bid-table th,.bid-table td{{border:1px solid #e2e8f0;padding:8px 7px;font-size:16px;vertical-align:middle;overflow-wrap:anywhere}}
.bid-table th{{background:#0f172a;color:#fff;text-align:left;white-space:normal}}
#todayBidTable thead th{{position:sticky;top:0;z-index:3}}
.bid-table td.num{{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}}
.bid-table td.license{{font-size:14px;line-height:1.4;overflow-wrap:anywhere}}
.bid-table td.action-cell{{text-align:center;white-space:nowrap}}
.bid-table td.empty{{text-align:center;padding:24px;color:#64748b}}
.recommendation-inline{{display:block;margin-top:3px;color:#1d4ed8;font-weight:600;white-space:normal}}
.recommendation-summary{{margin:0 0 10px;padding:12px 14px;border-left:4px solid #2563eb;border-radius:6px;background:#eff6ff;color:#0f172a;font-size:16px;line-height:1.45}}
.recommendation-summary strong{{display:block;font-size:18px}}
.recommendation-summary small{{display:block;margin-top:4px;color:#475569;font-size:14px;font-weight:600}}
.site-update{{margin:0 0 14px;padding:12px 14px;border:1px solid #cbd5e1;border-left:5px solid #0f766e;border-radius:8px;background:#fff;font-size:15px;line-height:1.5}}
.site-update strong{{display:block;color:#0f172a;font-size:17px}}
.site-update p{{margin:4px 0}}
.site-update small{{display:block;color:#475569;font-size:13px}}
.recommendation-method{{margin:0 0 14px;padding:10px 14px;border:1px solid #cbd5e1;border-radius:8px;background:#fff;color:#334155;font-size:14px;line-height:1.5}}
.recommendation-method summary{{color:#0f172a;font-size:16px;font-weight:700;cursor:pointer}}
.recommendation-method ol{{margin:8px 0 0;padding-left:22px}}
.recommendation-method li{{margin:4px 0}}
.deadline-urgent{{background:#fef2f2!important;color:#991b1b!important;border-color:#ef4444!important;font-weight:800}}
.deadline-urgent-label{{display:block;margin-top:4px;padding:2px 5px;border-radius:4px;background:#fee2e2;color:#991b1b;font-size:13px;font-weight:800}}
#todayBidTable th:nth-child(1),#todayBidTable td:nth-child(1),
#todayBidTable th:nth-child(2),#todayBidTable td:nth-child(2),
#todayBidTable th:nth-child(9),#todayBidTable td:nth-child(9),
#todayBidTable th:nth-child(10),#todayBidTable td:nth-child(10),
#todayBidTable th:nth-child(11),#todayBidTable td:nth-child(11),
#openingResultsTable th:nth-child(2),#openingResultsTable td:nth-child(2){{display:none}}
#todayBidTable th:nth-child(3){{width:21%}} #todayBidTable th:nth-child(4){{width:12%}}
#todayBidTable th:nth-child(5){{width:12%}} #todayBidTable th:nth-child(6){{width:8%}}
#todayBidTable th:nth-child(7){{width:10%}} #todayBidTable th:nth-child(8){{width:7%}}
#todayBidTable th:nth-child(12){{width:9%}} #todayBidTable th:nth-child(13){{width:4%}}
#todayBidTable th:nth-child(14){{width:8%}} #todayBidTable th:nth-child(15){{width:8%}}
#todayBidTable th:nth-child(16){{width:6%}}
.btn-inference{{padding:5px 9px;border:1px solid #0f766e;border-radius:6px;background:#0f766e;color:#fff;font-size:13px;font-weight:700;cursor:pointer;white-space:nowrap}}
.btn-inference:hover{{background:#115e59}}
.btn-inference:disabled{{opacity:.65;cursor:wait}}
.inference-unavailable{{color:#64748b;font-size:12px}}
.notice-pdf-summary{{display:flex;flex-wrap:wrap;gap:4px 12px;align-items:baseline;margin:0 0 10px;padding:10px 12px;border:1px solid #f59e0b;border-left:5px solid #d97706;border-radius:7px;background:#fffbeb;color:#78350f;font-size:14px;line-height:1.45}}
.notice-pdf-summary strong{{font-size:15px}}
.notice-pdf-status-cell{{text-align:center}}
.notice-pdf-status{{display:inline-block;padding:3px 6px;border-radius:5px;font-size:12px;font-weight:700;white-space:nowrap}}
.notice-pdf-pending{{background:#fff7ed;color:#b45309}}
.notice-pdf-verified{{background:#f0fdf4;color:#15803d}}
#openingResultsTable th:nth-child(1){{width:11%}} #openingResultsTable th:nth-child(3){{width:22%}}
#openingResultsTable th:nth-child(4){{width:14%}} #openingResultsTable th:nth-child(5){{width:10%}}
#openingResultsTable th:nth-child(6){{width:10%}} #openingResultsTable th:nth-child(7){{width:8%}}
#openingResultsTable th:nth-child(8){{width:11%}} #openingResultsTable th:nth-child(9){{width:7%}}
#openingResultsTable th:nth-child(10){{width:7%}}
.bid-search{{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;margin:-8px 0 14px;padding:12px;border:1px solid #cbd5e1;border-radius:8px;background:#fff;font-size:14px}}
.bid-search label{{display:flex;gap:6px;align-items:center;flex-wrap:wrap}}
.bid-search input{{min-width:220px;max-width:100%;padding:7px 8px;border:1px solid #94a3b8;border-radius:5px;font:inherit}}
.bid-search button{{padding:7px 12px;border:1px solid #1d4ed8;border-radius:5px;background:#1d4ed8;color:#fff;font:inherit;cursor:pointer}}
.bid-search button.secondary{{background:#fff;color:#1d4ed8}}
.bid-search small{{flex-basis:100%;color:#475569}}
.filter-empty{{padding:12px;color:#64748b;text-align:center}}
.region-review{{display:block;margin-top:4px;color:#b45309;font-weight:700}}
.region-verified{{display:block;margin-top:4px;color:#15803d;font-weight:700}}
.review-summary{{display:block;margin-top:6px;color:#334155;font-size:13px;line-height:1.45;white-space:normal}}
.notice-eligibility{{display:block;margin:-8px 0 14px;padding:12px 14px;border:1px solid #f59e0b;border-left:5px solid #d97706;border-radius:8px;background:#fffbeb;font-size:14px;line-height:1.5}}
.notice-eligibility p{{margin:6px 0 0}}
@media(max-width:760px){{
  body{{padding:8px}}
  .table-scroll{{overflow:visible}}
  .bid-list-scroll{{max-height:none}}
  .bid-table,.bid-table tbody,.bid-table tr,.bid-table td{{display:block}}
  .bid-table{{table-layout:auto;min-width:0}}
  .bid-table thead{{display:none}}
  .bid-table tbody{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:10px}}
  .bid-table tr{{border:1px solid #cbd5e1;border-radius:8px;overflow:hidden}}
  .bid-table td{{display:grid;grid-template-columns:minmax(82px,32%) minmax(0,1fr);gap:8px;text-align:left!important;white-space:normal;border:0;border-bottom:1px solid #e2e8f0;padding:8px 9px;font-size:15px}}
  .bid-table td::before{{content:attr(data-label);font-weight:600;color:#475569}}
  .bid-table td.title{{display:block}}
  .bid-table td.title::before{{display:block;margin-bottom:3px}}
  .bid-table td.empty{{display:block}}
  .bid-search{{display:grid;grid-template-columns:1fr;gap:8px;margin:0 0 12px}}
  .bid-search label{{display:grid;grid-template-columns:1fr;align-items:stretch}}
  .bid-search input{{width:100%;min-width:0;box-sizing:border-box}}
  .recommendation-summary{{padding:10px 12px;font-size:15px}}
  .recommendation-summary strong{{font-size:16px}}
  .recommendation-summary small{{font-size:13px}}
  .recommendation-method{{padding:9px 11px;font-size:13px}}
  .recommendation-method summary{{font-size:15px}}
}}
</style>
</head>
<body>
{update_banner}
{recommendation_method}
<h2>오늘의 입찰공고</h2>
{render_notice_eligibility()}
{render_bid_search_filters()}
{notice_pdf_summary}
{table_html}
<h2>최근 개찰 결과 및 추천 적중</h2>
{results_html}
{QUAL_MODAL_ASSET}
{render_bid_filter_script()}
<script src="excel_export.js" defer></script>
</body>
</html>
"""

def main():
    global API_BLOCKED
    recommendations, results = load_report_data()
    df = fetch_notices()
    FAILED.discard('getBidPblancListInfoPrtcptPsblRgn02')
    if FAILED:
        for name in sorted(FAILED):
            print('실패한 API:', name, '|', DIAG.get(name, {}).get('오류') or '목록이 잘렸거나 오류 내용 없음', flush=True)
        raise RuntimeError('나라장터 API 수집에 실패하여 index.html을 기존 버전으로 보존합니다.')
    yesterday_openings = fetch_yesterday_openings()
    if FAILED:
        raise RuntimeError('전일 개찰자료 수집에 실패하여 기존 페이지와 추천금액을 보존합니다.')
    opening_history = merge_openings_history(load_openings_history(), yesterday_openings)
    # 180일 보충은 부가 기능이므로 실패해도 홈페이지 갱신은 계속한다
    API_BLOCKED = False
    agencies = set(df['수요기관'].dropna().astype(str)) if not df.empty and '수요기관' in df else set()
    backfilled = backfill_openings(agencies, opening_history) if agencies else []
    FAILED.clear()
    opening_history = merge_openings_history(opening_history, backfilled)
    if yesterday_openings or backfilled:
        save_openings_history(opening_history)
    recommendations, recommendation_info = build_daily_recommendations(
        df, recommendations, opening_history
    )
    updated_at = datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)
    html = build_html(df, recommendations, results, recommendation_info, updated_at)
    with open('index.html', 'w', encoding='utf-8') as f:
        f.write(html)
    print(
        f'Wrote index.html at {updated_at:%Y-%m-%d %H:%M} KST; '
        f'yesterday opening records: {len(yesterday_openings)}',
        flush=True,
    )
if __name__ == '__main__':
    main()
