"""입찰공고 수집·판정. 기준은 이 파일 한 곳에만 둔다. (m = build_bid_site 모듈)"""
import re
from concurrent.futures import ThreadPoolExecutor
from html import escape, unescape
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

import pandas as pd

from notice_review import review_notice

UNVERIFIED = []  # 지역을 확인하지 못한 공고(목록에는 넣지 않고 따로 안내)
UA = {'User-Agent': 'Mozilla/5.0'}
COMPANY_AREAS = ('강원', '강원도', '강원특별자치도')


def squash(v):
    return re.sub(r'\s+', '', str(v or ''))


# 1. 업무: 공사-전기공사·기계설비 / 용역-전기안전관리대행 / 물품-자동제어·계측제어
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
    if lic:
        if any(k in lic for k in ('토목건축공사업', '건축공사업', '토목공사업')):
            return False
        return '전기공사업' in lic or '기계설비' in lic or '기계가스설비' in lic
    return '전기공사' in t or '기계설비' in t


# 2. 지역: 강원특별자치도 전체 또는 영월군만. 값이 없으면 None(공고서 확인 대상)
def area_of(values):
    values = [v.strip() for v in values if v and v.strip() and '공고서' not in v and '참조' not in v]
    if not values:
        return None
    if any('영월' in v for v in values):
        return '강원특별자치도 영월군'
    if any(v in COMPANY_AREAS for v in values):
        return '강원특별자치도'
    if any(v.startswith('전국') for v in values):
        return '전국'
    return '제외'


# 3. 시담 제외
def sidam(d):
    return any('시담' in str(v) for k, v in d.items() if 'Url' not in k and 'chrg' not in k.lower())


def bulk(m, op, pages):
    out = []
    for s, e in m.get_ranges(21):
        out += m.call_api(f'{m.URL_B}/{op}', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, pages)
    return out


def number(v):
    n = pd.to_numeric(v, errors='coerce')
    return float(n) if pd.notna(n) and n > 0 else 0.0


def g2b(m, count):
    areas, licenses = {}, {}
    for r in bulk(m, 'getBidPblancListInfoPrtcptPsblRgn02', 40):
        areas.setdefault(str(r.get('bidNtceNo')), set()).add(str(r.get('prtcptPsblRgnNm') or ''))
    for r in bulk(m, 'getBidPblancListInfoLicenseLimit02', 40):
        licenses.setdefault(str(r.get('bidNtceNo')), set()).update(
            str(r.get(k)) for k in ('lcnsLmtNm', 'permsnIndstrytyList') if r.get(k))
    found, basis, seen = [], {}, set()
    for kind, suffix in (('공사', 'Cnstwk'), ('용역', 'Servc'), ('물품', 'Thng')):
        for it in bulk(m, f'getBidPblancListInfo{suffix}02', 30):
            bno = str(it.get('bidNtceNo') or '')
            lic = ', '.join(sorted(licenses.get(bno, ())))
            if (not bno or bno in seen or m.is_failed_notice(it) or not m.is_open(it.get('bidClseDt'))
                    or not work_ok(it.get('bidNtceNm'), kind, lic)):
                continue
            seen.add(bno)
            if sidam(it):
                count['시담 제외'] += 1
                continue
            region = area_of(areas.get(bno, ()))
            if region == '제외':
                count['타지역 제외(API)'] += 1
                continue
            found.append((kind, it, lic, region))
        for b in bulk(m, f'getBidPblancListInfo{suffix}BsisAmount02', 20):
            basis[str(b.get('bidNtceNo'))] = b

    # API에 지역이 없으면 공고서의 참가자격을 확인
    todo = [x[1] for x in found if x[3] is None]
    with ThreadPoolExecutor(6) as pool:
        docs = dict(zip((str(i.get('bidNtceNo')) for i in todo),
                        pool.map(lambda i: review_notice(i, m.SES), todo)))
    rows = []
    for kind, it, lic, region in found:
        bno = str(it.get('bidNtceNo'))
        url = str(it.get('bidNtceDtlUrl') or m.G2B_HOME)
        if region is None:
            status, label, why = docs[bno]
            if status == 'no':
                count['타지역 제외(공고서)'] += 1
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
        a_value = sum(number(b.get(k)) for k in ('sftyMngcst', 'sftyChckMngcst', 'rtrfundNon', 'mrfnHealthInsrprm', 'npnInsrprm', 'odsnLngtrmrcprInsrprm'))
        rows.append(row(kind, bno, it.get('bidNtceNm'), it.get('dminsttNm') or it.get('ntceInsttNm'), lic,
                        region, amount, rate, a_value, it.get('bidClseDt'), url))
    return rows


def row(kind, bno, title, inst, lic, region, amount, rate, a_value, close, url):
    inst = str(inst or '')
    return {'구분': kind, '공고번호': bno, '공고명': str(title or ''), '수요기관': inst, '업종제한': lic[:150] or '확인 필요',
            '지역': region, '범위': 3 if any(k in inst for k in ('시', '군', '구', '도', '교육청')) else 2,
            '기초금액': amount, '하한율': rate, 'A값': a_value, '마감일시': str(close or ''), 'URL': url, '상세내용': ''}


# 4. 국방부: 같은 기준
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


