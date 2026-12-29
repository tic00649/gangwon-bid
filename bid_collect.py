"""입찰공고 수집·판정. 기준은 이 파일 한 곳에만 둔다. (m = build_bid_site 모듈)"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
from html import escape, unescape
import json
from pathlib import Path
import re
import time
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

import pandas as pd
from openpyxl import load_workbook
from notice_review import review_notice

UNVERIFIED = []  # 지역을 확인하지 못한 공고(목록에는 넣지 않고 따로 안내)
UA = {'User-Agent': 'Mozilla/5.0'}
COMPANY_AREAS = ('강원', '강원도', '강원특별자치도')
OTHER_REGION_MARKERS = (
    '서울', '부산', '대구', '인천', '광주', '대전', '울산', '세종',
    '경기', '경기도', '충북', '충남', '충청남도', '충청북도', '전북', '전남', '전라남도', '전라북도',
    '경북', '경남', '경상북도', '경상남도', '제주', '부여', '해남', '목포', '여수', '순천', '나주', '광양',
    '가평', '포천', '남양주', '양주', '의정부', '전남광주통합특별시', '동하수산',
)
GANGWON_OTHER_SIGUNGU = (
    '춘천시', '원주시', '강릉시', '동해시', '태백시', '속초시', '삼척시',
    '홍천군', '횡성군', '평창군', '정선군', '철원군', '화천군', '양구군', '인제군', '고성군', '양양군',
)

CACHE_DIR = Path('.cache')
SEEN_BIDS_PATH = CACHE_DIR / 'seen_bids.json'
NOTICE_CACHE_PATH = CACHE_DIR / 'notice_cache.json'
D2B_AREA_CACHE_PATH = CACHE_DIR / 'd2b_area_cache.json'
AREA_SNAP_PATH = CACHE_DIR / 'areas_snapshot.json'
LIC_SNAP_PATH = CACHE_DIR / 'licenses_snapshot.json'
DEFAULT_TTL_SECONDS = 24 * 3600


def squash(v):
    return re.sub(r'\s+', '', str(v or ''))


def _load_json(path):
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return {}


def _save_json(path, data):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def _load_excel_snapshots():
    area_map, lic_map = {}, {}
    path = Path('latest_bid_report.xlsx')
    if not path.exists():
        return area_map, lic_map
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            if '오늘의_입찰공고' in wb.sheetnames:
                ws = wb['오늘의_입찰공고']
                rows = ws.iter_rows(values_only=True)
                headers = next(rows, None) or ()
                idx = {str(h): i for i, h in enumerate(headers)}
                for r in rows:
                    bno = str(r[idx['공고번호']] or '').strip() if '공고번호' in idx else ''
                    if not bno:
                        continue
                    reg = str(r[idx['지역']] or '').strip() if '지역' in idx else ''
                    lic = str(r[idx['업종제한']] or '').strip() if '업종제한' in idx else ''
                    if reg and '확인' not in reg:
                        area_map.setdefault(bno, set()).add(reg)
                    if lic and lic != '확인 필요':
                        lic_map.setdefault(bno, set()).add(lic)
        finally:
            wb.close()
    except Exception:
        pass
    return area_map, lic_map


def _bid_fingerprint(kind, it, lic, region):
    payload = '|'.join([
        str(kind or ''),
        str(it.get('bidNtceNo') or ''),
        str(it.get('bidNtceOrd') or '00'),
        str(it.get('bidNtceNm') or ''),
        str(it.get('bidClseDt') or ''),
        str(it.get('opengDt') or ''),
        str(it.get('presmptPrce') or ''),
        str(it.get('bssamt') or ''),
        str(lic or ''),
        str(region or ''),
    ])
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _notice_key(it):
    no = str(it.get('bidNtceNo') or '').strip()
    ord_no = str(it.get('bidNtceOrd') or '00').strip()
    url = str(it.get('bidNtceDtlUrl') or it.get('ntceSpecDocUrl1') or '').strip()
    raw = f'{no}-{ord_no}|{url}'
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _d2b_key(bno, cno, close):
    return f'{bno}|{cno}|{close}'


def g2b_detail_url(m, bno, ord_no='00', raw_url=''):
    u = str(raw_url or '').strip()
    if u.startswith(('http://', 'https://')):
        return u
    no = str(bno or '').strip()
    ord_clean = re.sub(r'\D', '', str(ord_no or '00')).zfill(3)[-3:]
    if no:
        q = urlencode({'bidPbancNo': no, 'bidPbancOrd': ord_clean})
        return f'{m.G2B_HOME}/link/PNPE027_01/single/?{q}#fs_content'
    return m.G2B_HOME


def work_ok(title, kind, licenses=''):
    t, lic = squash(title), squash(licenses)
    if '기술지도' in t or '소방' in t:
        return False
    service = '전기안전관리' in t and '대행' in t
    goods = '자동제어' in t or '계측제어' in t
    if kind == '용역':
        return service
    if kind == '물품':
        return goods
    if kind == '국방' and (service or goods):
        return True
    if lic and lic != '확인필요':
        if any(k in lic for k in ('토목건축공사업', '건축공사업', '토목공사업')):
            return False
        return '전기공사업' in lic or '기계설비' in lic or '기계가스설비' in lic
    return '전기공사' in t or '기계설비' in t


def _clean_area_val(v):
    s = re.sub(r'\[\d+\]', '', str(v or '')).strip()
    s = re.sub(r'\s+', ' ', s)
    return s


def area_of(values):
    cleaned = [_clean_area_val(v) for v in (values or ()) if v and str(v).strip() and '공고서' not in str(v) and '참조' not in str(v)]
    cleaned = [v for v in cleaned if v]
    if not cleaned:
        return None
    if any('영월' in v for v in cleaned):
        return '강원특별자치도 영월군'
    if any(any(sg in v for sg in GANGWON_OTHER_SIGUNGU) for v in cleaned):
        return '제외'
    if any(v.startswith('전국') or '제한없음' in squash(v) for v in cleaned):
        return '전국'
    if any(marker in v for v in cleaned for marker in OTHER_REGION_MARKERS):
        return '제외'
    if any(v in COMPANY_AREAS or v.startswith('강원') for v in cleaned):
        return '강원특별자치도(광역)'
    return '제외'


def _has_non_gangwon_site(title, inst):
    text = f'{title or ""} {inst or ""}'
    if '영월' in text:
        return False
    return any(marker in text for marker in OTHER_REGION_MARKERS)


def sidam(d):
    return any('시담' in str(v) for k, v in d.items() if 'Url' not in k and 'chrg' not in k.lower())


def bulk(m, op, pages):
    out = []
    for s, e in m.get_ranges(21):
        out += m.call_api(f'{m.URL_B}/{op}', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, pages)
    return out


# 영월 지역 수요기관 코드(나라장터 기관별 조회 링크 기준)
YEONGWOL_CODES = ('4271000', '4271026', '4271029', '4271030', '4271031', '4271032',
                  '4271034', '4271035', '4271037', '4271038', '4271022')


# 강원특별자치도 소속 수요기관 코드(653 + 아래 번호)
GANGWON_CODES = tuple('6530' + n for n in (
    '000 088 093 094 095 096 103 104 108 119 132 136 148 164 177 186 195 203 212 221 230 239 249 259 268 275 281 289 297 305 311 316 323 335 336 337 338 339 340 342 347 343 348 349 350 351 354 355 357 359 360 361 363 364 365 370 376 423').split())


INSTITUTION_BUDGET = 120  # 기관별 조회에 쓰는 총 시간(초)
_inst = {'spent': 0.0, 'stopped': False}


def institution_notices(m, suffix, codes, days, label):
    """기관코드별 보충 조회. 재시도하지 않고, 실패가 한 번이라도 나면 이번 실행에서는 중단한다."""
    out, done = [], 0
    for code in codes:
        for s, e in m.get_ranges(days):
            if _inst['stopped'] or _inst['spent'] >= INSTITUTION_BUDGET:
                break
            start = time.time()
            try:
                r = m.SES.get(f'{m.URL_B}/getBidPblancListInfo{suffix}PPSSrch02', timeout=(5, 10),
                              params={'serviceKey': m.KEY, 'pageNo': 1, 'numOfRows': 500, 'type': 'json',
                                      'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e, 'dminsttCd': code})
                if r.status_code != 200:
                    raise RuntimeError(f'HTTP {r.status_code}')
                resp = r.json().get('response') or {}
                if str((resp.get('header') or {}).get('resultCode', '')) != '00':
                    raise RuntimeError('API 오류 응답')
                items = (resp.get('body') or {}).get('items') or []
                if isinstance(items, dict):
                    items = items.get('item') or [items]
                if isinstance(items, dict):
                    items = [items]
                out += [x for x in items if str(x.get('dminsttCd') or '') in codes]
            except Exception as ex:
                # 요청 주소에 인증키가 있으므로 오류 내용 전체는 출력하지 않는다
                _inst['stopped'] = True
                print('기관 조회 중단:', str(ex) if isinstance(ex, RuntimeError) else type(ex).__name__, flush=True)
            finally:
                _inst['spent'] += time.time() - start
        else:
            done += 1
    print(f'{label} 기관 조회 {suffix}: {len(out)}건, 기관 {done}/{len(codes)}', flush=True)
    return out


def yeongwol_notices(m, suffix):
    return institution_notices(m, suffix, YEONGWOL_CODES, 45, '영월')


def gangwon_notices(m, suffix):
    if suffix != 'Cnstwk':
        return []
    return institution_notices(m, suffix, GANGWON_CODES, 21, '강원특별자치도')


GANGWON_DEMAND = tuple('117906 117907 117908 117909 117910 117911 117912 117913 117914 117915 117916 117917 117918 117919 117920 117921 117923 117924 117925 117926 117927 117928 117929 117930 117931 117932 117933 117934 117935 117936 117937 117938 117939 117942 117943 117944 117945 117946 117947 117948 123708 117949 123709 123710 123711 117950 118453 117951 117952 118365 118435 117953 117954 117955 117956 117957 119281 124818'.split())


def yeongwol_links():
    """영월 수요기관의 나라장터 공고 목록 바로가기"""
    codes = '%2C'.join(sorted(YEONGWOL_CODES, key=lambda c: (c == '4271022', c)))
    demand = '%2C'.join(f'IN01000001181{n}' for n in ('63', '66', '68', '69', '70', '73', '71', '74', '75', '76', '65'))
    links = []
    for label, area in (('공사', '%EC%A1%B0070004'), ('용역', '%EC%A1%B0070002+%EC%A1%B0070003'), ('물품', '%EC%A1%B0070001')):
        url = ('https://www.g2b.go.kr/link/FIUA006_01/single/?untySrchSeCd=BK+BUK&rowCnt=&instCd=' + codes +
               '&demaInstNm=&hghrkInstCd=&prcmBsneAreaCd=' + area +
               '&prcmMthoSeCd=&frcpYn=N&laseYn=N&rsrvYn=N&chkInstCd=&urlSrchSeCd=instCd&demaInstCd=' + demand + '&prcmMaagSeCd=')
        links.append(f'<a href="{escape(url)}" target="_blank" rel="noopener">영월 {label} 공고</a>')
    gw = ('https://www.g2b.go.kr/link/FIUA006_01/single/?untySrchSeCd=BK+BUK&rowCnt=&instCd=' + '%2C'.join(GANGWON_CODES) +
          '&demaInstNm=&hghrkInstCd=&prcmBsneAreaCd=%EC%A1%B0070004&prcmMthoSeCd=&frcpYn=N&laseYn=N&rsrvYn=N&chkInstCd=&urlSrchSeCd=instCd&demaInstCd='
          + '%2C'.join(f'IN0100000{n}' for n in GANGWON_DEMAND) + '&prcmMaagSeCd=')
    links.append(f'<a href="{escape(gw)}" target="_blank" rel="noopener">강원특별자치도 공사 공고</a>')
    return '<p style="margin:12px 0">나라장터에서 직접 보기: ' + ' · '.join(links) + '</p>'


def number(v):
    n = pd.to_numeric(v, errors='coerce')
    return float(n) if pd.notna(n) and n > 0 else 0.0


def _review_notice_cached(it, ses, notice_cache, full_refresh=False):
    key = _notice_key(it)
    now = int(time.time())
    if not full_refresh and key in notice_cache:
        entry = notice_cache[key]
        status = entry.get('status')
        if status == 'ok':
            return tuple(entry.get('value', ('skip', '', '캐시')))
        if (now - int(entry.get('cached_at', 0))) < DEFAULT_TTL_SECONDS:
            return tuple(entry.get('value', ('skip', '', '캐시')))
    res = review_notice(it, ses)
    status = res[0] if res else 'skip'
    notice_cache[key] = {
        'status': 'ok' if status in ('ok', 'no') else 'unknown',
        'cached_at': now,
        'value': list(res),
    }
    return res


def g2b(m, count, full_refresh=False):
    seen_bids = _load_json(SEEN_BIDS_PATH)
    notice_cache = _load_json(NOTICE_CACHE_PATH)
    area_snap_saved = _load_json(AREA_SNAP_PATH)
    lic_snap_saved = _load_json(LIC_SNAP_PATH)
    excel_areas, excel_lics = _load_excel_snapshots()

    areas, licenses = {}, {}
    rgn_rows = bulk(m, 'getBidPblancListInfoPrtcptPsblRgn02', 40)
    for r in rgn_rows:
        areas.setdefault(str(r.get('bidNtceNo')), set()).add(str(r.get('prtcptPsblRgnNm') or ''))

    lic_rows = bulk(m, 'getBidPblancListInfoLicenseLimit02', 40)
    for r in lic_rows:
        licenses.setdefault(str(r.get('bidNtceNo')), set()).update(
            str(r.get(k)) for k in ('lcnsLmtNm', 'permsnIndstrytyList') if r.get(k)
        )

    if not areas:
        for bno, vals in area_snap_saved.items():
            areas[bno] = set(vals or ())
        for bno, vals in excel_areas.items():
            areas.setdefault(bno, set()).update(vals)
        if areas:
            count['지역 캐시 복구'] += len(areas)
    else:
        _save_json(AREA_SNAP_PATH, {k: sorted(v) for k, v in areas.items() if v})

    if not licenses:
        for bno, vals in lic_snap_saved.items():
            licenses[bno] = set(vals or ())
        for bno, vals in excel_lics.items():
            licenses.setdefault(bno, set()).update(vals)
        if licenses:
            count['업종 캐시 복구'] += len(licenses)
    else:
        _save_json(LIC_SNAP_PATH, {k: sorted(v) for k, v in licenses.items() if v})

    found, basis, seen = [], {}, set()
    skipped_cached = 0
    for kind, suffix in (('공사', 'Cnstwk'), ('용역', 'Servc'), ('물품', 'Thng')):
        local = yeongwol_notices(m, suffix) + gangwon_notices(m, suffix)  # 지정 기관 공고를 먼저 처리
        for it in local + bulk(m, f'getBidPblancListInfo{suffix}02', 30):
            bno = str(it.get('bidNtceNo') or '')
            ord_no = str(it.get('bidNtceOrd') or '00')
            dedup_key = f'{bno}-{ord_no}'
            lic_vals = sorted(licenses.get(bno, ()))
            lic = ', '.join(lic_vals)
            if (
                not bno
                or dedup_key in seen
                or m.is_failed_notice(it)
                or not m.is_open(it.get('bidClseDt'))
                or not work_ok(it.get('bidNtceNm'), kind, lic)
            ):
                continue
            seen.add(dedup_key)
            if sidam(it):
                count['시담 제외'] += 1
                continue

            inst_nm = it.get('dminsttNm') or it.get('ntceInsttNm') or ''
            region = area_of(areas.get(bno, ()))
            if region == '제외':
                count['타지역 제외(API)'] += 1
                continue
            if region != '강원특별자치도 영월군' and _has_non_gangwon_site(it.get('bidNtceNm'), inst_nm):
                count['타지역 제외(명칭)'] += 1
                continue

            prev = seen_bids.get(dedup_key)
            if prev and prev.get('row') == '__SKIP_NO__':
                count['타지역 제외(캐시)'] += 1
                continue

            fp = _bid_fingerprint(kind, it, lic, region)
            if not full_refresh and prev and prev.get('fp') == fp and isinstance(prev.get('row'), dict):
                cached_row = dict(prev.get('row'))
                cached_reg = str(cached_row.get('지역') or '')
                if _has_non_gangwon_site(cached_row.get('공고명'), cached_row.get('수요기관')) and '영월' not in cached_reg:
                    count['타지역 제외(캐시행)'] += 1
                    continue
                if cached_row.get('업종제한') == '확인 필요' and lic:
                    cached_row['업종제한'] = lic[:150]
                cached_row['URL'] = g2b_detail_url(m, bno, ord_no, cached_row.get('URL'))
                skipped_cached += 1
                found.append((kind, it, lic, region, cached_row))
                continue

            found.append((kind, it, lic, region, None))

        for b in bulk(m, f'getBidPblancListInfo{suffix}BsisAmount02', 20):
            basis[str(b.get('bidNtceNo'))] = b

    todo = [x[1] for x in found if x[3] is None and x[4] is None]
    docs = {}
    if todo:
        with ThreadPoolExecutor(6) as pool:
            docs = dict(
                zip(
                    (str(i.get('bidNtceNo')) for i in todo),
                    pool.map(lambda i: _review_notice_cached(i, m.SES, notice_cache, full_refresh=full_refresh), todo),
                )
            )

    rows = []
    now = int(time.time())
    for kind, it, lic, region, cached_row in found:
        bno = str(it.get('bidNtceNo'))
        ord_no = str(it.get('bidNtceOrd') or '00')
        dedup_key = f'{bno}-{ord_no}'
        url = g2b_detail_url(m, bno, ord_no, it.get('bidNtceDtlUrl'))
        fp = _bid_fingerprint(kind, it, lic, region)

        if isinstance(cached_row, dict):
            cached_row.pop('범위', None)
            cb = basis.get(bno, {})
            for key, field in (('범위하한', 'rsrvtnPrceRngBgnRate'), ('범위상한', 'rsrvtnPrceRngEndRate')):
                value = rate_range(cb.get(field))
                if value is not None:
                    cached_row[key] = value
            rows.append(cached_row)
            continue

        if region is None:
            status, label, why = docs.get(bno, ('skip', '', '확인 불가'))
            if status == 'no':
                count['타지역 제외(공고서)'] += 1
                seen_bids[dedup_key] = {'fp': fp, 'updated_at': now, 'row': '__SKIP_NO__'}
                continue
            if status != 'ok':
                UNVERIFIED.append((kind, bno, str(it.get('bidNtceNm')), str(it.get('bidClseDt') or ''), url, why))
                continue
            region = f'{label} · 확인'

        b = basis.get(bno, {})
        amount = number(b.get('bssamt') or it.get('bssamt')) or round(number(it.get('presmptPrce')) * 1.1)
        rate = number(it.get('sucsfbidLwltRate'))
        if not rate:
            hit = re.search(r'(\d{2}(?:\.\d+)?)', str(it.get('sucsfbidMthdNm') or ''))
            rate = float(hit.group(1)) if hit else 88.0
        a_value = sum(
            number(b.get(k))
            for k in ('sftyMngcst', 'sftyChckMngcst', 'rtrfundNon', 'mrfnHealthInsrprm', 'npnInsrprm', 'odsnLngtrmrcprInsrprm')
        )
        lic_display = lic[:150] if lic else ('기계설비·가스공사업(추정)' if '기계설비' in str(it.get('bidNtceNm') or '') else ('전기공사업(추정)' if '전기공사' in str(it.get('bidNtceNm') or '') else '확인 필요'))
        r_obj = row(
            kind,
            bno,
            it.get('bidNtceNm'),
            it.get('dminsttNm') or it.get('ntceInsttNm'),
            lic_display,
            region,
            amount,
            rate,
            a_value,
            it.get('bidClseDt'),
            url,
        )
        r_obj['범위하한'] = rate_range(b.get('rsrvtnPrceRngBgnRate'))
        r_obj['범위상한'] = rate_range(b.get('rsrvtnPrceRngEndRate'))
        rows.append(r_obj)
        seen_bids[dedup_key] = {'fp': fp, 'updated_at': now, 'row': r_obj}

    if skipped_cached:
        count['캐시 스킵(G2B)'] += skipped_cached

    fill_ranges(m, rows)
    _save_json(SEEN_BIDS_PATH, seen_bids)
    _save_json(NOTICE_CACHE_PATH, notice_cache)
    return rows


def rate_range(v):
    """'-3', '+2' 같은 예비가격 범위율. 값이 없거나 이상하면 None."""
    try:
        n = float(str(v).replace('%', '').strip())
    except ValueError:
        return None
    return n if -10 <= n <= 10 else None


def fill_ranges(m, rows):
    """범위가 없는 공고는 공고번호로 기초금액을 다시 조회한다. 실패해도 갱신은 계속한다."""
    suffix = {'공사': 'Cnstwk', '용역': 'Servc', '물품': 'Thng'}
    before, todo, filled = set(m.FAILED), 0, 0
    for r in rows:
        if r['구분'] not in suffix or (r.get('범위하한') is not None and r.get('범위상한') is not None):
            continue
        todo += 1
        found = m.call_api(f"{m.URL_B}/getBidPblancListInfo{suffix[r['구분']]}BsisAmount02",
                           {'inqryDiv': '2', 'bidNtceNo': r['공고번호']}, 1)
        b = next((x for x in reversed(found) if str(x.get('bidNtceNo')) == r['공고번호']), None)
        if not b:
            continue
        low, high = rate_range(b.get('rsrvtnPrceRngBgnRate')), rate_range(b.get('rsrvtnPrceRngEndRate'))
        if low is None or high is None:
            continue
        r['범위하한'], r['범위상한'] = low, high
        if number(b.get('bssamt')):
            r['기초금액'] = number(b.get('bssamt'))
            r['A값'] = sum(number(b.get(k)) for k in ('sftyMngcst', 'sftyChckMngcst', 'rtrfundNon', 'mrfnHealthInsrprm', 'npnInsrprm', 'odsnLngtrmrcprInsrprm'))
        filled += 1
    m.FAILED.clear()
    m.FAILED.update(before)
    print(f'예비가격 범위 재조회 {todo}건, 확인 {filled}건', flush=True)


def row(kind, bno, title, inst, lic, region, amount, rate, a_value, close, url):
    inst = str(inst or '')
    return {
        '구분': kind,
        '공고번호': bno,
        '공고명': str(title or ''),
        '수요기관': inst,
        '업종제한': lic[:150] or '확인 필요',
        '지역': region,
        '범위하한': None,  # 기초금액 조회의 예비가격범위율(%)
        '범위상한': None,
        '기초금액': amount,
        '하한율': rate,
        'A값': a_value,
        '마감일시': str(close or ''),
        'URL': url,
        '상세내용': '',
    }


def xml(m, op, params):
    r = m.SES.get(f'{m.URL_D}/{op}', params={'serviceKey': m.KEY, **params}, timeout=20)
    if r.status_code != 200:
        raise RuntimeError(f'HTTP {r.status_code}')
    root = ET.fromstring(r.text)
    if (root.findtext('.//resultCode') or '00') != '00':
        raise RuntimeError('API 오류')
    return root, [{c.tag: (c.text or '').strip() for c in x} for x in root.iter('item')]


def first(d, *keys):
    return next((d[k] for k in keys if d.get(k)), '')


def d2b_search_url(m, bno, title=''):
    no = str(bno or '').strip()
    if not no:
        return m.D2B_HOME
    q = {'searchBidNo': no}
    if title:
        q['bidNm'] = str(title)[:40]
    return f'{m.D2B_HOME}/peb/bid/announceList.do?{urlencode(q)}'


def d2b_link(m, d, nego):
    """해당 공고 화면 주소. 필요한 값이 없으면 목록 화면."""
    no = first(d, 'pblancNo', 'bidPblancNo', 'dcsNo')
    title = first(d, 'cntrwkNm', 'bidNm', 'pblancNm', 'bidPblancNm', 'reprsntPrdlstNm')
    order, cno = d.get('pblancOdr'), d.get('cntrwkNo')
    org = d.get('orntCode') or re.sub(r'[^A-Z].*', '', no or '')
    if nego:
        day = re.sub(r'\D', '', first(d, 'ntatPlanDate', 'opengDt', 'prqudoPresentnClosDt'))[:8]
        path = '/peb/openNego/openNegoPlanView.do'
        p = {'dprt_code': org, 'anmt_numb': no, 'negn_degr': order, 'csrt_numb': cno,
             'ordr_year': (cno or day)[:4], 'negn_pldt': day}
        extra = {'pageDivs': 'E', 'list_url': '/peb/bid/announceList.do'}
    else:
        path = '/peb/bid/announceView.do'
        p = {'dprt_code': org, 'anmt_divs': d.get('pblancSeCode'), 'anmt_numb': no, 'rqst_degr': order,
             'dcsn_numb': cno, 'rqst_year': d.get('pblancYear')}
        extra = {'lv1_divs': 'PEB', 'lv2Divs': '1', 'pageDivs': 'E1'}
    if all(p.values()):
        return f'{m.D2B_HOME}{path}?{urlencode({**p, **extra})}'
    missing = ','.join(k for k, v in p.items() if not v)
    print('국방 바로가기 불가', no, '없는 값:', missing, flush=True)
    return d2b_search_url(m, no, title)


def _extract_area_from_html(html_text):
    cleaned = ' '.join(unescape(re.sub(r'(?s)<(script|style)[^>]*>.*?</\1>|<[^>]+>', ' ', html_text or '')).split())
    hit = re.search(
        r'제한\s*지역\s*(?:지역\s*[1-5]\s*)+(.*?)(?=첨부\s*서류|문의처)',
        cleaned,
    )
    if hit:
        vals = re.findall(r'([가-힣]+(?:\s+[가-힣]+)?(?:\s*\[\d+\])?)', hit.group(1))
        vals = [v.strip() for v in vals if v.strip()]
        reg = area_of(vals)
        if reg:
            return reg
    for sg in ('강원특별자치도 영월군', '영월군', *GANGWON_OTHER_SIGUNGU):
        if sg in cleaned:
            return area_of([sg])
    for kw in ('강원특별자치도', '강원도', '전국'):
        if kw in cleaned:
            return area_of([kw])
    return None


def page_area(m, url, d2b_cache, key, full_refresh=False, bno='', title=''):
    now = int(time.time())
    if not full_refresh and key in d2b_cache:
        entry = d2b_cache[key]
        if entry.get('region') is not None:
            return entry.get('region')
        if (now - int(entry.get('cached_at', 0))) < DEFAULT_TTL_SECONDS:
            return None
    region = None
    for candidate_url in (url, d2b_search_url(m, bno, title)):
        if not candidate_url:
            continue
        try:
            resp = m.SES.get(candidate_url, headers=UA, timeout=20)
            if resp.status_code == 200:
                region = _extract_area_from_html(resp.text)
                if region:
                    break
        except Exception:
            continue
    d2b_cache[key] = {'region': region, 'cached_at': now}
    return region


def _format_d2b_close(close):
    digits = re.sub(r'\D', '', str(close or ''))
    if len(digits) >= 12:
        return f'{digits[:4]}-{digits[4:6]}-{digits[6:8]} {digits[8:10]}:{digits[10:12]}'
    return str(close or '')


def d2b(m, count, full_refresh=False):
    d2b_cache = _load_json(D2B_AREA_CACHE_PATH)
    rows, seen = [], set()
    for name in ('FcltyCmpetBidPblanc', 'FcltyOthbcVltrnNtatPlan', 'DmstcCmpetBidPblanc', 'DmstcOthbcVltrnNtatPlan'):
        items = []
        try:
            for page in range(1, 31):
                root, part = xml(m, f'get{name}List', {'pageNo': page, 'numOfRows': 100})
                items += part
                if page * 100 >= int(root.findtext('.//totalCount') or 0):
                    break
        except Exception as ex:
            count['국방 API 실패'] += 1
            print('국방 API 실패', name, type(ex).__name__, flush=True)
        for d in items:
            title = first(d, 'cntrwkNm', 'bidNm', 'pblancNm', 'bidPblancNm', 'reprsntPrdlstNm')
            bno = first(d, 'pblancNo', 'bidPblancNo', 'dcsNo')
            cno = first(d, 'cntrwkNo', 'dcsNo')
            key = (bno, cno)
            close_raw = first(d, 'biddocPresentnClosDt', 'prqudoPresentnClosDt')
            if not bno or key in seen or not m.is_open(close_raw) or not work_ok(title, '국방'):
                continue
            seen.add(key)
            det = {}
            try:
                q = {
                    k: d[k]
                    for k in (
                        'pblancYear', 'pblancSeCode', 'pblancNo', 'pblancOdr',
                        'cntrwkNo', 'dcsNo', 'orntCode', 'ntatPlanDate',
                    )
                    if d.get(k)
                }
                det = next(iter(xml(m, f'get{name}Detail', q)[1]), {})
            except Exception as ex:
                print('국방 상세 실패', bno, type(ex).__name__, flush=True)
            full = {**d, **{k: v for k, v in det.items() if v}}
            lic_raw = first(full, 'lcnsLmttList', 'indstrytyNm', 'prcureKindsNm')
            if sidam(full) or not work_ok(title, '국방', lic_raw):
                continue
            url = d2b_link(m, full, 'Ntat' in name)
            cache_key = _d2b_key(bno, cno, close_raw)
            area_candidates = [
                v for v in re.split(r'[\^,|/]', full.get('areaLmttList', ''))
                if v and v.strip()
            ]
            region = area_of(area_candidates) or (
                page_area(m, url, d2b_cache, cache_key, full_refresh=full_refresh, bno=bno, title=title) if url else None
            )
            close = _format_d2b_close(close_raw)
            if region == '제외':
                count['타지역 제외(국방)'] += 1
                continue
            if region is None:
                UNVERIFIED.append(('국방', bno, title, close, url or d2b_search_url(m, bno, title), '제한지역 값 없음'))
                continue
            rows.append(
                row(
                    '국방', bno, title,
                    first(full, 'ornt', 'orntNm') or '국방부',
                    lic_raw or '국방전자조달 확인', region,
                    number(first(full, 'baseAmnt', 'bsicExpt', 'budgetAmount')),
                    number(full.get('scsbidLwltRt')) or 87.745,
                    0.0, close, url or d2b_search_url(m, bno, title),
                )
            )
    _save_json(D2B_AREA_CACHE_PATH, d2b_cache)
    return rows


def collect(m, full_refresh=False):
    _inst.update(spent=0.0, stopped=False)
    count = Counter()
    UNVERIFIED.clear()
    rows = g2b(m, count, full_refresh=full_refresh) + d2b(m, count, full_refresh=full_refresh)
    dedup_unv = []
    seen_unv = set()
    for item in UNVERIFIED:
        k = (item[0], item[1], item[3])
        if k not in seen_unv:
            seen_unv.add(k)
            dedup_unv.append(item)
    UNVERIFIED[:] = dedup_unv
    print('표시', len(rows), '| 국방', sum(r['구분'] == '국방' for r in rows), '| 미확인', len(UNVERIFIED), '|', dict(count), flush=True)
    for r in rows:
        if not 50 <= float(r.get('하한율') or 0) <= 100:
            r['하한율'] = 0.0
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df['yw'] = df.apply(lambda x: 0 if '영월' in x['수요기관'] + x['지역'] + x['공고명'] else 1, axis=1)
    return df.sort_values(['yw', '마감일시']).drop(columns=['yw']).reset_index(drop=True)


def table(items):
    trs = ''.join(
        f'<tr><td>{kind}</td><td>{escape(bno)}</td>'
        f'<td><a href="{escape(url)}" target="_blank" rel="noopener">{escape(title)}</a></td>'
        f'<td>{escape(close)}</td><td>{escape(why[:60])}</td></tr>'
        for kind, bno, title, close, url, why in sorted(items, key=lambda x: x[3])
    )
    return f'<div style="overflow-x:auto"><table><tr><th>구분</th><th>공고번호</th><th>공고명</th><th>마감</th><th>사유</th></tr>{trs}</table></div>'


def unverified_box():
    out = ''
    mil = [x for x in UNVERIFIED if x[0] == '국방']
    rest = [x for x in UNVERIFIED if x[0] != '국방']
    if mil:
        out += (
            f'<section style="margin:16px 0"><h3>국방부 공고 · 제한지역 직접 확인 필요 {len(mil)}건</h3>'
            f'<p>참여 가능 여부가 확인되지 않았습니다. 국방전자조달에서 공고번호로 제한지역을 확인하세요.</p>{table(mil)}</section>'
        )
    if rest:
        out += (
            f'<details style="margin:16px 0"><summary>참가지역 미확인 공고 {len(rest)}건 (위 목록에서 제외, 눌러서 확인)</summary>'
            f'{table(rest)}</details>'
        )
    return out
