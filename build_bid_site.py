import os, re, json, time, requests, numpy as np, pandas as pd
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

KEY = unquote(os.environ.get('G2B_SERVICE_KEY', '')).strip()
KW_MAP = {
    '공사': ('전기공사', '기계설비', '기계공사', '설비공사'),
    '용역': ('전기안전관리대행', '전기안전관리', '전기안전대행', '전기안전', '안전관리대행'),
    '물품': ('자동제어', '계측제어'),
    '국방': ('전기공사', '기계설비', '기계공사', '설비공사', '전기안전관리대행', '전기안전관리', '자동제어', '계측제어')
}
KEYWORDS = tuple(set(sum(KW_MAP.values(), ())))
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
    res, cur = [], NOW - timedelta(days=days)
    while cur < NOW:
        nxt = min(cur + timedelta(days=6), NOW)
        res.append((cur.strftime('%Y%m%d0000'), nxt.strftime('%Y%m%d2359')))
        cur = nxt + timedelta(minutes=1)
    return res

def call_api(url, params, max_pages=3):
    out = []
    for p in range(1, max_pages + 1):
        try:
            r = SES.get(url, params={'serviceKey': KEY, 'pageNo': p, 'numOfRows': 500, 'type': 'json', **params}, timeout=12)
            if r.status_code != 200: break
            resp = r.json().get('response') or {}
            if str((resp.get('header') or {}).get('resultCode', '')) not in ('', '00'): break
            body = resp.get('body') or {}
            items = body.get('items') or []
            if isinstance(items, dict): items = items.get('item') or [items]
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
    for s, e in get_ranges(30):
        for r in call_api(f'{URL_B}/getBidPblancListInfoPrtcptPsblRgn02', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 3):
            bno, rnm = str(r.get('bidNtceNo') or ''), str(r.get('prtcptPsblRgnNm') or r.get('IncntvRgnNm') or '')
            if bno and rnm: rgn_map.setdefault(bno, set()).add(rnm)
    raw, seen = [], set()
    for bt, lop, bop in (('공사','getBidPblancListInfoCnstwk02','getBidPblancListInfoCnstwkBsisAmount02'),('용역','getBidPblancListInfoServc02','getBidPblancListInfoServcBsisAmount02'),('물품','getBidPblancListInfoThng02','getBidPblancListInfoThngBsisAmount02')):
        for s, e in get_ranges(30):
            for it in call_api(f'{URL_B}/{lop}', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 3):
                bno, title, inst = str(it.get('bidNtceNo', '')), str(it.get('bidNtceNm', '')), str(it.get('dminsttNm') or it.get('ntceInsttNm') or '')
                if not bno or bno in seen or not any(k in title for k in KW_MAP.get(bt, KEYWORDS)) or not is_open(it.get('bidClseDt')): continue
                raw_r = [x.strip() for x in (sorted(rgn_map.get(bno, set())) or [str(it.get('cnstrtsiteRgnNm', ''))]) if x.strip()]
                simp_r = sorted(set(re.sub(r'^강원특별자치도\s*|^강원도\s*', '강원 ', ' '.join(x.split()[:2])).strip() for x in raw_r))
                r_str = ', '.join(simp_r[:4]) + (f' 외 {len(simp_r)-4}곳' if len(simp_r) > 4 else '')
                if not is_gw(f'{inst} {r_str} {title}') and not (bt == '용역' and any(k in title for k in ('전기안전', '안전관리')) and not any(b in f'{inst} {r_str} {title}' for b in BAD_RGNS)): continue
                is_safety = (bt == '용역')
                if raw_r and not is_safety and not any(('영월' in x) or ('제한없음' in x) or ('전국' in x) or (x.strip() in ('강원특별자치도','강원도','강원')) for x in raw_r): continue
                seen.add(bno); raw.append((bt, bop, it, r_str or '전국'))
    rows = []
    for bt, bop, it, r_str in raw[:80]:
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
            for pg in sorted(set([1, max(1, lp - 1), lp])):
                rt = root if pg == 1 else ET.fromstring(SES.get(f'{URL_D}/{op}', params={**q1, 'pageNo': pg}, timeout=15).text)
                for item in rt.iter('item'):
                    d = {c.tag: (c.text or '').strip() for c in item}
                    bno = d.get('cntrwkNo') or d.get('dcsNo') or d.get('pblancNo') or d.get('bidPblancNo') or ''
                    title = d.get('cntrwkNm') or d.get('bidNm') or d.get('pblancNm') or d.get('bidPblancNm') or ''
                    inst = d.get('cntrctInsttNm') or d.get('jrsdInsttNm') or d.get('ordInsttNm') or d.get('rqstInsttNm') or d.get('orinstNm') or d.get('dminsttNm') or next((v for k, v in d.items() if ('InsttNm' in k or 'insttNm' in k or 'Orinst' in k or 'DeptNm' in k) and v and '방위사업청' not in v), '') or '국방부(부대참조)'
                    raw_c = next((v for k, v in d.items() if ('ClosDt' in k or 'closDt' in k or 'ClosDe' in k) and v), '')
                    cn = re.sub(r'[^0-9]', '', raw_c)
                    clse = f'{cn[:4]}-{cn[4:6]}-{cn[6:8]} {cn[8:10]}:{cn[10:12]}' if len(cn) >= 12 else (f'{cn[:4]}-{cn[4:6]}-{cn[6:8]}' if len(cn) >= 8 else (raw_c or '공고문참조'))
                    if not bno or bno in seen or not any(k in title for k in KW_MAP.get(bt, KEYWORDS)) or not is_open(clse): continue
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
    return df.sort_values(['yw', '마감일시']).drop(columns=['yw']).reset_index(drop=True)

