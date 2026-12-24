import json
import xml.etree.ElementTree as ET
import os, re, time, requests, numpy as np, pandas as pd
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

KEY = unquote(os.environ.get('G2B_SERVICE_KEY', '')).strip()
KEYWORDS = ('전기공사', '전기설비', '수변전', '전기안전관리', '전기안전', '안전관리대행', '안전대행', '전기점검', '전기설비점검', '자가용전기', '전기수용설비', '전기안전진단', '기계설비', '기계공사', '설비공사', '냉난방', '공조', '위생설비', '보일러')
NOW = datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)
SES = requests.Session()
URL_B = 'https://apis.data.go.kr/1230000/ad/BidPublicInfoService02'
URL_S = 'https://apis.data.go.kr/1230000/as/ScsbidInfoService'

def get_ranges(days):
    res, cur = [], NOW - timedelta(days=days)
    while cur < NOW:
        nxt = min(cur + timedelta(days=6), NOW)
        res.append((cur.strftime('%Y%m%d0000'), nxt.strftime('%Y%m%d2359')))
        cur = nxt + timedelta(minutes=1)
    return res

def call_api(url, params, max_pages=3):
    out, op = [], url.split('/')[-1]
    for p in range(1, max_pages + 1):
        q = {'serviceKey': KEY, 'pageNo': p, 'numOfRows': 500, 'type': 'json', **params}
        try:
            r = SES.get(url, params=q, timeout=10)
            if r.status_code != 200:
                print('HTTP:', op, r.status_code, flush=True); break
            d = r.json()
            resp = d.get('response') or d.get('응답') or {}
            hdr = resp.get('header') or resp.get('헤더') or {}
            if str(hdr.get('resultCode', '')) not in ('', '00'):
                break
            body = resp.get('body') or {}
            items = body.get('items') or body.get('항목') or []
            if isinstance(items, dict): items = items.get('item') or items.get('항목') or []
            if isinstance(items, dict): items = [items]
            if not items: break
            out.extend(items)
            if len(out) >= int(body.get('totalCount', len(items))): break
            time.sleep(0.1)
        except Exception:
            break
    return out

def is_gw(txt):
    if any(bad in txt for bad in ('제주', '경남', '경상남도', '경기도', '서울특별시', '인천광역시', '충청', '전라', '경북', '경상북도')):
        return False
    gw_cities = ('강원','춘천','원주','강릉','동해','태백','속초','삼척','홍천','횡성','영월','평창','정선','철원','화천','양구','인제','고성','양양')
    mil_keys = ('육군','공군','해군','국방','국군','국방시설본부','재정관리단','사단','군단','여단','연대','대대','시설단','사령부','군지사','전비','함대')
    if any(c in txt for c in gw_cities):
        return True
    if any(m in txt for m in mil_keys) or re.search(r'제\d+부대', txt):
        return True
    return False
def is_open(dt_str):
    c = re.sub(r'[^0-9]', '', str(dt_str or ''))
    try:
        if len(c) >= 12: return datetime.strptime(c[:12], '%Y%m%d%H%M') > NOW
        if len(c) >= 8: return datetime.strptime(c[:8], '%Y%m%d').replace(hour=23, minute=59) > NOW
    except Exception: pass
    return True

