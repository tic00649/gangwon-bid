import os, re, json, time, requests, numpy as np, pandas as pd
import xml.etree.ElementTree as ET
from html import unescape, escape
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote, urlencode

KEY = unquote(os.environ.get('G2B_SERVICE_KEY', '')).strip()
KW_MAP = {
    '공사': ('전기공사', '기계설비공사'),
    '용역': ('전기안전관리대행',),
    '물품': ('자동제어', '계측제어'),
    '국방': ('전기공사', '기계설비공사', '전기안전관리대행', '자동제어', '계측제어')
}
KEYWORDS = tuple(set(sum(KW_MAP.values(), ())))
NOW = datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)
SES = requests.Session()
URL_B = 'https://' + 'apis.data.go.kr/1230000/ad/BidPublicInfoService02'
URL_S = 'https://' + 'apis.data.go.kr/1230000/as/ScsbidInfoService'
URL_D = 'https://' + 'apis.data.go.kr/1690000/BidPblancInfoService'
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

def diag(name, count=0, note=''):
    d = DIAG.setdefault(name, {'항목': name, '건수': 0, '오류': ''})
    d['건수'] += count
    if note and not d['오류']: d['오류'] = note.replace(KEY or ' ', '***')[:200]

def call_api(url, params, max_pages=10):
    out, op = list(), url.split('/')[-1]
    for p in range(1, max_pages + 1):
        try:
            r = SES.get(url, params={'serviceKey': KEY, 'pageNo': p, 'numOfRows': 500, 'type': 'json', **params}, timeout=20)
            if r.status_code != 200:
                print('HTTP error', op, r.status_code, flush=True); diag(op, 0, f'HTTP {r.status_code} {r.text[:120]}'); FAILED.add(op); break
            try: resp = r.json().get('response') or {}
            except ValueError:
                diag(op, 0, 'JSON 아님: ' + r.text[:150]); FAILED.add(op); break
            if not resp: diag(op, 0, '예상 밖 응답: ' + r.text[:150])
            if str((resp.get('header') or {}).get('resultCode', '')) not in ('', '00'):
                print('API error', op, resp.get('header'), flush=True); diag(op, 0, f"API {resp.get('header')}"); FAILED.add(op); break
            body = resp.get('body') or {}
            items = body.get('items') or list()
            if isinstance(items, dict): items = items.get('item') or [items]
            if isinstance(items, dict): items = [items]
            if not items: break
            out.extend(items); diag(op, len(items))
            total = int(body.get('totalCount', len(items)))
            if len(out) >= total: break
            if p == max_pages: print('Truncated', op, total, flush=True); FAILED.add(op)
            time.sleep(0.08)
        except Exception as ex:
            print('API fail', op, type(ex).__name__, flush=True); diag(op, 0, type(ex).__name__); FAILED.add(op); break
    diag(op)
    return out

def title_match(title, bt):
    t = re.sub(r'\s+', '', title)
    if bt in ('용역', '국방') and '전기안전관리' in t and '대행' in t: return True
    return any(k in t for k in KW_MAP.get(bt, KEYWORDS))

def is_sidam(item):
    """전자시담·수의시담 공고: 제목이나 입찰·계약 방식에 '시담'이 있으면 제외"""
    keys = ('bidNtceNm', 'bidMethdNm', 'cntrctCnclsMthdNm', 'sucsfbidMthdNm', 'cntrwkNm', 'bidNm', 'pblancNm', 'reprsntPrdlstNm', 'bidStle', 'cntrctMth', 'bidMth')
    return any('시담' in str(item.get(k) or '') for k in keys)

LICENSES = ('전기공사업', '기계설비', '기계가스설비')

def work_match(title, bt, lic):
    """공사는 업종제한이 전기공사·기계설비인 것만. 업종 정보가 없으면 제목으로 판단."""
    if bt == '공사' and lic:
        return any(k in ' '.join(lic).replace(' ', '') for k in LICENSES)
    return title_match(title, bt)

def region_label(regs):
    """제한 없음 -> 전국, 강원 전체/영월 -> 해당 지역, 그 외 -> None(제외)"""
    regs = [x.strip() for x in regs if x and x.strip()]
    if not regs or any('전국' in x or '제한없음' in x.replace(' ', '') for x in regs): return '전국'
    keep = [x for x in regs if '영월' in x or x in ('강원', '강원도', '강원특별자치도')]
    return ', '.join(sorted({' '.join(x.split()[:2]) for x in keep})) or None

def is_gw(txt):
    if any(b in txt for b in BAD_RGNS): return False
    return any(c in txt for c in GW_CITIES) or any(m in txt for m in MIL_KEYS) or bool(re.search(r'제\d+부대', txt))