def fetch_openings():
    b_map = {}
    for s, e in get_ranges(60):
        for lop in ('getBidPblancListInfoCnstwk02', 'getBidPblancListInfoServc02'):
            for it in call_api(f'{URL_B}/{lop}', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 3):
                bno = str(it.get('bidNtceNo', ''))
                br, pr = pd.to_numeric(it.get('bssamt'), errors='coerce'), pd.to_numeric(it.get('presmptPrce'), errors='coerce')
                amt = float(br) if (pd.notna(br) and br > 0) else (round(float(pr) * 1.1) if (pd.notna(pr) and pr > 0) else 0.0)
                if bno and amt > 0: b_map[bno] = amt
    cands, seen = [], set()
    for s, e in get_ranges(60):
        for bt, lop, bop in (('공사','getScsbidListSttusCnstwk','getBidPblancListInfoCnstwkBsisAmount02'),('용역','getScsbidListSttusServc','getBidPblancListInfoServcBsisAmount02')):
            for it in call_api(f'{URL_S}/{lop}', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 3):
                bno, title, inst = str(it.get('bidNtceNo', '')), str(it.get('bidNtceNm', '')), str(it.get('dminsttNm') or it.get('ntceInsttNm') or '')
                other_cities = ('춘천','원주','강릉','동해','태백','속초','삼척','홍천','횡성','평창','정선','철원','화천','양구','인제','고성','양양')
                if not bno or bno in seen or ('소방' in title) or ('산업안전' in title) or not any(k in title for k in KW_MAP.get(bt, KEYWORDS)) or not is_gw(f'{inst} {title}'): continue
                if any(oc in f'{inst} {title}' for oc in other_cities) and ('영월' not in f'{inst} {title}'): continue
                seen.add(bno); cands.append((bt, bop, it))
    cands.sort(key=lambda x: str(x[2].get('rlOpengDt') or x[2].get('opengDt') or ''), reverse=True)
    rows = []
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
    if df.empty: return [(100.22,'표준 중심'),(100.12,'약강세'),(100.32,'상단 공략'),(99.88,'하단 방어'),(100.05,'평균 지지')]
    sub = df.copy()
    if rng is not None:
        f = sub[(sub['사정율'] >= 100.0 - rng) & (sub['사정율'] <= 100.0 + rng)]
        if len(f) >= 5: sub = f
    bins = np.arange(97.0, 103.2, 0.2)
    sub['bin'] = pd.cut(sub['사정율'], bins=bins, labels=[f'{b:.2f}~{b+0.2:.2f}%' for b in bins[:-1]], right=False)
    vc = sub['bin'].value_counts()
    cands = [(round(float(sub[sub['bin']==b]['사정율'].median()), 4), f'최다밀집({b})') for b in vc[vc>0].head(3).index] + [(round(float(sub.head(10)['사정율'].median()), 4), '최근10건 추세'), (round(float(sub['사정율'].mean()), 4), '전체 평균')]
    out, used = [], set()
    for r, m in cands:
        if r not in used: used.add(r); out.append((r, m))
        if len(out) >= 5: break
    return out

def el(n, t='', a=''):
    lt, gt = chr(60), chr(62)
    return f"{lt}{n}{' '+a if a else ''}{gt}{t}{lt}/{n}{gt}"

