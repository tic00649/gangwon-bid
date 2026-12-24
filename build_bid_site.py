import os, re, json, time, requests, numpy as np, pandas as pd
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

KEY = unquote(os.environ.get('G2B_SERVICE_KEY', '')).strip()
KEYWORDS = (
    '전기공사', '전기설비', '전기보수', '전기시설', '수변전', '배전', '전력', '조명', '가로등',
    '전기안전관리', '전기안전', '안전관리대행', '안전대행', '전기점검', '전기설비점검', '자가용전기', '전기수용설비', '전기안전진단',
    '기계설비', '기계공사', '설비공사', '냉난방', '난방', '공조', '환기', '위생설비', '위생', '보일러', '급탕', '배관', '급수', '펌프', '소방', '시설보수'
)
NOW = datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)
SES = requests.Session()
URL_B = 'https://' + 'apis.data.go.kr/1230000/ad/BidPublicInfoService02'
URL_S = 'https://' + 'apis.data.go.kr/1230000/as/ScsbidInfoService'
URL_D = 'https://' + 'apis.data.go.kr/1690000/BidPblancInfoService'
D2B_HOME = 'https://' + 'www.d2b.go.kr'
G2B_HOME = 'https://' + 'www.g2b.go.kr'

BAD_RGNS = (
    '제주', '경남', '경상남도', '경기도', '서울특별시', '인천광역시',
    '충청', '충남', '충북', '전라', '전남', '전북', '경북', '경상북도',
    '부산광역시', '대구광역시', '광주광역시', '대전광역시', '울산광역시', '세종특별자치시'
)
GW_CITIES = (
    '강원', '춘천', '원주', '강릉', '동해', '태백', '속초', '삼척',
    '홍천', '횡성', '영월', '평창', '정선', '철원', '화천', '양구', '인제', '고성', '양양'
)
MIL_KEYS = (
    '육군', '공군', '해군', '국방', '국군', '국방시설본부', '재정관리단',
    '사단', '군단', '여단', '연대', '대대', '시설단', '사령부', '군지사', '전비', '함대'
)

def get_ranges(days):
    res, cur = [], NOW - timedelta(days=days)
    while cur < NOW:
        nxt = min(cur + timedelta(days=6), NOW)
        res.append((cur.strftime('%Y%m%d0000'), nxt.strftime('%Y%m%d2359')))
        cur = nxt + timedelta(minutes=1)
    return res

def call_api(url, params, max_pages=3):
    out = []
    for p in range(1, max_pages + 1):
        q = {'serviceKey': KEY, 'pageNo': p, 'numOfRows': 500, 'type': 'json', **params}
        try:
            r = SES.get(url, params=q, timeout=12)
            if r.status_code != 200:
                break
            d = r.json()
            resp = d.get('response') or d.get('응답') or {}
            if str((resp.get('header') or {}).get('resultCode', '')) not in ('', '00'):
                break
            body = resp.get('body') or {}
            items = body.get('items') or []
            if isinstance(items, dict):
                items = items.get('item') or []
            if isinstance(items, dict):
                items = [items]
            if not items:
                break
            out.extend(items)
            if len(out) >= int(body.get('totalCount', len(items))):
                break
            time.sleep(0.1)
        except Exception:
            break
    return out

def is_gw(txt):
    if any(b in txt for b in BAD_RGNS):
        return False
    return any(c in txt for c in GW_CITIES) or any(m in txt for m in MIL_KEYS) or bool(re.search(r'제\d+부대', txt))

def is_open(dt_str):
    c = re.sub(r'[^0-9]', '', str(dt_str or ''))
    try:
        if len(c) >= 12:
            return datetime.strptime(c[:12], '%Y%m%d%H%M') > NOW
        if len(c) >= 8:
            return datetime.strptime(c[:8], '%Y%m%d').replace(hour=23, minute=59) > NOW
    except Exception:
        pass
    return True

def is_d1(dt_str):
    c = re.sub(r'[^0-9]', '', str(dt_str or ''))
    try:
        if len(c) >= 8:
            return (datetime.strptime(c[:8], '%Y%m%d').date() - NOW.date()).days == 1
    except Exception:
        pass
    return False