def is_open(dt_str):
    c = re.sub(r'[^0-9]', '', str(dt_str or ''))
    try:
        if len(c) >= 12: return datetime.strptime(c[:12], '%Y%m%d%H%M') > NOW
        if len(c) >= 8: return datetime.strptime(c[:8], '%Y%m%d').replace(hour=23, minute=59) > NOW
    except Exception: pass
    return True

def is_d1(dt_str):
    c = re.sub(r'[^0-9]', '', str(dt_str or ''))
    try:
        if len(c) >= 8: return (datetime.strptime(c[:8], '%Y%m%d').date() - NOW.date()).days == 1
    except Exception: pass
    return False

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
                if not bno or bno in seen or '소방' in title or '산업안전' in title or not work_match(title, bt, lic_map.get(bno)) or not is_open(it.get('bidClseDt')): continue
                diag(f'{bt} 검색어·마감 통과', 1)
                if is_sidam(it): diag('시담 제외', 1); continue
                region = region_label(rgn_map.get(bno, set()))
                if region is None: diag(f'{bt} 지역제한 제외', 1); continue
                if bno not in rgn_map and rgn_op in FAILED: region = '확인필요'
                seen.add(bno); found.append((it, region))
            for b in call_api(f'{URL_B}/getBidPblancListInfo{suffix}BsisAmount02', q, 20):
                basis[str(b.get('bidNtceNo', ''))] = b
        for it, region in found:
            bno = str(it.get('bidNtceNo', ''))
            if region in ('전국', '확인필요'):
                FAILED.discard(rgn_op)
                again = {str(r.get('prtcptPsblRgnNm') or '') for r in call_api(f'{URL_B}/{rgn_op}', {'inqryDiv': '2', 'bidNtceNo': bno}, 2) if str(r.get('bidNtceNo', bno)) == bno} - {''}
                region = '확인필요' if rgn_op in FAILED else region_label(again)
                if region is None:
                    diag('재조회로 지역제한 제외', 1); continue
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
    rows.extend(fetch_d2b())
    df = pd.DataFrame(rows)
    print('Notices:', len(df), flush=True)
    if df.empty: return df
    df['yw'] = df.apply(lambda x: 0 if '영월' in str(x['수요기관']) + str(x['지역']) + str(x['공고명']) else 1, axis=1)
    return df.sort_values(['yw', '마감일시']).drop(columns=['yw']).reset_index(drop=True)

def d2b_get(op, q):
    r = SES.get(f'{URL_D}/{op}', params={'serviceKey': KEY, **q}, timeout=20)
    if r.status_code != 200: raise RuntimeError(f'HTTP {r.status_code}')
    root = ET.fromstring(r.text)
    code = root.findtext('.//resultCode') or ''
    if code not in ('', '00'): raise RuntimeError(f'code {code}')
    return root

def first(d, *keys):
    return next((d[k] for k in keys if d.get(k)), '')

def d2b_link(d, nego):
    base, no, odr = D2B_HOME, d.get('pblancNo'), d.get('pblancOdr')
    cno = d.get('cntrwkNo')
    org = d.get('orntCode') or re.sub(r'[^A-Z].*', '', no or '')  # SCH0053 -> SCH
    if nego:
        # 협상계획일이 없으면 개찰일, 견적 마감일 순으로 사용
        day = re.sub(r'\D', '', first(d, 'ntatPlanDate', 'opengDt', 'prqudoPresentnClosDt'))[:8]
        p = {'dprt_code': org, 'anmt_numb': no, 'negn_degr': odr, 'csrt_numb': cno, 'ordr_year': (cno or '')[:4] if re.match(r'\d{4}-', cno or '') else day[:4], 'negn_pldt': day}
        path, extra = '/peb/openNego/openNegoPlanView.do', {'pageDivs': 'E', 'list_url': '/peb/bid/announceList.do'}
    else:
        p = {'dprt_code': org, 'anmt_divs': d.get('pblancSeCode'), 'anmt_numb': no, 'rqst_degr': odr, 'dcsn_numb': cno, 'rqst_year': d.get('pblancYear')}
        path, extra = '/peb/bid/announceView.do', {'lv1_divs': 'PEB', 'lv2Divs': '1', 'pageDivs': 'E1'}
    return f'{base}{path}?{urlencode({**p, **extra})}' if all(p.values()) else ''

UNKNOWN = list()
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'}