def load_json(p, d):
    if os.path.exists(p):
        try:
            with open(p, 'r', encoding='utf-8') as f: return json.load(f)
        except Exception: pass
    return d

def main():
    if not KEY: raise RuntimeError('G2B_SERVICE_KEY missing')
    df_n, df_o_new = fetch_notices(), fetch_openings()
    old_o = load_json('openings_history.json', [])
    df_o = pd.concat([df_o_new, pd.DataFrame(old_o)], ignore_index=True) if (not df_o_new.empty or old_o) else pd.DataFrame()
    if not df_o.empty:
        other_c = ('춘천','원주','강릉','동해','태백','속초','삼척','홍천','횡성','평창','정선','철원','화천','양구','인제','고성','양양')
        df_o = df_o[df_o.apply(lambda r: ('소방' not in str(r['공고명'])) and ('산업안전' not in str(r['공고명'])) and any(k in str(r['공고명']) for k in KW_MAP.get(str(r['구분']), KEYWORDS)) and (not any(oc in str(r['수요기관'])+str(r['공고명']) for oc in other_c) or '영월' in str(r['수요기관'])+str(r['공고명'])), axis=1)]
    if not df_o.empty:
        df_o = df_o.drop_duplicates(subset=['개찰일시','공고명']).sort_values('개찰일시', ascending=False).head(150).reset_index(drop=True)
        df_o.to_json('openings_history.json', orient='records', force_ascii=False, indent=2)
    t_all, t_r2, t_r3 = get_top5(df_o), get_top5(df_o, 2), get_top5(df_o, 3)
    crows = []
    for _, r in df_n.iterrows():
        rec = t_r3 if r['범위'] == 3 else t_r2
        bv, av, lv, d1 = float(r['기초금액'] or 0), float(r['A값'] or 0), float(r['하한율'] or 88.0), is_d1(r['마감일시'])
        item = {'구분': r['구분'], '공고번호': r['공고번호'], '공고명': ('[내일마감·최종가] ' + r['공고명']) if d1 else r['공고명'], '수요기관': r['수요기관'], '지역': r['지역'], '마감일시': r['마감일시'], '기초금액': bv, '하한율': lv, 'URL': r['URL'], 'D1': d1, '상세내용': r.get('상세내용', '')}
        for i, (rv, _) in enumerate(rec, 1):
            rb = ((bv * rv / 100.0 - av) * lv / 100.0) + av
            item[f'{i}순위사정율'], item[f'{i}순위투찰가'] = rv, int(np.ceil(rb)) if (bv > 0 and pd.notna(rb)) else 0
        crows.append(item)
    df_c = pd.DataFrame(crows)
    hist = load_json('bid_history.json', {})
    for it in crows:
        bno = str(it['공고번호'])
        if it['기초금액'] > 0 and (it.get('D1') or bno not in hist):
            hist[bno] = {'공고명': it['공고명'].replace('[내일마감·최종가] ', ''), '기초금액': it['기초금액'], '하한율': it['하한율'], '추천': {f'{i}순위': [it[f'{i}순위사정율'], it[f'{i}순위투찰가']] for i in range(1, 6)}}
    with open('bid_history.json', 'w', encoding='utf-8') as f: json.dump(hist, f, ensure_ascii=False, indent=2)
    hit_cnt = 0
    if not df_o.empty:
        other_c = ('춘천','원주','강릉','동해','태백','속초','삼척','홍천','횡성','평창','정선','철원','화천','양구','인제','고성','양양')
        df_o = df_o[df_o.apply(lambda r: ('소방' not in str(r['공고명'])) and ('산업안전' not in str(r['공고명'])) and any(k in str(r['공고명']) for k in KW_MAP.get(str(r['구분']), KEYWORDS)) and (not any(oc in str(r['수요기관'])+str(r['공고명']) for oc in other_c) or '영월' in str(r['수요기관'])+str(r['공고명'])), axis=1)]
    if not df_o.empty:
        badges, rtxts = [], []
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
                        bd, bt_s = df_v, f"기준 {rk}순위 ({rv}%)"
                        bl = f"★ {rk}순위 사정율 적중!" if df_v <= 0.05 else (f"◎ {rk}순위 사정율 근접" if df_v <= 0.15 else '-')
            if bl.startswith('★'): hit_cnt += 1
            badges.append(bl); rtxts.append(bt_s)
        df_o['추천내역'], df_o['적중결과'] = rtxts, badges
    with pd.ExcelWriter('latest_bid_report.xlsx', engine='openpyxl') as w:
        (df_c.drop(columns=['URL','D1','상세내용'], errors='ignore') if not df_c.empty else pd.DataFrame([{'안내':'신규 공고 없음'}])).to_excel(w, sheet_name='오늘의_입찰공고', index=False)
        pd.DataFrame([{'순위':f'{i}순위','사정율(%)':r,'근거':m} for i,(r,m) in enumerate(t_all,1)]).to_excel(w, sheet_name='추천사정율5선', index=False)
        if not df_o.empty:
                other_c = ('춘천','원주','강릉','동해','태백','속초','삼척','홍천','횡성','평창','정선','철원','화천','양구','인제','고성','양양')
                df_o = df_o[df_o.apply(lambda r: ('소방' not in str(r['공고명'])) and ('산업안전' not in str(r['공고명'])) and any(k in str(r['공고명']) for k in KW_MAP.get(str(r['구분']), KEYWORDS)) and (not any(oc in str(r['수요기관'])+str(r['공고명']) for oc in other_c) or '영월' in str(r['수요기관'])+str(r['공고명'])), axis=1)]
    if not df_o.empty: df_o.to_excel(w, sheet_name='강원_개찰가이력', index=False)
    trs = ''.join([el('tr', ''.join([el('td',r['구분']),el('td',r['공고번호']),el('td',el('a',r['공고명'],f"href='#' onclick=\"openD2B('{r['공고번호']}');return false;\"") if r['구분']=='국방' else el('a',r['공고명'],f"href='{r['URL']}' target='_blank' rel='noreferrer noopener'"),"style='text-align:left'"),el('td',r['수요기관']),el('td',r['지역']),el('td',r['마감일시'],"style='color:#dc2626;font-weight:bold'"),el('td',f"{int(r['기초금액']):,}원" if r['기초금액']>0 else '미공개'),el('td',f"{int(r['1순위투찰가']):,}원 ({r['1순위사정율']}%)" if r['1순위투찰가']>0 else '-',"style='background:#eff6ff;font-weight:bold;color:#1d4ed8'")]), "style='background:#fffbeb'" if '영월' in str(r['수요기관'])+str(r['지역'])+str(r['공고명']) else '') for _, r in df_c.iterrows()]) or el('tr', el('td','조건 일치 신규 공고가 없습니다.',"colspan='9' style='padding:24px'"))
    otrs = ''.join([el('tr', ''.join([el('td',r['개찰일시']),el('td',r['구분']),el('td',r['공고명'],"style='text-align:left'"),el('td',r['수요기관']),el('td',f"{int(r['기초금액']):,}원"),el('td',f"{int(r['개찰예정가격']):,}원"),el('td',f"{r['사정율']:.4f}%","style='font-weight:bold'"),el('td',r.get('추천내역','-'),"style='color:#1d4ed8;font-weight:bold'"),el('td',r.get('적중결과','-'),"style='font-weight:bold;color:#b45309'")]), "style='background:#fef9c3'" if str(r.get('적중결과','')).startswith('★') else ("style='background:#e0f2fe'" if str(r.get('적중결과','')).startswith('◎') else '')) for _, r in df_o.head(25).iterrows()]) or el('tr', el('td','개찰 데이터 없음',"colspan='9' style='padding:20px'"))
    top1_r = t_all[0][0] if t_all else 100.22
    avg_s, med_s = (f"{df_o['사정율'].mean():.4f}%" if not df_o.empty else '-'), (f"{df_o['사정율'].median():.4f}%" if not df_o.empty else '-')
    lt, gt = chr(60), chr(62)
    css = "body{font-family:'Malgun Gothic',sans-serif;background:#f1f5f9;margin:0;padding:16px;color:#1e293b}.wrap{max-width:1360px;margin:auto}.top{background:#1e3a8a;color:#fff;padding:20px;border-radius:12px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px}.btn{background:#10b981;color:#fff;padding:8px 14px;border-radius:8px;text-decoration:none;font-weight:bold;font-size:13px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:16px 0}.card{background:#fff;padding:16px;border-radius:10px;border-left:4px solid #2563eb}.box{background:#fff;padding:18px;border-radius:10px;margin-bottom:18px;overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px;text-align:center}th,td{padding:9px;border-bottom:1px solid #e2e8f0}th{background:#f8fafc}"
    head = el('head', el('meta','',"charset='UTF-8'")+el('meta','',"name='viewport' content='width=device-width,initial-scale=1'")+el('title','강원도 입찰 모닝 브리핑')+el('style',css))