def d2b_link(m, d, nego):
    no, order, cno = d.get('pblancNo'), d.get('pblancOdr'), d.get('cntrwkNo')
    org = d.get('orntCode') or re.sub(r'[^A-Z].*', '', no or '')
    if nego:
        day = re.sub(r'\D', '', first(d, 'ntatPlanDate', 'opengDt', 'prqudoPresentnClosDt'))[:8]
        path = '/peb/openNego/openNegoPlanView.do'
        p = {'dprt_code': org, 'anmt_numb': no, 'negn_degr': order, 'csrt_numb': cno, 'ordr_year': (cno or day)[:4], 'negn_pldt': day}
        extra = {'pageDivs': 'E', 'list_url': '/peb/bid/announceList.do'}
    else:
        path = '/peb/bid/announceView.do'
        p = {'dprt_code': org, 'anmt_divs': d.get('pblancSeCode'), 'anmt_numb': no, 'rqst_degr': order, 'dcsn_numb': cno, 'rqst_year': d.get('pblancYear')}
        extra = {'lv1_divs': 'PEB', 'lv2Divs': '1', 'pageDivs': 'E1'}
    return f'{m.D2B_HOME}{path}?{urlencode({**p, **extra})}' if all(p.values()) else ''


def page_area(m, url):
    """국방 공고 화면의 제한지역 표. 값이 없거나 못 읽으면 None."""
    try:
        text = re.sub(r'(?s)<(script|style)[^>]*>.*?</\1>|<[^>]+>', ' ', m.SES.get(url, headers=UA, timeout=20).text)
        hit = re.search(r'제한\s*지역\s*(?:지역\s*[1-5]\s*)+(.*?)(?=첨부\s*서류|문의처)', ' '.join(unescape(text).split()))
        return area_of(re.findall(r'([가-힣][가-힣 ]*?)\s*\[\d+\]', hit.group(1))) if hit else None
    except Exception:
        return None


def d2b(m, count):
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
            print('국방 API 실패', name, type(ex).__name__, str(ex)[:40] if isinstance(ex, RuntimeError) else '', flush=True)
        for d in items:
            title = first(d, 'cntrwkNm', 'bidNm', 'pblancNm', 'bidPblancNm', 'reprsntPrdlstNm')
            bno = first(d, 'pblancNo', 'bidPblancNo', 'dcsNo')
            key = (bno, first(d, 'cntrwkNo', 'dcsNo'))
            close = first(d, 'biddocPresentnClosDt', 'prqudoPresentnClosDt')
            if not bno or key in seen or not m.is_open(close) or not work_ok(title, '국방'):
                continue
            seen.add(key)
            det = {}
            try:
                q = {k: d[k] for k in ('pblancYear', 'pblancSeCode', 'pblancNo', 'pblancOdr', 'cntrwkNo', 'dcsNo', 'orntCode', 'ntatPlanDate') if d.get(k)}
                det = next(iter(xml(m, f'get{name}Detail', q)[1]), {})
            except Exception as ex:
                print('국방 상세 실패', bno, type(ex).__name__, flush=True)
            full = {**d, **{k: v for k, v in det.items() if v}}
            if sidam(full) or not work_ok(title, '국방', full.get('lcnsLmttList', '')):
                continue
            url = d2b_link(m, full, 'Ntat' in name)
            region = area_of(re.split(r'[\^,|]', full.get('areaLmttList', ''))) or (page_area(m, url) if url else None)
            if region == '제외':
                count['타지역 제외(국방)'] += 1
                continue
            if region is None:
                UNVERIFIED.append(('국방', bno, title, close, url or m.D2B_HOME, '제한지역 값 없음'))
                continue
            digits = re.sub(r'\D', '', close)
            if len(digits) >= 12:
                close = f'{digits[:4]}-{digits[4:6]}-{digits[6:8]} {digits[8:10]}:{digits[10:12]}'
            rows.append(row('국방', bno, title, first(full, 'ornt', 'orntNm') or '국방부', full.get('lcnsLmttList', ''), region,
                            number(first(full, 'baseAmnt', 'bsicExpt', 'budgetAmount')), number(full.get('scsbidLwltRt')) or 87.745, 0.0, close, url or m.D2B_HOME))
    return rows


def collect(m):
    from collections import Counter
    count = Counter()
    UNVERIFIED.clear()
    rows = g2b(m, count) + d2b(m, count)
    print('표시', len(rows), '| 국방', sum(r['구분'] == '국방' for r in rows), '| 미확인', len(UNVERIFIED), '|', dict(count), flush=True)
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df['yw'] = df.apply(lambda x: 0 if '영월' in x['수요기관'] + x['지역'] + x['공고명'] else 1, axis=1)
    return df.sort_values(['yw', '마감일시']).drop(columns=['yw']).reset_index(drop=True)


def table(items):
    trs = ''.join(
        f'<tr><td>{kind}</td><td>{escape(bno)}</td><td><a href="{escape(url)}" target="_blank" rel="noopener">{escape(title)}</a></td>'
        f'<td>{escape(close)}</td><td>{escape(why[:60])}</td></tr>'
        for kind, bno, title, close, url, why in sorted(items, key=lambda x: x[3]))
    return f'<div style="overflow-x:auto"><table><tr><th>구분</th><th>공고번호</th><th>공고명</th><th>마감</th><th>사유</th></tr>{trs}</table></div>'


def unverified_box():
    out = ''
    mil = [x for x in UNVERIFIED if x[0] == '국방']
    rest = [x for x in UNVERIFIED if x[0] != '국방']
    if mil:  # 국방은 항상 보이게
        out += (f'<section style="margin:16px 0"><h3>국방부 공고 · 제한지역 직접 확인 필요 {len(mil)}건</h3>'
                f'<p>참여 가능 여부가 확인되지 않았습니다. 국방전자조달에서 공고번호로 제한지역을 확인하세요.</p>{table(mil)}</section>')
    if rest:
        out += (f'<details style="margin:16px 0"><summary>참가지역 미확인 공고 {len(rest)}건 (위 목록에서 제외, 눌러서 확인)</summary>'
                f'{table(rest)}</details>')
    return out