def page_region(html):
    """공고 페이지의 제한지역 표(지역1~지역5). 읽지 못하면 None."""
    text = re.sub(r'(?s)<(script|style)[^>]*>.*?</\1>|<!--.*?-->', ' ', html)
    text = ' '.join(unescape(re.sub(r'<[^>]+>', ' ', text)).split())
    m = re.search(r'제한\s*지역\s*((?:지역\s*[1-5]\s*)+)(.*?)(?=첨부\s*서류|문의처)', text)
    if not m: return None
    cells = m.group(2).strip()
    if not cells: return '전국'
    regs = re.findall(r'([가-힣][가-힣 ]*?)\s*\[\d+\]', cells)
    if not regs: return None
    return region_label(regs) or '제외'

def d2b_region(info, url):
    """반환: 표시할 지역, '제외', 또는 None(확인 불가)"""
    area = info.get('areaLmttList', '').strip()
    if area: return region_label(re.split(r'[\^,|]', area)) or '제외'
    if not url: return None
    try:
        if not SES.cookies: SES.get(D2B_HOME, headers=UA, timeout=20)  # 접속 세션 먼저 생성
        r = SES.get(url, headers={**UA, 'Referer': D2B_HOME + '/peb/bid/announceList.do'}, timeout=20)
        if r.status_code != 200:
            diag('D2B 공고 페이지', 0, f'HTTP {r.status_code}')
            return None
        if 'charset' not in r.headers.get('content-type', '').lower(): r.encoding = r.apparent_encoding
        region = page_region(r.text)
        diag('D2B 페이지 판독 성공' if region else 'D2B 페이지 판독 실패', 1)
        if region is None:
            text = ' '.join(re.sub(r'(?s)<(script|style)[^>]*>.*?</\1>|<[^>]+>', ' ', r.text).split())
            key = re.search(r'anmt_numb=(\w+)', url)
            name = 'D2B 판독 실패 ' + (key.group(1) if key else '')
            body = text[max(text.find('일반정보'), 0):].split('문의처')[0]  # 담당자 연락처는 저장하지 않음
            DIAG[name] = {'항목': name, '건수': len(text), '오류': body[:3000]}
        return region
    except Exception as ex:
        print('D2B page fail', type(ex).__name__, flush=True)
        diag('D2B 공고 페이지', 0, type(ex).__name__)
        return None

def fetch_d2b():
    rows, seen = list(), set()
    for op, det_op in (('getFcltyCmpetBidPblancList', 'getFcltyCmpetBidPblancDetail'), ('getFcltyOthbcVltrnNtatPlanList', 'getFcltyOthbcVltrnNtatPlanDetail'), ('getDmstcCmpetBidPblancList', 'getDmstcCmpetBidPblancDetail'), ('getDmstcOthbcVltrnNtatPlanList', 'getDmstcOthbcVltrnNtatPlanDetail')):
        items = list()
        try:
            for pg in range(1, 31):
                root = d2b_get(op, {'pageNo': pg, 'numOfRows': 100})
                items += [{c.tag: (c.text or '').strip() for c in x} for x in root.iter('item')]
                if pg * 100 >= int(root.findtext('.//totalCount') or 0): break
        except Exception as ex:
            print('D2B fail', op, type(ex).__name__, flush=True)
        for d in items:
            title = first(d, 'cntrwkNm', 'bidNm', 'pblancNm', 'bidPblancNm', 'reprsntPrdlstNm')
            bno = first(d, 'pblancNo', 'bidPblancNo', 'cntrwkNo', 'dcsNo')
            key = (bno, d.get('cntrwkNo') or d.get('dcsNo'))
            clse = first(d, 'biddocPresentnClosDt', 'prqudoPresentnClosDt') or next((v for k, v in d.items() if 'closd' in k.lower() and v), '')
            if not bno or key in seen or '소방' in title or not title_match(title, '국방') or not is_open(clse): continue
            if '취소' in d.get('pblancSe', '') + d.get('progrsSttus', ''): continue
            if is_sidam(d): diag('시담 제외', 1); continue
            seen.add(key)
            det = {}
            try:
                q = {k: d[k] for k in ('pblancYear', 'pblancSeCode', 'pblancNo', 'pblancOdr', 'cntrwkNo', 'dcsNo', 'orntCode', 'ntatPlanDate') if d.get(k)}
                item = next(d2b_get(det_op, q).iter('item'), None)
                if item is not None: det = {c.tag: (c.text or '').strip() for c in item}
            except Exception as ex:
                print('D2B fail', det_op, type(ex).__name__, flush=True)
            if is_sidam(det): diag('시담 제외', 1); continue
            lic = det.get('lcnsLmttList', '')
            if lic and not any(k in re.sub(r'\s', '', title) for k in ('전기안전관리', '자동제어', '계측제어')) and not work_match(title, '공사', {lic}):
                diag('업종제한 제외(국방)', 1); continue
            url = d2b_link({**d, **{k: v for k, v in det.items() if v}}, 'Ntat' in op)
            region = d2b_region({**d, **det}, url)
            print('국방 지역', bno, title, '->', region or '확인 불가', flush=True)
            if region == '제외':
                DIAG['국방 지역제외 ' + bno] = {'항목': '국방 지역제외 ' + bno, '건수': 1, '오류': title}
                continue
            if region is None:
                UNKNOWN.append({'공고번호': bno, '공고명': title, '마감일시': clse, '바로가기': url or D2B_HOME})
                continue
            n = re.sub(r'[^0-9]', '', clse)
            if len(n) >= 12: clse = f'{n[:4]}-{n[4:6]}-{n[6:8]} {n[8:10]}:{n[10:12]}'
            br = pd.to_numeric(first(d, 'baseAmnt', 'bsicExpt') or first(det, 'baseAmnt', 'bsisPreparPc', 'budgetAmount') or d.get('budgetAmount'), errors='coerce')
            lr = pd.to_numeric(det.get('scsbidLwltRt'), errors='coerce')
            merged = {**d, **{k: v for k, v in det.items() if v}}
            rows.append({'구분': '국방', '공고번호': bno, '공고명': title, '업종제한': det.get('lcnsLmttList') or '확인 필요', '수요기관': first(merged, 'ornt', 'pblictInstt', 'orntNm') or '국방부', '지역': region, '범위': 2, '기초금액': float(round(br)) if pd.notna(br) and br > 0 else 0.0, '하한율': float(lr) if pd.notna(lr) and lr > 0 else 87.745, 'A값': 0.0, '마감일시': clse or '공고문참조', 'URL': d2b_link(merged, 'Ntat' in op), '상세내용': '\n'.join(f'{k}: {v}' for k, v in merged.items() if v)})
    print('D2B:', len(rows), flush=True)
    return rows

