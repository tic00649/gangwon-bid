import os, re, json, time, requests, numpy as np, pandas as pd
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

KEY = unquote(os.environ.get('G2B_SERVICE_KEY', '')).strip()
KEYWORDS = ('전기공사','전기설비','전기보수','전기시설','수변전','배전','전력','조명','가로등','전기안전관리','전기안전','안전관리대행','안전대행','전기점검','전기설비점검','자가용전기','전기수용설비','전기안전진단','기계설비','기계공사','설비공사','냉난방','난방','공조','환기','위생설비','위생','보일러','급탕','배관','급수','펌프','소방','시설보수')
NOW = datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)
SES = requests.Session()
URL_B = 'https://' + 'apis.data.go.kr/1230000/ad/BidPublicInfoService02'
URL_S = 'https://' + 'apis.data.go.kr/1230000/as/ScsbidInfoService'
URL_D = 'https://' + 'apis.data.go.kr/1690000/BidPblancInfoService'
D2B_HOME = 'https://' + 'www.d2b.go.kr'
G2B_HOME = 'https://' + 'www.g2b.go.kr'
BAD_RGNS = ('제주','경남','경상남도','경기도','서울특별시','인천광역시','충청','충남','충북','전라','전남','전북','경북','경상북도','부산광역시','대구광역시','광주광역시','대전광역시','울산광역시','세종특별자치시')
GW_CITIES = ('강원','춘천','원주','강릉','동해','태백','속초','삼척','홍천','횡성','영월','평창','정선','철원','화천','양구','인제','고성','양양')
MIL_KEYS = ('육군','공군','해군','국방','국군','국방시설본부','재정관리단','사단','군단','여단','연대','대대','시설단','사령부','군지사','전비','함대')

def get_ranges(days):
    res, cur = list(), NOW - timedelta(days=days)
    while cur < NOW:
        nxt = min(cur + timedelta(days=6), NOW)
        res.append((cur.strftime('%Y%m%d0000'), nxt.strftime('%Y%m%d2359')))
        cur = nxt + timedelta(minutes=1)
    return res

