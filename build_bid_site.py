
def fetch_openings():
    ops = (('怨듭궗','getOpengResultListInfoCnstwk','getOpengResultListInfoCnstwkPreparatoryPcDetail'),('?⑹뿭','getOpengResultListInfoServc','getOpengResultListInfoServcPreparatoryPcDetail'))
    cands, seen = [], set()
    for s, e in get_ranges(42):
        for bt, lop, dop in ops:
            for it in call_api(f'{URL_S}/{lop}', {'inqryDiv':'1','inqryBgnDt':s,'inqryEndDt':e}, 2):
                bno, title, inst = str(it.get('bidNtceNo','')), str(it.get('bidNtceNm','')), str(it.get('dminsttNm',''))
                if not bno or bno in seen or not any(k in title for k in KEYWORDS) or not is_gw(f'{inst} {title}'): continue
                seen.add(bno); cands.append((bt, dop, it))
    cands.sort(key=lambda x: str(x[2].get('opengDt','')), reverse=True)
    rows = []
    for bt, dop, it in cands[:35]:
        bno = str(it.get('bidNtceNo',''))
        b_amt, p_prc = pd.to_numeric(it.get('bssamt'), errors='coerce'), pd.to_numeric(it.get('plnprc'), errors='coerce')
        if pd.isna(b_amt) or pd.isna(p_prc) or b_amt <= 0 or p_prc <= 0:
            d0 = next(iter(call_api(f'{URL_S}/{dop}', {'inqryDiv':'1','bidNtceNo':bno}, 1)), {})
            b_amt, p_prc = pd.to_numeric(d0.get('bssamt'), errors='coerce'), pd.to_numeric(d0.get('plnprc'), errors='coerce')
        if pd.notna(b_amt) and pd.notna(p_prc) and b_amt > 0 and p_prc > 0:
            rate = round((float(p_prc)/float(b_amt))*100, 4)
            if 97.0 <= rate <= 103.0:
                rows.append({'媛쒖같?쇱떆':str(it.get('opengDt','')),'援щ텇':bt,'怨듦퀬紐?:str(it.get('bidNtceNm','')),'?섏슂湲곌?':str(it.get('dminsttNm','')),'湲곗큹湲덉븸':float(b_amt),'媛쒖같?덉젙媛寃?:float(p_prc),'?ъ젙??:rate})
    print('Openings:', len(rows), flush=True)
    return pd.DataFrame(rows)

def get_top5(df, rng=None):
    if df.empty: return [(100.22,'?쒖? 以묒떖'),(100.12,'?쎄컯??),(100.32,'?곷떒 怨듬왂'),(99.88,'?섎떒 諛⑹뼱'),(100.05,'?됯퇏 吏吏')]
    sub = df.copy()
    if rng is not None:
        f = sub[(sub['?ъ젙??] >= 100.0 - rng) & (sub['?ъ젙??] <= 100.0 + rng)]
        if len(f) >= 5: sub = f
    bins = np.arange(97.0, 103.2, 0.2)
    labels = [f'{b:.2f}~{b+0.2:.2f}%' for b in bins[:-1]]
    sub['bin'] = pd.cut(sub['?ъ젙??], bins=bins, labels=labels, right=False)
    vc = sub['bin'].value_counts()
    cands = [(round(float(sub[sub['bin']==b]['?ъ젙??].median()), 4), f'理쒕떎諛吏?{b})') for b in vc[vc>0].head(3).index]
    cands += [(round(float(sub.head(10)['?ъ젙??].median()), 4), '理쒓렐10嫄?異붿꽭'), (round(float(sub['?ъ젙??].mean()), 4), '?꾩껜 ?됯퇏')]
    out, used = [], set()
    for r, m in cands:
        if r not in used: used.add(r); out.append((r, m))
        if len(out) >= 5: break
    return out

def el(name, text='', attr=''):
    lt, gt = chr(60), chr(62)
    return f"{lt}{name}{' '+attr if attr else ''}{gt}{text}{lt}/{name}{gt}"

def main():
    if not KEY: raise RuntimeError('G2B_SERVICE_KEY missing')
    df_n, df_o = fetch_notices(), fetch_openings()
    t_all, t_r2, t_r3 = get_top5(df_o), get_top5(df_o, 2), get_top5(df_o, 3)
    crows = []
    for _, r in df_n.iterrows():
        rec = t_r3 if r['踰붿쐞'] == 3 else t_r2
        item = {'援щ텇':r['援щ텇'],'怨듦퀬踰덊샇':r['怨듦퀬踰덊샇'],'怨듦퀬紐?:r['怨듦퀬紐?],'?섏슂湲곌?':r['?섏슂湲곌?'],'吏??:r['吏??],'留덇컧?쇱떆':r['留덇컧?쇱떆'],'湲곗큹湲덉븸':r['湲곗큹湲덉븸'],'?섑븳??:r['?섑븳??],'URL':r['URL']}
        for i, (rv, _) in enumerate(rec, 1):
            item[f'{i}?쒖쐞?ъ젙??] = rv
            item[f'{i}?쒖쐞?ъ같媛'] = int(np.ceil(((r['湲곗큹湲덉븸']*rv/100.0 - r['A媛?])*r['?섑븳??]/100.0) + r['A媛?])) if r['湲곗큹湲덉븸'] > 0 else 0
        crows.append(item)
    df_c = pd.DataFrame(crows)
    with pd.ExcelWriter('latest_bid_report.xlsx', engine='openpyxl') as w:
        (df_c.drop(columns=['URL'], errors='ignore') if not df_c.empty else pd.DataFrame([{'?덈궡':'留덇컧 ???좉퇋 怨듦퀬 ?놁쓬'}])).to_excel(w, sheet_name='?ㅻ뒛???낆같怨듦퀬', index=False)
        pd.DataFrame([{'?쒖쐞':f'{i}?쒖쐞','?ъ젙??%)':r,'洹쇨굅':m} for i,(r,m) in enumerate(t_all,1)]).to_excel(w, sheet_name='異붿쿇?ъ젙????, index=False)
        if not df_o.empty: df_o.to_excel(w, sheet_name='媛뺤썝_媛쒖같媛?대젰', index=False)
    trs = ''.join([el('tr', ''.join([el('td',r['援щ텇']),el('td',r['怨듦퀬踰덊샇']),el('td',el('a',r['怨듦퀬紐?],f"href='{r['URL']}' target='_blank'"),"style='text-align:left'"),el('td',r['?섏슂湲곌?']),el('td',r['吏??]),el('td',r['留덇컧?쇱떆'],"style='color:#dc2626;font-weight:bold'"),el('td',f"{int(r['湲곗큹湲덉븸']):,}?? if r['湲곗큹湲덉븸']>0 else '誘멸났媛?),el('td',f"{int(r['1?쒖쐞?ъ같媛']):,}??({r['1?쒖쐞?ъ젙??]}%)" if r['1?쒖쐞?ъ같媛']>0 else '-',"style='background:#eff6ff;font-weight:bold;color:#1d4ed8'"),el('td',f"{int(r['2?쒖쐞?ъ같媛']):,}??({r['2?쒖쐞?ъ젙??]}%)" if r['2?쒖쐞?ъ같媛']>0 else '-',"style='background:#f0fdf4;font-weight:bold;color:#15803d'")])) for _, r in df_c.iterrows()]) or el('tr', el('td','?꾩옱 留덇컧 ?꾩씤 議곌굔 ?쇱튂 ?좉퇋 怨듦퀬媛 ?놁뒿?덈떎.',"colspan='9' style='padding:24px'"))
    otrs = ''.join([el('tr', ''.join([el('td',r['媛쒖같?쇱떆']),el('td',r['援щ텇']),el('td',r['怨듦퀬紐?],"style='text-align:left'"),el('td',r['?섏슂湲곌?']),el('td',f"{int(r['湲곗큹湲덉븸']):,}??),el('td',f"{int(r['媛쒖같?덉젙媛寃?]):,}??),el('td',f"{r['?ъ젙??]:.4f}%","style='font-weight:bold'")])) for _, r in df_o.head(25).iterrows()]) or el('tr', el('td','媛쒖같 ?곗씠???놁쓬',"colspan='7' style='padding:20px'"))
    top1_r = next(iter(t_all), (100.22,''))
    avg_s = f"{df_o['?ъ젙??].mean():.4f}%" if not df_o.empty else '-'
    med_s = f"{df_o['?ъ젙??].median():.4f}%" if not df_o.empty else '-'
    css = "body{font-family:'Malgun Gothic',sans-serif;background:#f1f5f9;margin:0;padding:16px;color:#1e293b}.wrap{max-width:1360px;margin:auto}.top{background:#1e3a8a;color:#fff;padding:20px;border-radius:12px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px}.btn{background:#10b981;color:#fff;padding:8px 14px;border-radius:8px;text-decoration:none;font-weight:bold;font-size:13px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:16px 0}.card{background:#fff;padding:16px;border-radius:10px;border-left:4px solid #2563eb}.box{background:#fff;padding:18px;border-radius:10px;margin-bottom:18px;overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px;text-align:center}th,td{padding:9px;border-bottom:1px solid #e2e8f0}th{background:#f8fafc}"
    head = el('head', el('meta','',"charset='UTF-8'")+el('meta','',"name='viewport' content='width=device-width,initial-scale=1'")+el('title','媛뺤썝???낆같 紐⑤떇 釉뚮━??)+el('style',css))
    top_b = el('div', el('div', el('h2','媛뺤썝???낆같 紐⑤떇 釉뚮━???덊럹?댁?',"style='margin:0 0 6px'")+el('div',f"吏?? 媛뺤썝?밸퀎?먯튂??| 醫낅ぉ: {', '.join(KEYWORDS)} | 媛깆떊: {NOW.strftime('%Y-%m-%d %H:%M (KST)')}","style='font-size:13px;color:#cbd5e1'"))+el('a','?묒? ?ㅼ슫濡쒕뱶',"class='btn' href='./latest_bid_report.xlsx' download"), "class='top'")
    cards = el('div', el('div','留덇컧 ???좉퇋 怨듦퀬'+el('h3',f'{len(df_c)}嫄?),"class='card'")+el('div','1?쒖쐞 異붿쿇 ?ъ젙??+el('h3',f'{top1_r:.4f}%'),"class='card' style='border-left-color:#059669'")+el('div','媛뺤썝 媛쒖같 ?됯퇏 / 以묒븰'+el('h3',f'{avg_s} / {med_s}'),"class='card' style='border-left-color:#d97706'")+el('div','遺꾩꽍 媛쒖같 ?쒕낯??+el('h3',f'{len(df_o)}嫄?),"class='card' style='border-left-color:#7c3aed'"), "class='cards'")
    box1 = el('div', el('h3','?ㅻ뒛???낆같怨듦퀬 諛?異붿쿇 ?ъ같湲덉븸 (留덇컧?꾨컯??',"style='margin-top:0'")+el('table', el('thead',el('tr',''.join([el('th',h) for h in ('援щ텇','怨듦퀬踰덊샇','?낆같怨듦퀬紐?,'?섏슂湲곌?','李멸?吏??,'留덇컧?쇱떆','湲곗큹湲덉븸','1?쒖쐞 異붿쿇?ъ같媛','2?쒖쐞 異붿쿇?ъ같媛')])))+el('tbody',trs)), "class='box'")
    box2 = el('div', el('h3','理쒓렐 媛뺤썝??媛쒖같?덉젙媛寃?媛쒖같媛) ?대젰 (理쒖떊 25嫄?',"style='margin-top:0'")+el('table', el('thead',el('tr',''.join([el('th',h) for h in ('媛쒖같?쇱떆','援щ텇','?낆같怨듦퀬紐?,'?섏슂湲곌?','湲곗큹湲덉븸','媛쒖같?덉젙媛寃?,'?ъ젙??)])))+el('tbody',otrs)), "class='box'")
    html = f"{chr(60)}!DOCTYPE html{chr(62)}" + el('html', head + el('body', el('div', top_b + cards + box1 + box2, "class='wrap'")), "lang='ko'")
    with open('index.html', 'w', encoding='utf-8') as f: f.write(html)
    print('SUCCESS', flush=True)

if __name__ == '__main__':
    main()