def fetch_openings():
    b_map = {}
    for s, e in get_ranges(60):
        for lop in ('getBidPblancListInfoCnstwk02', 'getBidPblancListInfoServc02'):
            for it in call_api(f'{URL_B}/{lop}', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 4):
                bno = str(it.get('bidNtceNo', ''))
                br, pr = pd.to_numeric(it.get('bssamt'), errors='coerce'), pd.to_numeric(it.get('presmptPrce'), errors='coerce')
                amt = float(br) if (pd.notna(br) and br > 0) else (round(float(pr) * 1.1) if (pd.notna(pr) and pr > 0) else 0.0)
                if bno and amt > 0: b_map[bno] = amt
    cands, seen = list(), set()
    for s, e in get_ranges(60):
        for bt, lop, bop in (('공사', 'getScsbidListSttusCnstwk', 'getBidPblancListInfoCnstwkBsisAmount02'), ('용역', 'getScsbidListSttusServc', 'getBidPblancListInfoServcBsisAmount02')):
            for it in call_api(f'{URL_S}/{lop}', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 4):
                bno, title, inst = str(it.get('bidNtceNo', '')), str(it.get('bidNtceNm', '')), str(it.get('dminsttNm') or it.get('ntceInsttNm') or '')
                if not bno or bno in seen or ('소방' in title) or ('산업안전' in title) or not title_match(title, bt) or not is_gw(f'{inst} {title}'): continue
                if any(oc in f'{inst} {title}' for oc in OTHER_CITIES) and ('영월' not in f'{inst} {title}'): continue
                seen.add(bno); cands.append((bt, bop, it))
    cands.sort(key=lambda x: str(x[2].get('rlOpengDt') or x[2].get('opengDt') or ''), reverse=True)
    rows = list()
    for bt, bop, it in cands[:40]:
        bno = str(it.get('bidNtceNo', ''))
        pp = pd.to_numeric(it.get('plnprc'), errors='coerce')
        if pd.isna(pp) or pp <= 0:
            sa, sr = pd.to_numeric(it.get('sucsfbidAmt'), errors='coerce'), pd.to_numeric(it.get('sucsfbidRate'), errors='coerce')
            if pd.notna(sa) and pd.notna(sr) and sr > 0: pp = sa / (sr / 100.0)
        ba = b_map.get(bno, 0.0)
        if ba <= 0:
            v = pd.to_numeric(next(iter(call_api(f'{URL_B}/{bop}', {'inqryDiv': '2', 'bidNtceNo': bno}, 1)), {}).get('bssamt'), errors='coerce')
            if pd.notna(v) and v > 0: ba = float(v)
        if ba > 0 and pd.notna(pp) and pp > 0:
            rate = round((float(pp) / ba) * 100, 4)
            if 97.0 <= rate <= 103.0: rows.append({'개찰일시': str(it.get('rlOpengDt') or it.get('opengDt') or ''), '구분': bt, '공고명': str(it.get('bidNtceNm', '')), '수요기관': str(it.get('dminsttNm') or it.get('ntceInsttNm') or ''), '기초금액': ba, '개찰예정가격': float(pp), '사정율': rate})
    print('Openings:', len(rows), flush=True)
    return pd.DataFrame(rows)