def call_api(url, params, max_pages=3):
    out = list()
    for p in range(1, max_pages + 1):
        try:
            r = SES.get(url, params={'serviceKey': KEY, 'pageNo': p, 'numOfRows': 500, 'type': 'json', **params}, timeout=12)
            if r.status_code != 200: break
            resp = r.json().get('response') or {}
            if str((resp.get('header') or {}).get('resultCode', '')) not in ('', '00'): break
            body = resp.get('body') or {}
            items = body.get('items') or list()
            if isinstance(items, dict): items = items.get('item') or list((items,))
            if not items: break
            out.extend(items)
            if len(out) >= int(body.get('totalCount', len(items))): break
            time.sleep(0.1)
        except Exception: break
    return out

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
    for s, e in get_ranges(14):
        for r in call_api(f'{URL_B}/getBidPblancListInfoPrtcptPsblRgn02', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 3):
            bno, rnm = str(r.get('bidNtceNo') or ''), str(r.get('prtcptPsblRgnNm') or r.get('IncntvRgnNm') or '')
            if bno and rnm: rgn_map.setdefault(bno, set()).add(rnm)
    raw, seen = list(), set()
    for bt, lop, bop in (('공사','getBidPblancListInfoCnstwk02','getBidPblancListInfoCnstwkBsisAmount02'),('용역','getBidPblancListInfoServc02','getBidPblancListInfoServcBsisAmount02'),('물품','getBidPblancListInfoThng02','getBidPblancListInfoThngBsisAmount02')):
        for s, e in get_ranges(14):
            for it in call_api(f'{URL_B}/{lop}', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 3):
                bno, title, inst = str(it.get('bidNtceNo', '')), str(it.get('bidNtceNm', '')), str(it.get('dminsttNm') or it.get('ntceInsttNm') or '')
                if not bno or bno in seen or not any(k in title for k in KEYWORDS) or not is_open(it.get('bidClseDt')): continue
                raw_r = list(x.strip() for x in (sorted(rgn_map.get(bno, set())) or list((str(it.get('cnstrtsiteRgnNm', '')),))) if x.strip())
                simp_r = sorted(set(re.sub(r'^강원특별자치도\s*|^강원도\s*', '강원 ', ' '.join(x.split()[:2])).strip() for x in raw_r))
                r_str = ', '.join(simp_r[:4]) + (f' 외 {len(simp_r)-4}곳' if len(simp_r) > 4 else '')
                if not is_gw(f'{inst} {r_str} {title}'): continue
                is_safety = (bt == '용역') or any(sk in title for sk in ('전기안전','안전관리','안전대행','전기점검','안전진단'))
                if raw_r and not is_safety and not any(('영월' in x) or ('제한없음' in x) or ('전국' in x) or (x.strip() in ('강원특별자치도','강원도','강원')) for x in raw_r): continue
                seen.add(bno); raw.append((bt, bop, it, r_str or '제한없음(공고문참조)'))
    rows = list()
    for bt, bop, it, r_str in raw[:35]:
        bno = str(it.get('bidNtceNo', ''))
        bi = next(iter(call_api(f'{URL_B}/{bop}', {'inqryDiv': '2', 'bidNtceNo': bno}, 1)), {})
        br, pr = pd.to_numeric(bi.get('bssamt') or it.get('bssamt'), errors='coerce'), pd.to_numeric(it.get('presmptPrce'), errors='coerce')
        amt = float(br) if (pd.notna(br) and br > 0) else (round(float(pr) * 1.1) if (pd.notna(pr) and pr > 0) else 0.0)
        lr = pd.to_numeric(it.get('sucsfbidLwltRate'), errors='coerce')
        if pd.isna(lr) or lr <= 0:
            m = re.search(r'(\d{2}(?:\.\d+)?)', str(it.get('sucsfbidMthdNm', '')))
            lr = float(m.group(1)) if m else 88.0
        aval = sum(float(pd.to_numeric(bi.get(k), errors='coerce')) for k in ('sftyMngcst','sftyChckMngcst','rtrfundNon','mrfnHealthInsrprm','npnInsrprm','odsnLngtrmrcprInsrprm') if pd.notna(pd.to_numeric(bi.get(k), errors='coerce')) and pd.to_numeric(bi.get(k), errors='coerce') > 0)
        inst = str(it.get('dminsttNm') or it.get('ntceInsttNm') or '')
        rows.append({'구분': bt, '공고번호': bno, '공고명': str(it.get('bidNtceNm', '')), '수요기관': inst, '지역': r_str, '범위': 3 if any(k in inst for k in ('시','군','구','도','교육청')) else 2, '기초금액': amt, '하한율': float(lr), 'A값': aval, '마감일시': str(it.get('bidClseDt', '')), 'URL': str(it.get('bidNtceDtlUrl') or G2B_HOME), '상세내용': ''})
    gw_chk = GW_CITIES + ('1군지사','36사단','11사단','12사단','21사단','15사단','27사단','7사단','2사단','3사단','2군단','3군단','8군단','18전비','8전비','1함대')
    for op, det_op in (('getFcltyCmpetBidPblancList','getFcltyCmpetBidPblancDetail'),('getFcltyOthbcVltrnNtatPlanList','getFcltyOthbcVltrnNtatPlanDetail'),('getDmstcCmpetBidPblancList','getDmstcCmpetBidPblancDetail'),('getDmstcOthbcVltrnNtatPlanList','getDmstcOthbcVltrnNtatPlanDetail')):
        try:
            q1 = {'serviceKey': KEY, 'pageNo': 1, 'numOfRows': 100}
            r1 = SES.get(f'{URL_D}/{op}', params=q1, timeout=15)
            if r1.status_code != 200: continue
            root = ET.fromstring(r1.text)
            lp = max(1, (int(root.findtext('.//totalCount') or 0) + 99) // 100)
            for pg in sorted(set((1, max(1, lp - 1), lp))):
                rt = root if pg == 1 else ET.fromstring(SES.get(f'{URL_D}/{op}', params={**q1, 'pageNo': pg}, timeout=15).text)
                for item in rt.iter('item'):
                    d = {c.tag: (c.text or '').strip() for c in item}
                    bno = d.get('cntrwkNo') or d.get('dcsNo') or d.get('pblancNo') or d.get('bidPblancNo') or ''
                    title = d.get('cntrwkNm') or d.get('bidNm') or d.get('pblancNm') or d.get('bidPblancNm') or ''
                    inst = d.get('cntrctInsttNm') or d.get('jrsdInsttNm') or d.get('ordInsttNm') or d.get('rqstInsttNm') or d.get('orinstNm') or d.get('dminsttNm') or next((v for k, v in d.items() if ('InsttNm' in k or 'insttNm' in k or 'Orinst' in k or 'DeptNm' in k) and v and '방위사업청' not in v), '') or '국방부(부대참조)'
                    raw_c = next((v for k, v in d.items() if ('ClosDt' in k or 'closDt' in k or 'ClosDe' in k) and v), '')
                    cn = re.sub(r'[^0-9]', '', raw_c)
                    clse = f'{cn[:4]}-{cn[4:6]}-{cn[6:8]} {cn[8:10]}:{cn[10:12]}' if len(cn) >= 12 else (f'{cn[:4]}-{cn[4:6]}-{cn[6:8]}' if len(cn) >= 8 else (raw_c or '공고문참조'))
                    if not bno or bno in seen or not any(k in title for k in KEYWORDS) or not is_open(clse): continue
                    det_full, det_txt = '', f"{inst} {title} {d.get('cnstrtsiteRgnNm', '')} {d.get('areaNm', '')}"
                    try:
                        dr = SES.get(f'{URL_D}/{det_op}', params={'serviceKey': KEY, 'cntrwkNo': bno, 'dcsNo': bno, 'pblancNo': bno, 'bidPblancNo': bno, 'ntatPlanNo': bno}, timeout=8)
                        if dr.status_code == 200:
                            droot = ET.fromstring(dr.text)
                            det_full = '\n'.join(dict.fromkeys(f'{c.tag}: {(c.text or "").strip()}' for c in droot.iter() if (c.text or '').strip() and c.tag not in ('resultCode','resultMsg','numOfRows','pageNo','totalCount')))
                            det_txt += ' ' + ' '.join((c.text or '').strip() for c in droot.iter() if c.text)
                            if '방위사업청' in inst or '부대참조' in inst:
                                di = next(((c.text or '').strip() for c in droot.iter() if ('InsttNm' in c.tag or 'insttNm' in c.tag or 'Orinst' in c.tag or 'DeptNm' in c.tag) and (c.text or '').strip() and '방위사업청' not in (c.text or '')), '')
                                if di: inst = di
                            if clse == '공고문참조':
                                dc = next(((c.text or '').strip() for c in droot.iter() if ('ClosDt' in c.tag or 'closDt' in c.tag or 'ClosDe' in c.tag) and (c.text or '').strip()), '')
                                dn = re.sub(r'[^0-9]', '', dc)
                                if len(dn) >= 12: clse = f'{dn[:4]}-{dn[4:6]}-{dn[6:8]} {dn[8:10]}:{dn[10:12]}'
                                elif len(dn) >= 8: clse = f'{dn[:4]}-{dn[4:6]}-{dn[6:8]}'
                    except Exception: pass
                    if any(b in det_txt for b in BAD_RGNS): continue
                    seen.add(bno)
                    br = pd.to_numeric(d.get('baseAmnt') or d.get('bsicExpt') or d.get('budgetAmount'), errors='coerce')
                    rows.append({'구분': '국방', '공고번호': bno, '공고명': title, '수요기관': inst, '지역': '강원' if any(g in det_txt for g in gw_chk) else '전국', '범위': 2, '기초금액': float(round(float(br))) if (pd.notna(br) and br > 0) else 0.0, '하한율': 87.745, 'A값': 0.0, '마감일시': clse, 'URL': D2B_HOME, '상세내용': det_full})
        except Exception: pass
    df = pd.DataFrame(rows)
    print('Notices:', len(df), flush=True)
    if df.empty: return df
    df['yw'] = df.apply(lambda x: 0 if '영월' in str(x.get('수요기관','')) + str(x.get('지역','')) + str(x.get('공고명','')) else 1, axis=1)
    return df.sort_values(list(('yw', '마감일시'))).drop(columns=list(('yw',))).reset_index(drop=True)