def fetch_notices():
    rgn_map = {}
    for s, e in get_ranges(14):
        for r in call_api(f'{URL_B}/getBidPblancListInfoPrtcptPsblRgn02', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 3):
            bno = str(r.get('bidNtceNo') or '')
            rnm = str(r.get('prtcptPsblRgnNm') or r.get('IncntvRgnNm') or '')
            if bno and rnm:
                rgn_map.setdefault(bno, set()).add(rnm)

    ops = (
        ('공사', 'getBidPblancListInfoCnstwk02', 'getBidPblancListInfoCnstwkBsisAmount02'),
        ('용역', 'getBidPblancListInfoServc02', 'getBidPblancListInfoServcBsisAmount02'),
        ('물품', 'getBidPblancListInfoThng02', 'getBidPblancListInfoThngBsisAmount02')
    )
    raw, seen = [], set()
    for bt, lop, bop in ops:
        for s, e in get_ranges(14):
            for it in call_api(f'{URL_B}/{lop}', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 3):
                bno = str(it.get('bidNtceNo', ''))
                title = str(it.get('bidNtceNm', ''))
                inst = str(it.get('dminsttNm') or it.get('ntceInsttNm') or '')
                if not bno or bno in seen or not any(k in title for k in KEYWORDS) or not is_open(it.get('bidClseDt')):
                    continue
                raw_r = [x.strip() for x in (sorted(rgn_map.get(bno, set())) or [str(it.get('cnstrtsiteRgnNm', ''))]) if x.strip()]
                simp_r = sorted(set(
                    re.sub(r'^강원특별자치도\s*|^강원도\s*', '강원 ', x.split()[0] + ' ' + x.split()[1] if len(x.split()) >= 2 else x).strip()
                    for x in raw_r
                ))
                r_str = ', '.join(simp_r[:4]) + (f' 외 {len(simp_r)-4}곳' if len(simp_r) > 4 else '')
                if not is_gw(f'{inst} {r_str} {title}'):
                    continue
                is_safety = (bt == '용역') or any(sk in title for sk in ('전기안전', '안전관리', '안전대행', '전기점검', '안전진단'))
                if raw_r and not is_safety:
                    ok_r = [x for x in raw_r if ('영월' in x) or ('제한없음' in x) or ('전국' in x) or (x.strip() in ('강원특별자치도', '강원도', '강원'))]
                    if not ok_r:
                        continue
                seen.add(bno)
                raw.append((bt, bop, it, r_str or '제한없음(공고문참조)'))

    rows = []
    for bt, bop, it, r_str in raw[:35]:
        bno = str(it.get('bidNtceNo', ''))
        bi = next(iter(call_api(f'{URL_B}/{bop}', {'inqryDiv': '2', 'bidNtceNo': bno}, 1)), {})
        b_raw = pd.to_numeric(bi.get('bssamt') or it.get('bssamt'), errors='coerce')
        p_raw = pd.to_numeric(it.get('presmptPrce'), errors='coerce')
        amt = float(b_raw) if (pd.notna(b_raw) and b_raw > 0) else (round(float(p_raw) * 1.1) if (pd.notna(p_raw) and p_raw > 0) else 0.0)
        lrate = pd.to_numeric(it.get('sucsfbidLwltRate'), errors='coerce')
        if pd.isna(lrate) or lrate <= 0:
            m = re.search(r'(\d{2}(?:\.\d+)?)', str(it.get('sucsfbidMthdNm', '')))
            lrate = float(m.group(1)) if m else 88.0
        aval = 0.0
        for k in ('sftyMngcst', 'sftyChckMngcst', 'rtrfundNon', 'mrfnHealthInsrprm', 'npnInsrprm', 'odsnLngtrmrcprInsrprm'):
            v = pd.to_numeric(bi.get(k), errors='coerce')
            if pd.notna(v) and v > 0:
                aval += float(v)
        inst = str(it.get('dminsttNm') or it.get('ntceInsttNm') or '')
        rows.append({
            '구분': bt, '공고번호': bno, '공고명': str(it.get('bidNtceNm', '')),
            '수요기관': inst, '지역': r_str,
            '범위': 3 if any(k in inst for k in ('시', '군', '구', '도', '교육청')) else 2,
            '기초금액': amt, '하한율': float(lrate), 'A값': aval,
            '마감일시': str(it.get('bidClseDt', '')),
            'URL': str(it.get('bidNtceDtlUrl') or G2B_HOME), '상세내용': ''
        })

    gw_chk = GW_CITIES + ('1군지사', '36사단', '11사단', '12사단', '21사단', '15사단', '27사단', '7사단', '2사단', '3사단', '2군단', '3군단', '8군단', '18전비', '8전비', '1함대')
    d2b_ops = (
        ('getFcltyCmpetBidPblancList', 'getFcltyCmpetBidPblancDetail'),
        ('getFcltyOthbcVltrnNtatPlanList', 'getFcltyOthbcVltrnNtatPlanDetail'),
        ('getDmstcCmpetBidPblancList', 'getDmstcCmpetBidPblancDetail'),
        ('getDmstcOthbcVltrnNtatPlanList', 'getDmstcOthbcVltrnNtatPlanDetail')
    )
    for op, det_op in d2b_ops:
        try:
            q1 = {'serviceKey': KEY, 'pageNo': 1, 'numOfRows': 100}
            r1 = SES.get(f'{URL_D}/{op}', params=q1, timeout=15)
            if r1.status_code != 200:
                continue
            root = ET.fromstring(r1.text)
            lp = max(1, (int(root.findtext('.//totalCount') or 0) + 99) // 100)
            for pg in sorted(set([1, max(1, lp - 1), lp])):
                rt = root if pg == 1 else ET.fromstring(SES.get(f'{URL_D}/{op}', params={**q1, 'pageNo': pg}, timeout=15).text)
                for item in rt.iter('item'):
                    d = {c.tag: (c.text or '').strip() for c in item}
                    bno = d.get('cntrwkNo') or d.get('dcsNo') or d.get('pblancNo') or d.get('bidPblancNo') or ''
                    title = d.get('cntrwkNm') or d.get('bidNm') or d.get('pblancNm') or d.get('bidPblancNm') or ''
                    inst = (
                        d.get('cntrctInsttNm') or d.get('jrsdInsttNm') or d.get('ordInsttNm') or
                        d.get('rqstInsttNm') or d.get('orinstNm') or d.get('dminsttNm') or
                        next((v for k, v in d.items() if ('InsttNm' in k or 'insttNm' in k or 'Orinst' in k or 'DeptNm' in k) and v and '방위사업청' not in v), '') or
                        '국방부(부대참조)'
                    )
                    raw_c = next((v for k, v in d.items() if ('ClosDt' in k or 'closDt' in k or 'ClosDe' in k) and v), '')
                    cn = re.sub(r'[^0-9]', '', raw_c)
                    clse = f'{cn[:4]}-{cn[4:6]}-{cn[6:8]} {cn[8:10]}:{cn[10:12]}' if len(cn) >= 12 else (f'{cn[:4]}-{cn[4:6]}-{cn[6:8]}' if len(cn) >= 8 else (raw_c or '공고문참조'))
                    if not bno or bno in seen or not any(k in title for k in KEYWORDS) or not is_open(clse):
                        continue
                    det_full, det_txt = '', f"{inst} {title} {d.get('cnstrtsiteRgnNm', '')} {d.get('areaNm', '')}"
                    try:
                        dr = SES.get(f'{URL_D}/{det_op}', params={'serviceKey': KEY, 'cntrwkNo': bno, 'dcsNo': bno, 'pblancNo': bno, 'bidPblancNo': bno, 'ntatPlanNo': bno}, timeout=8)
                        if dr.status_code == 200:
                            droot = ET.fromstring(dr.text)
                            det_pairs = [
                                f'{c.tag}: {(c.text or "").strip()}'