def get_top5(df, rng=None):
    defaults = list(((100.22, '표준 중심'), (100.12, '약강세'), (100.32, '상단 공략'), (99.88, '하단 방어'), (100.05, '평균 지지')))
    if df.empty: return defaults
    sub = df.copy()
    if rng is not None:
        f = sub[(sub['사정율'] >= 100.0 - rng) & (sub['사정율'] <= 100.0 + rng)]
        if len(f) >= 5: sub = f
    bins = np.arange(97.0, 103.2, 0.2)
    sub['bin'] = pd.cut(sub['사정율'], bins=bins, labels=list(f'{b:.2f}~{b+0.2:.2f}%' for b in bins[:-1]), right=False)
    vc = sub['bin'].value_counts()
    cands = list((round(float(sub[sub['bin'] == b]['사정율'].median()), 4), f'최다밀집({b})') for b in vc[vc > 0].head(3).index)
    cands.extend(((round(float(sub.head(10)['사정율'].median()), 4), '최근10건 추세'), (round(float(sub['사정율'].mean()), 4), '전체 평균')))
    cands.extend(defaults)
    out, used = list(), set()
    for r, m in cands:
        if r not in used: used.add(r); out.append((r, m))
        if len(out) >= 5: break
    return out

def el(n, t='', a=''):
    lt, gt = chr(60), chr(62)
    return f"{lt}{n}{' ' + a if a else ''}{gt}{t}{lt}/{n}{gt}"

def load_json(p, d):
    if os.path.exists(p):
        try:
            with open(p, 'r', encoding='utf-8') as f: return json.load(f)
        except Exception: pass
    return d

def unknown_box():
    if not UNKNOWN: return ''
    trs = ''.join(el('tr', el('td', '국방') + el('td', u['공고번호']) + el('td', el('a', escape(u['공고명']), f"href='{escape(u['바로가기'])}' target='_blank' rel='noreferrer noopener'"), "style='text-align:left'") + el('td', u['마감일시']) + el('td', '공고문에서 확인', "style='color:#b45309;font-weight:bold'")) for u in sorted(UNKNOWN, key=lambda u: u['마감일시']))
    head = el('tr', ''.join(el('th', h) for h in ('구분', '공고번호', '입찰공고명', '마감일시', '제한지역')))
    return el('div', el('h3', f'국방 공고 · 제한지역 확인 필요 ({len(UNKNOWN)}건)', "style='margin-top:0'") + el('div', '참여 가능 여부가 확인되지 않은 공고입니다. 바로가기가 없는 공고는 공고번호로 검색하세요.', "style='margin-bottom:8px;font-size:13px'") + el('table', el('thead', head) + el('tbody', trs, "id='ub'")), "class='box'")