def fetch_notices():
    rgn_map = {}
    for s, e in get_ranges(14):
        for r in call_api(f'{URL_B}/getBidPblancListInfoPrtcptPsblRgn02', {'inqryDiv':'1','inqryBgnDt':s,'inqryEndDt':e}, 3):
            bno = str(r.get('bidNtceNo') or r.get('입찰 번호') or '')
            rnm = str(r.get('prtcptPsblRgnNm') or r.get('IncntvRgnNm') or '')
            if bno and rnm: rgn_map.setdefault(bno, set()).add(rnm)
    ops = (('공사','getBidPblancListInfoCnstwk02','getBidPblancListInfoCnstwkBsisAmount02'),('용역','getBidPblancListInfoServc02','getBidPblancListInfoServcBsisAmount02'),('물품','getBidPblancListInfoThng02','getBidPblancListInfoThngBsisAmount02'))
    raw, seen = [], set()
    for bt, lop, bop in ops:
        for s, e in get_ranges(14):
            for it in call_api(f'{URL_B}/{lop}', {'inqryDiv':'1','inqryBgnDt':s,'inqryEndDt':e}, 3):
                bno, title = str(it.get('bidNtceNo','')), str(it.get('bidNtceNm',''))
                inst = str(it.get('dminsttNm') or it.get('ntceInsttNm') or '')
                if not bno or bno in seen or not any(k in title for k in KEYWORDS) or not is_open(it.get('bidClseDt')): continue
                raw_r = [x.strip() for x in (sorted(rgn_map.get(bno, set())) or [str(it.get('cnstrtsiteRgnNm',''))]) if x.strip()]
                is_safety = any(sk in title for sk in ('전기안전', '안전관리', '안전대행', '전기점검', '안전진단'))
                if raw_r and not is_safety:
                    ok_r = [x for x in raw_r if ('영월' in x) or ('제한없음' in x) or ('전국' in x) or (x.strip() in ('강원특별자치도', '강원도', '강원'))]
                    if not ok_r:
                        continue
                simp_r = sorted(set(re.sub(r'^강원특별자치도\s*|^강원도\s*', '강원 ', x.split()[0] + ' ' + x.split()[1] if len(x.split()) >= 2 else x).strip() for x in raw_r))
                r_str = ', '.join(simp_r[:4]) + (f' 외 {len(simp_r)-4}곳' if len(simp_r) > 4 else '')
                if not is_gw(f'{inst} {r_str} {title}'): continue
                seen.add(bno); raw.append((bt, bop, it, r_str or '공고문참조'))
    rows = []
    for bt, bop, it, r_str in raw[:25]:
        bno = str(it.get('bidNtceNo',''))
        bi = next(iter(call_api(f'{URL_B}/{bop}', {'inqryDiv':'2','bidNtceNo':bno}, 1)), {})
        b_raw = pd.to_numeric(bi.get('bssamt') or it.get('bssamt'), errors='coerce'); p_raw = pd.to_numeric(it.get('presmptPrce'), errors='coerce'); amt = b_raw if (pd.notna(b_raw) and b_raw > 0) else (round(float(p_raw) * 1.1) if (pd.notna(p_raw) and p_raw > 0) else 0.0)
        lrate = pd.to_numeric(it.get('sucsfbidLwltRate'), errors='coerce')
        if pd.isna(lrate) or lrate <= 0:
            m = re.search(r'(\d{2}(?:\.\d+)?)', str(it.get('sucsfbidMthdNm','')))
            lrate = float(m.group(1)) if m else 88.0
        aval = 0.0
        for k in ('sftyMngcst','sftyChckMngcst','rtrfundNon','mrfnHealthInsrprm','npnInsrprm','odsnLngtrmrcprInsrprm'):
            v = pd.to_numeric(bi.get(k), errors='coerce')
            if pd.notna(v) and v > 0: aval += float(v)
        inst = str(it.get('dminsttNm') or it.get('ntceInsttNm') or '')
        rng = 3 if any(k in inst for k in ('시','군','구','도','교육청')) else 2
        rows.append({'구분':bt,'공고번호':bno,'공고명':str(it.get('bidNtceNm','')),'수요기관':inst,'지역':r_str,'범위':rng,'기초금액':float(amt) if pd.notna(amt) else 0.0,'하한율':float(lrate),'A값':aval,'마감일시':str(it.get('bidClseDt','')),'URL':str(it.get('bidNtceDtlUrl') or 'https://g2b.go.kr')})
    d2b_base = 'https://' + 'apis.data.go.kr/1690000/BidPblancInfoService'
    d2b_ops = (
        ('getFcltyCmpetBidPblancList', 'getFcltyCmpetBidPblancDetail'),
        ('getFcltyOthbcVltrnNtatPlanList', 'getFcltyOthbcVltrnNtatPlanDetail'),
        ('getDmstcCmpetBidPblancList', 'getDmstcCmpetBidPblancDetail'),
        ('getDmstcOthbcVltrnNtatPlanList', 'getDmstcOthbcVltrnNtatPlanDetail')
    )
    d2b_main = 'https://www.d2b.go.kr'
    d2b_cnt = 0
    for op, det_op in d2b_ops:
        try:
            q1 = {'serviceKey': KEY, 'pageNo': 1, 'numOfRows': 100}
            r1 = SES.get(f'{d2b_base}/{op}', params=q1, timeout=15)
            if r1.status_code != 200: continue
            root = ET.fromstring(r1.text)
            tot = int(root.findtext('.//totalCount') or 0)
            last_p = max(1, (tot + 99) // 100)
            for pg in sorted(set([1, max(1, last_p - 1), last_p])):
                rt = root if pg == 1 else ET.fromstring(SES.get(f'{d2b_base}/{op}', params={**q1, 'pageNo': pg}, timeout=15).text)
                for item in rt.iter('item'):
                    d = {child.tag: (child.text or '').strip() for child in item}
                    bno = d.get('cntrwkNo') or d.get('dcsNo') or d.get('pblancNo') or d.get('bidPblancNo') or ''
                    title = d.get('cntrwkNm') or d.get('bidNm') or d.get('pblancNm') or d.get('bidPblancNm') or ''
                    inst = d.get('cntrctInsttNm') or d.get('jrsdInsttNm') or d.get('ordInsttNm') or d.get('rqstInsttNm') or d.get('orinstNm') or d.get('dminsttNm') or d.get('dmndInsttNm') or next((v for k, v in d.items() if ('InsttNm' in k or 'insttNm' in k or 'Orinst' in k or 'DeptNm' in k) and v and '방위사업청' not in v), '') or '국방부(부대참조)'
                    raw_c = next((v for k, v in d.items() if ('ClosDt' in k or 'closDt' in k or 'ClosDe' in k) and v), '')
                    c_num = re.sub(r'[^0-9]', '', raw_c)
                    clse = f'{c_num[:4]}-{c_num[4:6]}-{c_num[6:8]} {c_num[8:10]}:{c_num[10:12]}' if len(c_num) >= 12 else (f'{c_num[:4]}-{c_num[4:6]}-{c_num[6:8]}' if len(c_num) >= 8 else (raw_c or '공고문참조'))
                    if not bno or bno in seen or not any(k in title for k in KEYWORDS) or not is_open(clse): continue
                    det_full = ''
                    det_txt = f"{inst} {title} {d.get('cnstrtsiteRgnNm','')} {d.get('areaNm','')}"
                    try:
                        dq = {'serviceKey': KEY, 'cntrwkNo': bno, 'dcsNo': bno, 'pblancNo': bno, 'bidPblancNo': bno, 'ntatPlanNo': bno}
                        dr = SES.get(f'{d2b_base}/{det_op}', params=dq, timeout=8)
                        if dr.status_code == 200:
                            droot = ET.fromstring(dr.text)
                            det_pairs = []
                            for c in droot.iter():
                                txt = (c.text or '').strip()
                                if txt and c.tag not in ('resultCode', 'resultMsg', 'numOfRows', 'pageNo', 'totalCount'):
                                    det_pairs.append(f'{c.tag}: {txt}')
                            det_full = '\n'.join(dict.fromkeys(det_pairs))
                            det_txt += ' ' + ' '.join((c.text or '').strip() for c in droot.iter() if c.text)
                            if inst in ('방위사업청(국방)', '국방부(부대참조)', '방위사업청'):
                                d_inst = next(((c.text or '').strip() for c in droot.iter() if ('InsttNm' in c.tag or 'insttNm' in c.tag or 'Orinst' in c.tag or 'DeptNm' in c.tag) and (c.text or '').strip() and '방위사업청' not in (c.text or '')), '')
                                if d_inst: inst = d_inst
                            if clse == '공고문참조':
                                dc = next(((c.text or '').strip() for c in droot.iter() if ('ClosDt' in c.tag or 'closDt' in c.tag or 'ClosDe' in c.tag) and (c.text or '').strip()), '')
                                d_num = re.sub(r'[^0-9]', '', dc)
                                if len(d_num) >= 12: clse = f'{d_num[:4]}-{d_num[4:6]}-{d_num[6:8]} {d_num[8:10]}:{d_num[10:12]}'
                                elif len(d_num) >= 8: clse = f'{d_num[:4]}-{d_num[4:6]}-{d_num[6:8]}'
                    except Exception:
                        pass
                    if any(bad in det_txt for bad in ('제주', '경남', '경상남도', '경기도', '서울특별시', '인천광역시', '충청', '충남', '충북', '전라', '전남', '전북', '경북', '경상북도', '부산광역시', '대구광역시', '광주광역시', '대전광역시', '울산광역시', '세종특별자치시')):
                        continue
                    gw_check = ('강원','춘천','원주','강릉','동해','태백','속초','삼척','홍천','횡성','영월','평창','정선','철원','화천','양구','인제','고성','양양','1군지사','36사단','11사단','12사단','21사단','15사단','27사단','7사단','2사단','3사단','2군단','3군단','8군단','18전비','8전비','1함대'); rgn_label = '강원' if any(g in det_txt for g in gw_check) else '전국'
                    seen.add(bno)
                    b_r = pd.to_numeric(d.get('baseAmnt') or d.get('bsicExpt') or d.get('budgetAmount'), errors='coerce')
                    amt = round(float(b_r)) if (pd.notna(b_r) and b_r > 0) else 0.0
                    rows.append({'구분':'국방','공고번호':bno,'공고명':title,'수요기관':inst,'지역':rgn_label,'범위':2,'기초금액':float(amt),'하한율':87.745,'A값':0.0,'마감일시':clse,'URL':'https://www.d2b.go.kr'})
                    d2b_cnt += 1
        except Exception as ex:
            print('D2B ERR:', op, type(ex).__name__, flush=True)
    print('D2B matched:', d2b_cnt, flush=True)
    df = pd.DataFrame(rows)
    print('Notices:', len(df), flush=True)
    return df.assign(yw=df.apply(lambda x: 0 if '영월' in str(x['수요기관'])+str(x['지역'])+str(x['공고명']) else 1, axis=1)).sort_values(['yw','마감일시']).drop(columns=['yw']).reset_index(drop=True) if not df.empty else df
def fetch_openings():
    b_map = {}
    for s, e in get_ranges(60):
        for lop in ('getBidPblancListInfoCnstwk02', 'getBidPblancListInfoServc02'):
            for it in call_api(f'{URL_B}/{lop}', {'inqryDiv':'1','inqryBgnDt':s,'inqryEndDt':e}, 3):
                bno = str(it.get('bidNtceNo',''))
                b_r = pd.to_numeric(it.get('bssamt'), errors='coerce'); p_r = pd.to_numeric(it.get('presmptPrce'), errors='coerce'); amt = b_r if (pd.notna(b_r) and b_r > 0) else (round(float(p_r) * 1.1) if (pd.notna(p_r) and p_r > 0) else 0.0)
                if bno and pd.notna(amt) and amt > 0: b_map[bno] = float(amt)
    ops = (('공사','getScsbidListSttusCnstwk','getBidPblancListInfoCnstwkBsisAmount02'),('용역','getScsbidListSttusServc','getBidPblancListInfoServcBsisAmount02'))
    cands, seen = [], set()
    for s, e in get_ranges(60):
        for bt, lop, bop in ops:
            for it in call_api(f'{URL_S}/{lop}', {'inqryDiv':'1','inqryBgnDt':s,'inqryEndDt':e}, 3):
                bno = str(it.get('bidNtceNo',''))
                title = str(it.get('bidNtceNm',''))
                inst = str(it.get('dminsttNm') or it.get('ntceInsttNm') or '')
                if not bno or bno in seen or not any(k in title for k in KEYWORDS) or not is_gw(f'{inst} {title}'): continue
                seen.add(bno); cands.append((bt, bop, it))
    cands.sort(key=lambda x: str(x[2].get('rlOpengDt') or x[2].get('opengDt') or ''), reverse=True)
    rows = []
    for bt, bop, it in cands[:40]:
        bno = str(it.get('bidNtceNo',''))
        p_prc = pd.to_numeric(it.get('plnprc'), errors='coerce')
        if pd.isna(p_prc) or p_prc <= 0:
            s_amt = pd.to_numeric(it.get('sucsfbidAmt'), errors='coerce')
            s_rt = pd.to_numeric(it.get('sucsfbidRate'), errors='coerce')
            if pd.notna(s_amt) and pd.notna(s_rt) and s_rt > 0:
                p_prc = s_amt / (s_rt / 100.0)
        b_amt = b_map.get(bno, 0.0)
        if b_amt <= 0:
            bi = next(iter(call_api(f'{URL_B}/{bop}', {'inqryDiv':'2','bidNtceNo':bno}, 1)), {})
            v = pd.to_numeric(bi.get('bssamt'), errors='coerce')
            if pd.notna(v) and v > 0: b_amt = float(v)
        if b_amt > 0 and pd.notna(p_prc) and p_prc > 0:
            rate = round((float(p_prc) / b_amt) * 100, 4)
            if 97.0 <= rate <= 103.0:
                rows.append({
                    '개찰일시': str(it.get('rlOpengDt') or it.get('opengDt') or ''),
                    '구분': bt,
                    '공고명': str(it.get('bidNtceNm','')),
                    '수요기관': str(it.get('dminsttNm') or it.get('ntceInsttNm') or ''),
                    '기초금액': b_amt,
                    '개찰예정가격': float(p_prc),
                    '사정율': rate
                })
    print('Openings:', len(rows), flush=True)
    return pd.DataFrame(rows)
def get_top5(df, rng=None):
    if df.empty: return [(100.22,'표준 중심'),(100.12,'약강세'),(100.32,'상단 공략'),(99.88,'하단 방어'),(100.05,'평균 지지')]
    sub = df.copy()
    if rng is not None:
        f = sub[(sub['사정율'] >= 100.0 - rng) & (sub['사정율'] <= 100.0 + rng)]
        if len(f) >= 5: sub = f
    bins = np.arange(97.0, 103.2, 0.2)
    labels = [f'{b:.2f}~{b+0.2:.2f}%' for b in bins[:-1]]
    sub['bin'] = pd.cut(sub['사정율'], bins=bins, labels=labels, right=False)
    vc = sub['bin'].value_counts()
    cands = [(round(float(sub[sub['bin']==b]['사정율'].median()), 4), f'최다밀집({b})') for b in vc[vc>0].head(3).index]
    cands += [(round(float(sub.head(10)['사정율'].median()), 4), '최근10건 추세'), (round(float(sub['사정율'].mean()), 4), '전체 평균')]
    out, used = [], set()
    for r, m in cands:
        if r not in used: used.add(r); out.append((r, m))
        if len(out) >= 5: break
    return out

def el(name, text='', attr=''):
    lt, gt = chr(60), chr(62)
    return f"{lt}{name}{' '+attr if attr else ''}{gt}{text}{lt}/{name}{gt}"

def load_hist():
    if os.path.exists('bid_history.json'):
        try:
            with open('bid_history.json', 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def load_open_hist():
    if os.path.exists('openings_history.json'):
        try:
            with open('openings_history.json', 'r', encoding='utf-8') as f:
                return pd.DataFrame(json.load(f))
        except Exception:
            pass
    return pd.DataFrame()

def save_open_hist(df):
    if not df.empty:
        df.to_json('openings_history.json', orient='records', force_ascii=False, indent=2)

def is_d_minus_1(dt_str):
    c = re.sub(r'[^0-9]', '', str(dt_str or ''))
    try:
        if len(c) >= 8:
            d_close = datetime.strptime(c[:8], '%Y%m%d').date()
            return (d_close - NOW.date()).days == 1
    except Exception:
        pass
    return False

def save_hist(h):
    with open('bid_history.json', 'w', encoding='utf-8') as f:
        json.dump(h, f, ensure_ascii=False, indent=2)

def main():
    if not KEY: raise RuntimeError('G2B_SERVICE_KEY missing')
    df_n, df_o_new = fetch_notices(), fetch_openings()
    df_o_old = load_open_hist()
    df_o = pd.concat([df_o_new, df_o_old], ignore_index=True) if (not df_o_new.empty or not df_o_old.empty) else pd.DataFrame()
    if not df_o.empty:
        df_o = df_o.drop_duplicates(subset=['개찰일시', '공고명']).sort_values('개찰일시', ascending=False).head(150).reset_index(drop=True)
        save_open_hist(df_o)
    t_all, t_r2, t_r3 = get_top5(df_o), get_top5(df_o, 2), get_top5(df_o, 3)
    crows = []
    for _, r in df_n.iterrows():
        rec = t_r3 if r['범위'] == 3 else t_r2
        b_val = float(r['기초금액']) if pd.notna(r['기초금액']) else 0.0
        a_val = float(r['A값']) if pd.notna(r['A값']) else 0.0
        l_val = float(r['하한율']) if pd.notna(r['하한율']) else 88.0
        d1_flag = is_d_minus_1(r['마감일시']); disp_title = ('[내일마감·최종가] ' + r['공고명']) if d1_flag else r['공고명']; item = {'구분':r['구분'],'공고번호':r['공고번호'],'공고명':disp_title,'수요기관':r['수요기관'],'지역':r['지역'],'마감일시':r['마감일시'],'기초금액':b_val,'하한율':l_val,'URL':r['URL'],'D1':d1_flag,'상세내용':r.get('상세내용','')}
        for i, (rv, _) in enumerate(rec, 1):
            raw_bid = ((b_val * rv / 100.0 - a_val) * l_val / 100.0) + a_val
            bid = int(np.ceil(raw_bid)) if (b_val > 0 and pd.notna(raw_bid)) else 0
            item[f'{i}순위사정율'] = rv
            item[f'{i}순위투찰가'] = bid
        crows.append(item)
    df_c = pd.DataFrame(crows)
    hist = load_hist()
    for item in crows:
        bno = str(item['공고번호'])
        if item['기초금액'] > 0 and (item.get('D1') or bno not in hist):
            hist[bno] = {
                '공고명': item['공고명'],
                '기초금액': item['기초금액'],
                '하한율': item['하한율'],
                '추천': {f'{i}순위': [item[f'{i}순위사정율'], item[f'{i}순위투찰가']] for i in range(1, 6)}
            }
    save_hist(hist)
    hit_cnt = 0
    if not df_o.empty:
        badges, rec_txts = [], []
        for _, r in df_o.iterrows():
            title_o = str(r['공고명'])
            rate_o = float(r['사정율'])
            matched_h = next((v for k, v in hist.items() if v.get('공고명') == title_o), None)
            best_lbl, best_diff, best_txt = '-', 999.0, '-'
            if matched_h and '추천' in matched_h:
                for rk, (rv, bp) in matched_h['추천'].items():
                    diff = abs(rate_o - float(rv))
                    if diff < best_diff:
                        best_diff = diff
                        best_txt = f"{rk} {int(bp):,}원 ({rv}%)"
                        if diff <= 0.05:
                            best_lbl = f"★ {rk} 적중! (오차 {diff:.4f}%p)"
                        elif diff <= 0.15:
                            best_lbl = f"◎ {rk} 근접 (오차 {diff:.4f}%p)"
                        else:
                            best_lbl = f"차이 {diff:.4f}%p"
            else:
                for rk, (rv, _) in enumerate(t_all, 1):
                    diff = abs(rate_o - float(rv))
                    if diff < best_diff:
                        best_diff = diff
                        best_txt = f"기준 {rk}순위 ({rv}%)"
                        if diff <= 0.05:
                            best_lbl = f"★ {rk}순위 사정율 적중!"
                        elif diff <= 0.15:
                            best_lbl = f"◎ {rk}순위 사정율 근접"
            if best_lbl.startswith('★'):
                hit_cnt += 1
            badges.append(best_lbl)
            rec_txts.append(best_txt)
        df_o['추천내역'] = rec_txts
        df_o['적중결과'] = badges
    with pd.ExcelWriter('latest_bid_report.xlsx', engine='openpyxl') as w:
        (df_c.drop(columns=['URL'], errors='ignore') if not df_c.empty else pd.DataFrame([{'안내':'마감 전 신규 공고 없음'}])).to_excel(w, sheet_name='오늘의_입찰공고', index=False)
        pd.DataFrame([{'순위':f'{i}순위','사정율(%)':r,'근거':m} for i,(r,m) in enumerate(t_all,1)]).to_excel(w, sheet_name='추천사정율5선', index=False)
        if not df_o.empty: df_o.to_excel(w, sheet_name='강원_개찰가이력', index=False)
    trs = ''.join([el('tr', ''.join([el('td',r['구분']),el('td',r['공고번호']),el('td',el('a',r['공고명'],f"href='{r['URL']}' target='_blank' rel='noreferrer noopener' onclick=\"navigator.clipboard.writeText('{r['공고번호']}');\""),"style='text-align:left'"),el('td',r['수요기관']),el('td',r['지역']),el('td',r['마감일시'],"style='color:#dc2626;font-weight:bold'"),el('td',f"{int(r['기초금액']):,}원" if r['기초금액']>0 else '미공개'),el('td',f"{int(r['1순위투찰가']):,}원 ({r['1순위사정율']}%)" if r['1순위투찰가']>0 else '-',"style='background:#eff6ff;font-weight:bold;color:#1d4ed8'"),el('td',f"{int(r['2순위투찰가']):,}원 ({r['2순위사정율']}%)" if r['2순위투찰가']>0 else '-',"style='background:#f0fdf4;font-weight:bold;color:#15803d'")])) for _, r in df_c.iterrows()]) or el('tr', el('td','현재 마감 전인 조건 일치 신규 공고가 없습니다.',"colspan='9' style='padding:24px'"))
    otrs = ''.join([el('tr', ''.join([el('td',r['개찰일시']),el('td',r['구분']),el('td',r['공고명'],"style='text-align:left'"),el('td',r['수요기관']),el('td',f"{int(r['기초금액']):,}원"),el('td',f"{int(r['개찰예정가격']):,}원"),el('td',f"{r['사정율']:.4f}%","style='font-weight:bold'"),el('td',r.get('적중결과','-'),"style='font-weight:bold;color:#b45309'")]), "style='background:#fef9c3'" if str(r.get('적중결과','')).startswith('★') else ("style='background:#e0f2fe'" if str(r.get('적중결과','')).startswith('◎') else '')) for _, r in df_o.head(25).iterrows()]) or el('tr', el('td','개찰 데이터 없음',"colspan='8' style='padding:20px'"))
    top1_r = next(iter(t_all), (100.22,''))
    avg_s = f"{df_o['사정율'].mean():.4f}%" if not df_o.empty else '-'
    med_s = f"{df_o['사정율'].median():.4f}%" if not df_o.empty else '-'
    css = "body{font-family:'Malgun Gothic',sans-serif;background:#f1f5f9;margin:0;padding:16px;color:#1e293b}.wrap{max-width:1360px;margin:auto}.top{background:#1e3a8a;color:#fff;padding:20px;border-radius:12px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px}.btn{background:#10b981;color:#fff;padding:8px 14px;border-radius:8px;text-decoration:none;font-weight:bold;font-size:13px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:16px 0}.card{background:#fff;padding:16px;border-radius:10px;border-left:4px solid #2563eb}.box{background:#fff;padding:18px;border-radius:10px;margin-bottom:18px;overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px;text-align:center}th,td{padding:9px;border-bottom:1px solid #e2e8f0}th{background:#f8fafc}"
    head = el('head', el('meta','',"charset='UTF-8'")+el('meta','',"name='viewport' content='width=device-width,initial-scale=1'")+el('title','강원도 입찰 모닝 브리핑')+el('style',css))
    top_b = el('div', el('div', el('h2','강원도 입찰 모닝 브리핑 홈페이지',"style='margin:0 0 6px'")+el('div',f"지역: 강원특별자치도 | 종목: {', '.join(KEYWORDS)} | 갱신: {NOW.strftime('%Y-%m-%d %H:%M (KST)')}","style='font-size:13px;color:#cbd5e1'"))+el('a','엑셀 다운로드',"class='btn' href='./latest_bid_report.xlsx' download"), "class='top'")
    cards = el('div', el('div','마감 전 신규 공고'+el('h3',f'{len(df_c)}건'),"class='card'")+el('div','1순위 추천 사정율'+el('h3',f'{top1_r[0]:.4f}%'),"class='card' style='border-left-color:#059669'")+el('div','강원 개찰 평균 / 중앙'+el('h3',f'{avg_s} / {med_s}'),"class='card' style='border-left-color:#d97706'")+el('div','개찰 표본 / 추천 적중'+el('h3',f'{len(df_o)}건 / {hit_cnt}건 적중'),"class='card' style='border-left-color:#7c3aed'"), "class='cards'")
    box1 = el('div', el('h3','오늘의 입찰공고 및 추천 투찰금액 (마감임박순)',"style='margin-top:0'")+el('table', el('thead',el('tr',''.join([el('th',h) for h in ('구분','공고번호','입찰공고명','수요기관','참가지역','마감일시','기초금액','1순위 추천투찰가','2순위 추천투찰가')])))+el('tbody',trs)), "class='box'")
    box2 = el('div', el('h3','최근 강원도 개찰예정가격(개찰가) 이력 (최신 25건)',"style='margin-top:0'")+el('table', el('thead',el('tr',''.join([el('th',h) for h in ('개찰일시','구분','입찰공고명','수요기관','기초금액','개찰예정가격','사정율','추천 적중여부')])))+el('tbody',otrs)), "class='box'")
    html = f"{chr(60)}!DOCTYPE html{chr(62)}" + el('html', head + el('body', el('div', top_b + cards + box1 + box2, "class='wrap'")), "lang='ko'")
    d2b_dict = {str(r['공고번호']): {'title': str(r['공고명']), 'inst': str(r['수요기관']), 'clse': str(r['마감일시']), 'amt': f"{int(r['기초금액']):,}원" if r['기초금액']>0 else '미공개', 'url': str(r['URL']), 'det': str(r.get('상세내용',''))} for _, r in df_c.iterrows() if r['구분']=='국방'}
    modal_html = "<div id='d2bModal' style='display:none;position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.6);z-index:9999;justify-content:center;align-items:center'><div style='background:#fff;width:92%;max-width:760px;max-height:85vh;border-radius:12px;padding:22px;overflow-y:auto;box-shadow:0 10px 25px rgba(0,0,0,0.3)'><div style='display:flex;justify-content:space-between;align-items:center;border-bottom:2px solid #1e3a8a;padding-bottom:10px;margin-bottom:14px'><h3 id='mTitle' style='margin:0;color:#1e3a8a;font-size:17px'></h3><button onclick=\"document.getElementById('d2bModal').style.display='none'\" style='background:#ef4444;color:#fff;border:none;border-radius:6px;padding:6px 12px;cursor:pointer;font-weight:bold'>닫기 ✕</button></div><div id='mMeta' style='background:#f8fafc;padding:12px;border-radius:8px;margin-bottom:12px;font-size:13px;line-height:1.7'></div><div style='margin-bottom:14px'><a id='mLink' href='https://d2b.go.kr' target='_blank' rel='noreferrer noopener' style='display:inline-block;background:#1d4ed8;color:#fff;padding:10px 16px;border-radius:8px;text-decoration:none;font-weight:bold;font-size:13px'>국방전자조달(D2B) 이동 (공고번호 자동복사) ↗</a></div><div style='font-weight:bold;margin-bottom:6px;font-size:14px'>[방위사업청 공고문 상세 데이터]</div><pre id='mBody' style='background:#f1f5f9;padding:12px;border-radius:8px;font-size:12px;white-space:pre-wrap;word-break:break-all;max-height:360px;overflow-y:auto;font-family:inherit'></pre></div></div>"
    script_js = f"<script>const D2B_DATA = {json.dumps(d2b_dict, ensure_ascii=False)}; function openD2B(bno){{ const d = D2B_DATA[bno]; if(!d) return; document.getElementById('mTitle').innerText = '[' + bno + '] ' + d.title; document.getElementById('mMeta').innerHTML = '<b>발주기관:</b> ' + d.inst + ' &nbsp;|&nbsp; <b>기초금액:</b> ' + d.amt + '<br><b>마감일시:</b> <span style=\"color:#dc2626;font-weight:bold\">' + d.clse + '</span>'; document.getElementById('mLink').onclick = function(){{ navigator.clipboard.writeText(bno); alert('공고번호 [' + bno + '] 가 복사되었습니다. 열리는 국방전자조달 검색창에 Ctrl+V 하세요.'); }}; document.getElementById('mBody').innerText = d.det || '상세 공고문 원문은 상단 국방전자조달 이동 버튼을 눌러 확인하세요.'; document.getElementById('d2bModal').style.display = 'flex'; }}</script>"
    html = html.replace('</body>', modal_html + script_js + '</body>')
    with open('index.html', 'w', encoding='utf-8') as f: f.write(html)
    print('SUCCESS', flush=True)

if __name__ == '__main__':
    main()