def fetch_openings():
    b_map = {}
    for s, e in get_ranges(60):
        for lop in ('getBidPblancListInfoCnstwk02', 'getBidPblancListInfoServc02'):
            for it in call_api(f'{URL_B}/{lop}', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 3):
                bno = str(it.get('bidNtceNo', ''))
                br, pr = pd.to_numeric(it.get('bssamt'), errors='coerce'), pd.to_numeric(it.get('presmptPrce'), errors='coerce')
                amt = float(br) if (pd.notna(br) and br > 0) else (round(float(pr) * 1.1) if (pd.notna(pr) and pr > 0) else 0.0)
                if bno and amt > 0: b_map[bno] = amt
    cands, seen = [], set()
    for s, e in get_ranges(60):
        for bt, lop, bop in (('공사','getScsbidListSttusCnstwk','getBidPblancListInfoCnstwkBsisAmount02'),('용역','getScsbidListSttusServc','getBidPblancListInfoServcBsisAmount02')):
            for it in call_api(f'{URL_S}/{lop}', {'inqryDiv': '1', 'inqryBgnDt': s, 'inqryEndDt': e}, 3):
                bno, title, inst = str(it.get('bidNtceNo', '')), str(it.get('bidNtceNm', '')), str(it.get('dminsttNm') or it.get('ntceInsttNm') or '')
                other_cities = ('춘천','원주','강릉','동해','태백','속초','삼척','홍천','횡성','평창','정선','철원','화천','양구','인제','고성','양양')
                if not bno or bno in seen or ('소방' in title) or ('산업안전' in title) or not any(k in title for k in KW_MAP.get(bt, KEYWORDS)) or not is_gw(f'{inst} {title}'): continue
                if any(oc in f'{inst} {title}' for oc in other_cities) and ('영월' not in f'{inst} {title}'): continue
                seen.add(bno); cands.append((bt, bop, it))
    cands.sort(key=lambda x: str(x[2].get('rlOpengDt') or x[2].get('opengDt') or ''), reverse=True)
    rows = []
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
    if df.empty: return [(100.22,'표준 중심'),(100.12,'약강세'),(100.32,'상단 공략'),(99.88,'하단 방어'),(100.05,'평균 지지')]
    sub = df.copy()
    if rng is not None:
        f = sub[(sub['사정율'] >= 100.0 - rng) & (sub['사정율'] <= 100.0 + rng)]
        if len(f) >= 5: sub = f
    bins = np.arange(97.0, 103.2, 0.2)
    sub['bin'] = pd.cut(sub['사정율'], bins=bins, labels=[f'{b:.2f}~{b+0.2:.2f}%' for b in bins[:-1]], right=False)
    vc = sub['bin'].value_counts()
    cands = [(round(float(sub[sub['bin']==b]['사정율'].median()), 4), f'최다밀집({b})') for b in vc[vc>0].head(3).index] + [(round(float(sub.head(10)['사정율'].median()), 4), '최근10건 추세'), (round(float(sub['사정율'].mean()), 4), '전체 평균')]
    out, used = [], set()
    for r, m in cands:
        if r not in used: used.add(r); out.append((r, m))
        if len(out) >= 5: break
    return out