def main():
    if not KEY: raise RuntimeError('G2B_SERVICE_KEY missing')
    df_n, df_o_new = fetch_notices(), fetch_openings()
    old_o = load_json('openings_history.json', list())
    df_o = pd.concat(list((df_o_new, pd.DataFrame(old_o))), ignore_index=True) if (not df_o_new.empty or old_o) else pd.DataFrame()
    if not df_o.empty:
        df_o = df_o[df_o.apply(lambda r: ('소방' not in str(r.get('공고명', ''))) and ('산업안전' not in str(r.get('공고명', ''))) and title_match(str(r.get('공고명', '')), str(r.get('구분', ''))) and (not any(oc in str(r.get('수요기관', '')) + str(r.get('공고명', '')) for oc in OTHER_CITIES) or '영월' in str(r.get('수요기관', '')) + str(r.get('공고명', ''))), axis=1)]
        df_o = df_o.drop_duplicates(subset=list(('개찰일시', '공고명'))).sort_values('개찰일시', ascending=False).head(150).reset_index(drop=True)
        df_o.to_json('openings_history.json', orient='records', force_ascii=False, indent=2)
    t_all, t_r2, t_r3 = get_top5(df_o), get_top5(df_o, 2), get_top5(df_o, 3)
    crows = list()
    for _, r in df_n.iterrows():
        rec = t_r3 if r['범위'] == 3 else t_r2
        bv, av, lv, d1 = float(r['기초금액'] or 0), float(r['A값'] or 0), float(r['하한율'] or 88.0), is_d1(r['마감일시'])
        item = {'구분': r['구분'], '공고번호': r['공고번호'], '공고명': ('[내일마감·최종가] ' + r['공고명']) if d1 else r['공고명'], '수요기관': r['수요기관'], '업종제한': r['업종제한'], '지역': r['지역'], '마감일시': r['마감일시'], '기초금액': bv, '하한율': lv, 'URL': r['URL'], 'D1': d1, '상세내용': r.get('상세내용', '')}
        for i, (rv, _) in enumerate(rec, 1):
            rb = ((bv * rv / 100.0 - av) * lv / 100.0) + av
            item[f'{i}순위사정율'], item[f'{i}순위투찰가'] = rv, int(np.ceil(rb)) if (bv > 0 and pd.notna(rb)) else 0
        crows.append(item)
    df_c = pd.DataFrame(crows)
    hist = load_json('bid_history.json', {})
    for it in crows:
        bno = str(it['공고번호'])
        if it['기초금액'] > 0 and (it.get('D1') or bno not in hist):
            hist[bno] = {'공고명': it['공고명'].replace('[내일마감·최종가] ', ''), '기초금액': it['기초금액'], '하한율': it['하한율'], '추천': {f'{i}순위': list((it[f'{i}순위사정율'], it[f'{i}순위투찰가'])) for i in range(1, 6) if f'{i}순위사정율' in it}}
    with open('bid_history.json', 'w', encoding='utf-8') as f: json.dump(hist, f, ensure_ascii=False, indent=2)
    hit_cnt = 0
    if not df_o.empty:
        badges, rtxts = list(), list()
        for _, r in df_o.iterrows():
            to, ro = str(r['공고명']), float(r['사정율'])
            mh = next((v for v in hist.values() if v.get('공고명') == to), None)
            bl, bd, bt_s = '-', 999.0, '-'
            if mh and '추천' in mh:
                for rk, (rv, bp) in mh['추천'].items():
                    df_v = abs(ro - float(rv))
                    if df_v < bd:
                        bd, bt_s = df_v, f"{rk} {int(bp):,}원 ({rv}%)"
                        bl = f"★ {rk} 적중! (오차 {df_v:.4f}%p)" if df_v <= 0.05 else (f"◎ {rk} 근접 (오차 {df_v:.4f}%p)" if df_v <= 0.15 else f"차이 {df_v:.4f}%p")
            else:
                for rk, (rv, _) in enumerate(t_all, 1):
                    df_v = abs(ro - float(rv))
                    if df_v < bd:
                        est_p = int(np.ceil((float(r['기초금액']) * float(rv) / 100.0) * 0.87745))
                        bd, bt_s = df_v, f"1순위 {est_p:,}원 ({rv}%)" if rk == 1 else f"기준 {rk}순위 {est_p:,}원 ({rv}%)"
                        bl = f"★ {rk}순위 사정율 적중!" if df_v <= 0.05 else (f"◎ {rk}순위 사정율 근접" if df_v <= 0.15 else '-')
            if bl.startswith('★'): hit_cnt += 1
            badges.append(bl); rtxts.append(bt_s)
        df_o['추천내역'], df_o['적중결과'] = rtxts, badges
    with pd.ExcelWriter('latest_bid_report.xlsx', engine='openpyxl') as w:
        (df_c.drop(columns=list(('URL', 'D1', '상세내용')), errors='ignore') if not df_c.empty else pd.DataFrame(list(({'안내': '신규 공고 없음'},)))).to_excel(w, sheet_name='오늘의_입찰공고', index=False)
        pd.DataFrame(list(({'순위': f'{i}순위', '사정율(%)': r, '근거': m} for i, (r, m) in enumerate(t_all, 1)))).to_excel(w, sheet_name='추천사정율5선', index=False)
        pd.DataFrame(list(DIAG.values()) or [{'항목': '기록 없음'}]).to_excel(w, sheet_name='진단', index=False)
        if UNKNOWN: pd.DataFrame(UNKNOWN).to_excel(w, sheet_name='국방_지역미확인', index=False)
        if not df_o.empty: df_o.to_excel(w, sheet_name='강원_개찰가이력', index=False)
    trs = ''.join(list(el('tr', ''.join(list((el('td', r['구분']), el('td', r['공고번호']), el('td', el('a', r['공고명'], f"href='#' onclick=\"openD2B('{r['공고번호']}');return false;\"") if r['구분'] == '국방' and not r['URL'] else el('a', r['공고명'], f"href='{r['URL']}' target='_blank' rel='noreferrer noopener'"), "style='text-align:left'"), el('td', r['수요기관']), el('td', escape(str(r['업종제한']))), el('td', r['지역']), el('td', r['마감일시'], "style='color:#dc2626;font-weight:bold'"), el('td', f"{int(r['기초금액']):,}원" if r['기초금액'] > 0 else '미공개'), el('td', f"{int(r['1순위투찰가']):,}원 ({r['1순위사정율']}%)" if r['1순위투찰가'] > 0 else '-', "style='background:#eff6ff;font-weight:bold;color:#1d4ed8'")))), "style='background:#fffbeb'" if '영월' in str(r['수요기관']) + str(r['지역']) + str(r['공고명']) else '') for _, r in df_c.iterrows())) or el('tr', el('td', '조건 일치 신규 공고가 없습니다.', "colspan='9' style='padding:24px'"))
    otrs = ''.join(list(el('tr', ''.join(list((el('td', r['개찰일시']), el('td', r['구분']), el('td', r['공고명'], "style='text-align:left'"), el('td', r['수요기관']), el('td', f"{int(r['기초금액']):,}원"), el('td', f"{int(r['개찰예정가격']):,}원"), el('td', f"{r['사정율']:.4f}%", "style='font-weight:bold'"), el('td', r.get('추천내역', '-'), "style='color:#1d4ed8;font-weight:bold'"), el('td', r.get('적중결과', '-'), "style='font-weight:bold;color:#b45309'")))), "style='background:#fef9c3'" if str(r.get('적중결과', '')).startswith('★') else ("style='background:#e0f2fe'" if str(r.get('적중결과', '')).startswith('◎') else '')) for _, r in df_o.head(25).iterrows())) or el('tr', el('td', '개찰 데이터 없음', "colspan='9' style='padding:20px'"))
    top1_r = t_all[0][0] if t_all else 100.22
    avg_s, med_s = (f"{df_o['사정율'].mean():.4f}%" if not df_o.empty else '-'), (f"{df_o['사정율'].median():.4f}%" if not df_o.empty else '-')
    lt, gt = chr(60), chr(62) 
    css = "body{font-family:'Malgun Gothic',sans-serif;background:#f1f5f9;margin:0;padding:16px;color:#1e293b}.wrap{max-width:1360px;margin:auto}.top{background:#1e3a8a;color:#fff;padding:20px;border-radius:12px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px}.btn{background:#10b981;color:#fff;padding:8px 14px;border-radius:8px;text-decoration:none;font-weight:bold;font-size:13px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:16px 0}.card{background:#fff;padding:16px;border-radius:10px;border-left:4px solid #2563eb}.box{background:#fff;padding:18px;border-radius:10px;margin-bottom:18px;overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px;text-align:center}th,td{padding:9px;border-bottom:1px solid #e2e8f0}th{background:#f8fafc}"
    head = el('head', el('meta', '', "charset='UTF-8'") + el('meta', '', "name='viewport' content='width=device-width,initial-scale=1'") + el('title', '강원도 입찰 모닝 브리핑') + el('style', css))
    top_b = el('div', el('div', el('h2', '강원도 입찰 모닝 브리핑 홈페이지', "style='margin:0 0 6px'") + el('div', f"지역: 전국(제한 없음) · 강원특별자치도 · 영월군 | 갱신: {NOW.strftime('%Y-%m-%d %H:%M (KST)')}", "style='font-size:13px;color:#cbd5e1'")) + el('a', '엑셀 다운로드', "class='btn' href='./latest_bid_report.xlsx' download"), "class='top'")
    cards = el('div', el('div', '마감 전 신규 공고' + el('h3', f'{len(df_c)}건'), "class='card'") + el('div', '1순위 추천 사정율' + el('h3', f'{top1_r:.4f}%'), "class='card' style='border-left-color:#059669'") + el('div', '강원 개찰 평균 / 중앙' + el('h3', f'{avg_s} / {med_s}'), "class='card' style='border-left-color:#d97706'") + el('div', '개찰 표본 / 추천 적중' + el('h3', f'{len(df_o)}건 / {hit_cnt}건 적중'), "class='card' style='border-left-color:#7c3aed'"), "class='cards'")
    tools = el('input', '', "id='q' placeholder='공고명·기관·공고번호 검색' oninput='flt()' style='padding:8px;width:260px;max-width:100%'").replace('</input>', '') + el('label', el('input', '', "type='checkbox' id='mil' onchange='flt()'").replace('</input>', '') + ' 국방 공고만 보기', "style='margin-left:12px'")
    box1 = el('div', el('h3', '오늘의 입찰공고 및 추천 투찰금액 (영월군 우선 · 마감임박순)', "style='margin-top:0'") + el('div', tools, "style='margin-bottom:10px'") + el('table', el('thead', el('tr', ''.join(list(el('th', h) for h in ('구분', '공고번호', '입찰공고명', '수요기관', '업종제한', '참가지역', '마감일시', '기초금액', '1순위 추천투찰가'))))) + el('tbody', trs, "id='nb'")), "class='box'")
    box2 = el('div', el('h3', '최근 강원도 개찰예정가격(개찰가) 이력 및 추천 적중 현황 (최신 25건)', "style='margin-top:0'") + el('table', el('thead', el('tr', ''.join(list(el('th', h) for h in ('개찰일시', '구분', '입찰공고명', '수요기관', '기초금액', '개찰예정가격', '사정율', '추천 투찰가(사정율)', '추천 적중여부'))))) + el('tbody', otrs)), "class='box'")
    d2b_dict = {str(r['공고번호']): {'title': str(r['공고명']), 'inst': str(r['수요기관']), 'clse': str(r['마감일시']), 'amt': f"{int(r['기초금액']):,}원" if r['기초금액'] > 0 else '미공개', 'det': str(r.get('상세내용', ''))} for _, r in df_c.iterrows() if r['구분'] == '국방'}
    modal = f"{lt}div id='d2bModal' style='display:none;position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.6);z-index:9999;justify-content:center;align-items:center'{gt}{lt}div style='background:#fff;width:92%;max-width:760px;max-height:85vh;border-radius:12px;padding:22px;overflow-y:auto'{gt}{lt}div style='display:flex;justify-content:space-between;align-items:center;border-bottom:2px solid #1e3a8a;padding-bottom:10px;margin-bottom:14px'{gt}{lt}h3 id='mTitle' style='margin:0;color:#1e3a8a'{gt}{lt}/h3{gt}{lt}button onclick=\"document.getElementById('d2bModal').style.display='none'\" style='background:#ef4444;color:#fff;border:none;border-radius:6px;padding:6px 12px;cursor:pointer;font-weight:bold'{gt}닫기 ✕{lt}/button{gt}{lt}/div{gt}{lt}div id='mMeta' style='background:#f8fafc;padding:12px;border-radius:8px;margin-bottom:12px;font-size:13px'{gt}{lt}/div{gt}{lt}div style='margin-bottom:14px'{gt}{lt}a id='mLink' href='{D2B_HOME}' target='_blank' rel='noreferrer noopener' style='display:inline-block;background:#1d4ed8;color:#fff;padding:10px 16px;border-radius:8px;text-decoration:none;font-weight:bold;font-size:13px'{gt}국방전자조달(D2B) 이동 (공고번호 자동복사) ↗{lt}/a{gt}{lt}/div{gt}{lt}pre id='mBody' style='background:#f1f5f9;padding:12px;border-radius:8px;font-size:12px;white-space:pre-wrap;word-break:break-all;max-height:360px;overflow-y:auto'{gt}{lt}/pre{gt}{lt}/div{gt}{lt}/div{gt}"
    js = f"{lt}script{gt}const D2B_DATA={json.dumps(d2b_dict, ensure_ascii=False)};function openD2B(b){{const d=D2B_DATA[b];if(!d)return;document.getElementById('mTitle').innerText='['+b+'] '+d.title;document.getElementById('mMeta').innerHTML='발주기관: '+d.inst+' | 기초금액: '+d.amt+' | 마감일시: '+d.clse;document.getElementById('mLink').onclick=function(){{navigator.clipboard.writeText(b);alert('공고번호 ['+b+'] 복사 완료! 국방전자조달 검색창에 Ctrl+V 하세요.');}};document.getElementById('mBody').innerText=d.det||'상세 내용은 국방전자조달 이동 버튼을 눌러 확인하세요.';document.getElementById('d2bModal').style.display='flex';}}{lt}/script{gt}"
    html = f"{lt}!DOCTYPE html{gt}" + el('html', head + el('body', el('div', top_b + cards + box1 + unknown_box() + box2, "class='wrap'") + modal + js + el('script', "function flt(){const q=document.getElementById('q').value.trim().toLowerCase(),m=document.getElementById('mil').checked;document.querySelectorAll('#nb tr,#ub tr').forEach(t=>{const c=t.cells[0].textContent;t.style.display=(t.textContent.toLowerCase().includes(q)&&(!m||c==='국방'))?'':'none'})}")), "lang='ko'")
    with open('index.html', 'w', encoding='utf-8') as f: f.write(html)
    print('SUCCESS', flush=True)

main()