def el(n, t='', a=''):
    lt, gt = chr(60), chr(62)
    return f"{lt}{n}{' '+a if a else ''}{gt}{t}{lt}/{n}{gt}"

def load_json(p, d):
    if os.path.exists(p):
        try:
            with open(p, 'r', encoding='utf-8') as f: return json.load(f)
        except Exception: pass
    return d

def main():
    if not KEY: raise RuntimeError('G2B_SERVICE_KEY missing')
    df_n, df_o_new = fetch_notices(), fetch_openings()
    old_o = load_json('openings_history.json', [])
    df_o = pd.concat([df_o_new, pd.DataFrame(old_o)], ignore_index=True) if (not df_o_new.empty or old_o) else pd.DataFrame()
    if not df_o.empty:
        other_c = ('춘천','원주','강릉','동해','태백','속초','삼척','홍천','횡성','평창','정선','철원','화천','양구','인제','고성','양양')
        df_o = df_o[df_o.apply(lambda r: ('소방' not in str(r['공고명'])) and ('산업안전' not in str(r['공고명'])) and any(k in str(r['공고명']) for k in KW_MAP.get(str(r['구분']), KEYWORDS)) and (not any(oc in str(r['수요기관'])+str(r['공고명']) for oc in other_c) or '영월' in str(r['수요기관'])+str(r['공고명'])), axis=1)]
    if not df_o.empty:
        df_o = df_o.drop_duplicates(subset=['개찰일시','공고명']).sort_values('개찰일시', ascending=False).head(150).reset_index(drop=True)
        df_o.to_json('openings_history.json', orient='records', force_ascii=False, indent=2)
    t_all, t_r2, t_r3 = get_top5(df_o), get_top5(df_o, 2), get_top5(df_o, 3)
    crows = []
    for _, r in df_n.iterrows():
        rec = t_r3 if r['범위'] == 3 else t_r2
        bv, av, lv, d1 = float(r['기초금액'] or 0), float(r['A값'] or 0), float(r['하한율'] or 88.0), is_d1(r['마감일시'])
        item = {'구분': r['구분'], '공고번호': r['공고번호'], '공고명': ('[내일마감·최종가] ' + r['공고명']) if d1 else r['공고명'], '수요기관': r['수요기관'], '지역': r['지역'], '마감일시': r['마감일시'], '기초금액': bv, '하한율': lv, 'URL': r['URL'], 'D1': d1, '상세내용': r.get('상세내용', '')}
        for i, (rv, _) in enumerate(rec, 1):
            rb = ((bv * rv / 100.0 - av) * lv / 100.0) + av
            item[f'{i}순위사정율'], item[f'{i}순위투찰가'] = rv, int(np.ceil(rb)) if (bv > 0 and pd.notna(rb)) else 0
        crows.append(item)
    df_c = pd.DataFrame(crows)
    hist = load_json('bid_history.json', {})
    for it in crows:
        bno = str(it['공고번호'])
        if it['기초금액'] > 0 and (it.get('D1') or bno not in hist):
                         hist[bno] = {'공고명': it['공고명'].replace('[내일마감·최종가] ', ''), '기초금액': it['기초금액'], '하한율': it['하한율'], '추천': {f'{i}순위': [it[f'{i}순위사정율'], it[f'{i}순위투찰가']] for i in range(1, 6) if f'{i}순위사정율' in it}}
    with open('bid_history.json', 'w', encoding='utf-8') as f: json.dump(hist, f, ensure_ascii=False, indent=2)
    hit_cnt = 0
    if not df_o.empty:
        other_c = ('춘천','원주','강릉','동해','태백','속초','삼척','홍천','횡성','평창','정선','철원','화천','양구','인제','고성','양양')
        df_o = df_o[df_o.apply(lambda r: ('소방' not in str(r['공고명'])) and ('산업안전' not in str(r['공고명'])) and any(k in str(r['공고명']) for k in KW_MAP.get(str(r['구분']), KEYWORDS)) and (not any(oc in str(r['수요기관'])+str(r['공고명']) for oc in other_c) or '영월' in str(r['수요기관'])+str(r['공고명'])), axis=1)]
    if not df_o.empty:
        badges, rtxts = [], []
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
                        bd, bt_s = df_v, f"기준 {rk}순위 ({rv}%)"
                        bl = f"★ {rk}순위 사정율 적중!" if df_v <= 0.05 else (f"◎ {rk}순위 사정율 근접" if df_v <= 0.15 else '-')
            if bl.startswith('★'): hit_cnt += 1
            badges.append(bl); rtxts.append(bt_s)
        df_o['추천내역'], df_o['적중결과'] = rtxts, badges
    with pd.ExcelWriter('latest_bid_report.xlsx', engine='openpyxl') as w:
        (df_c.drop(columns=['URL','D1','상세내용'], errors='ignore') if not df_c.empty else pd.DataFrame([{'안내':'신규 공고 없음'}])).to_excel(w, sheet_name='오늘의_입찰공고', index=False)
        pd.DataFrame([{'순위':f'{i}순위','사정율(%)':r,'근거':m} for i,(r,m) in enumerate(t_all,1)]).to_excel(w, sheet_name='추천사정율5선', index=False)
        if not df_o.empty:
                other_c = ('춘천','원주','강릉','동해','태백','속초','삼척','홍천','횡성','평창','정선','철원','화천','양구','인제','고성','양양')
                df_o = df_o[df_o.apply(lambda r: ('소방' not in str(r['공고명'])) and ('산업안전' not in str(r['공고명'])) and any(k in str(r['공고명']) for k in KW_MAP.get(str(r['구분']), KEYWORDS)) and (not any(oc in str(r['수요기관'])+str(r['공고명']) for oc in other_c) or '영월' in str(r['수요기관'])+str(r['공고명'])), axis=1)]
    if not df_o.empty: df_o.to_excel(w, sheet_name='강원_개찰가이력', index=False)
    trs = ''.join([el('tr', ''.join([el('td',r['구분']),el('td',r['공고번호']),el('td',el('a',r['공고명'],f"href='#' onclick=\"openD2B('{r['공고번호']}');return false;\"") if r['구분']=='국방' else el('a',r['공고명'],f"href='{r['URL']}' target='_blank' rel='noreferrer noopener'"),"style='text-align:left'"),el('td',r['수요기관']),el('td',r['지역']),el('td',r['마감일시'],"style='color:#dc2626;font-weight:bold'"),el('td',f"{int(r['기초금액']):,}원" if r['기초금액']>0 else '미공개'),el('td',f"{int(r['1순위투찰가']):,}원 ({r['1순위사정율']}%)" if r['1순위투찰가']>0 else '-',"style='background:#eff6ff;font-weight:bold;color:#1d4ed8'")]), "style='background:#fffbeb'" if '영월' in str(r['수요기관'])+str(r['지역'])+str(r['공고명']) else '') for _, r in df_c.iterrows()]) or el('tr', el('td','조건 일치 신규 공고가 없습니다.',"colspan='9' style='padding:24px'"))
    otrs = ''.join([el('tr', ''.join([el('td',r['개찰일시']),el('td',r['구분']),el('td',r['공고명'],"style='text-align:left'"),el('td',r['수요기관']),el('td',f"{int(r['기초금액']):,}원"),el('td',f"{int(r['개찰예정가격']):,}원"),el('td',f"{r['사정율']:.4f}%","style='font-weight:bold'"),el('td',r.get('추천내역','-'),"style='color:#1d4ed8;font-weight:bold'"),el('td',r.get('적중결과','-'),"style='font-weight:bold;color:#b45309'")]), "style='background:#fef9c3'" if str(r.get('적중결과','')).startswith('★') else ("style='background:#e0f2fe'" if str(r.get('적중결과','')).startswith('◎') else '')) for _, r in df_o.head(25).iterrows()]) or el('tr', el('td','개찰 데이터 없음',"colspan='9' style='padding:20px'"))
    top1_r = t_all[0][0] if t_all else 100.22
    avg_s, med_s = (f"{df_o['사정율'].mean():.4f}%" if not df_o.empty else '-'), (f"{df_o['사정율'].median():.4f}%" if not df_o.empty else '-')
    lt, gt = chr(60), chr(62)
    css = "body{font-family:'Malgun Gothic',sans-serif;background:#f1f5f9;margin:0;padding:16px;color:#1e293b}.wrap{max-width:1360px;margin:auto}.top{background:#1e3a8a;color:#fff;padding:20px;border-radius:12px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px}.btn{background:#10b981;color:#fff;padding:8px 14px;border-radius:8px;text-decoration:none;font-weight:bold;font-size:13px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:16px 0}.card{background:#fff;padding:16px;border-radius:10px;border-left:4px solid #2563eb}.box{background:#fff;padding:18px;border-radius:10px;margin-bottom:18px;overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px;text-align:center}th,td{padding:9px;border-bottom:1px solid #e2e8f0}th{background:#f8fafc}"
    head = el('head', el('meta','',"charset='UTF-8'")+el('meta','',"name='viewport' content='width=device-width,initial-scale=1'")+el('title','강원도 입찰 모닝 브리핑')+el('style',css))
    top_b = el('div', el('div', el('h2','강원도 입찰 모닝 브리핑 홈페이지',"style='margin:0 0 6px'")+el('div',f"지역: 강원특별자치도(영월 우선) & 국방 | 갱신: {NOW.strftime('%Y-%m-%d %H:%M (KST)')}","style='font-size:13px;color:#cbd5e1'"))+el('a','엑셀 다운로드',"class='btn' href='./latest_bid_report.xlsx' download"), "class='top'")
    cards = el('div', el('div','마감 전 신규 공고'+el('h3',f'{len(df_c)}건'),"class='card'")+el('div','1순위 추천 사정율'+el('h3',f'{top1_r:.4f}%'),"class='card' style='border-left-color:#059669'")+el('div','강원 개찰 평균 / 중앙'+el('h3',f'{avg_s} / {med_s}'),"class='card' style='border-left-color:#d97706'")+el('div','개찰 표본 / 추천 적중'+el('h3',f'{len(df_o)}건 / {hit_cnt}건 적중'),"class='card' style='border-left-color:#7c3aed'"), "class='cards'")
    box1 = el('div', el('h3','오늘의 입찰공고 및 추천 투찰금액 (영월군 우선 · 마감임박순)',"style='margin-top:0'")+el('table', el('thead',el('tr',''.join([el('th',h) for h in ('구분','공고번호','입찰공고명','수요기관','참가지역','마감일시','기초금액','1순위 추천투찰가')])))+el('tbody',trs)), "class='box'")
    box2 = el('div', el('h3','최근 강원도 개찰예정가격(개찰가) 이력 및 추천 적중 현황 (최신 25건)',"style='margin-top:0'")+el('table', el('thead',el('tr',''.join([el('th',h) for h in ('개찰일시','구분','입찰공고명','수요기관','기초금액','개찰예정가격','사정율','추천 투찰가(사정율)','추천 적중여부')])))+el('tbody',otrs)), "class='box'")
    d2b_dict = {str(r['공고번호']): {'title':str(r['공고명']),'inst':str(r['수요기관']),'clse':str(r['마감일시']),'amt':f"{int(r['기초금액']):,}원" if r['기초금액']>0 else '미공개','det':str(r.get('상세내용',''))} for _, r in df_c.iterrows() if r['구분']=='국방'}
    modal = f"{lt}div id='d2bModal' style='display:none;position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.6);z-index:9999;justify-content:center;align-items:center'{gt}{lt}div style='background:#fff;width:92%;max-width:760px;max-height:85vh;border-radius:12px;padding:22px;overflow-y:auto'{gt}{lt}div style='display:flex;justify-content:space-between;align-items:center;border-bottom:2px solid #1e3a8a;padding-bottom:10px;margin-bottom:14px'{gt}{lt}h3 id='mTitle' style='margin:0;color:#1e3a8a'{gt}{lt}/h3{gt}{lt}button onclick=\"document.getElementById('d2bModal').style.display='none'\" style='background:#ef4444;color:#fff;border:none;border-radius:6px;padding:6px 12px;cursor:pointer;font-weight:bold'{gt}닫기 ✕{lt}/button{gt}{lt}/div{gt}{lt}div id='mMeta' style='background:#f8fafc;padding:12px;border-radius:8px;margin-bottom:12px;font-size:13px'{gt}{lt}/div{gt}{lt}div style='margin-bottom:14px'{gt}{lt}a id='mLink' href='{D2B_HOME}' target='_blank' rel='noreferrer noopener' style='display:inline-block;background:#1d4ed8;color:#fff;padding:10px 16px;border-radius:8px;text-decoration:none;font-weight:bold;font-size:13px'{gt}국방전자조달(D2B) 이동 (공고번호 자동복사) ↗{lt}/a{gt}{lt}/div{gt}{lt}pre id='mBody' style='background:#f1f5f9;padding:12px;border-radius:8px;font-size:12px;white-space:pre-wrap;word-break:break-all;max-height:360px;overflow-y:auto'{gt}{lt}/pre{gt}{lt}/div{gt}{lt}/div{gt}"
    js = f"{lt}script{gt}const D2B_DATA={json.dumps(d2b_dict,ensure_ascii=False)};function openD2B(b){{const d=D2B_DATA[b];if(!d)return;document.getElementById('mTitle').innerText='['+b+'] '+d.title;document.getElementById('mMeta').innerHTML='발주기관: '+d.inst+' | 기초금액: '+d.amt+' | 마감일시: '+d.clse;document.getElementById('mLink').onclick=function(){{navigator.clipboard.writeText(b);alert('공고번호 ['+b+'] 복사 완료! 국방전자조달 검색창에 Ctrl+V 하세요.');}};document.getElementById('mBody').innerText=d.det||'상세 내용은 국방전자조달 이동 버튼을 눌러 확인하세요.';document.getElementById('d2bModal').style.display='flex';}}{lt}/script{gt}"
    html = f"{lt}!DOCTYPE html{gt}" + el('html', head + el('body', el('div', top_b + cards + box1 + box2, "class='wrap'") + modal + js), "lang='ko'")
    with open('index.html', 'w', encoding='utf-8') as f: f.write(html)
    print('SUCCESS', flush=True)

main()

