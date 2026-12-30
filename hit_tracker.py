"""추천금액을 개찰 전에 기록하고, 개찰 뒤 낙찰하한 통과 여부를 판정한다. 통과는 낙찰이 아니다."""
import json
import math
import re
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

LOG = Path('rec_log.json')
FMT = '%Y-%m-%d %H:%M'


def now():
    return datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)


def to_time(value):
    d = re.sub(r'\D', '', str(value or ''))[:12]
    try:
        return datetime.strptime(d, '%Y%m%d%H%M') if len(d) == 12 else None
    except ValueError:
        return None


def num(value):
    try:
        n = float(str(value).replace(',', ''))
        return n if math.isfinite(n) else 0.0
    except ValueError:
        return 0.0


def floor_amount(price, lower_rate, a_value):
    v = a_value + (price - a_value) * lower_rate / 100 if 0 < a_value < price else price * lower_rate / 100
    return math.ceil(round(v, 4))


def load():
    if not LOG.exists():
        return {}
    return json.loads(LOG.read_text(encoding='utf-8'))  # 깨진 파일은 덮어쓰지 않고 오류를 낸다


def record(log, rows, recommendations, at):
    """마감 전 공고만 기록. 마감 전에 추천이 바뀌면 마지막 값을 남긴다."""
    for row in rows:
        bno = str(row.get('공고번호') or '')
        rec = recommendations.get(bno) or {}
        close = to_time(row.get('마감일시'))
        base, lower = num(row.get('기초금액')), num(row.get('하한율'))
        if row.get('구분') == '국방' or not (close and at < close and rec.get('amount') and base and lower):
            continue
        log[bno] = {'구분': row.get('구분'), '공고명': row.get('공고명'), '수요기관': row.get('수요기관'),
                    '마감일시': close.strftime(FMT), '기록시각': at.strftime(FMT), '추천금액': rec['amount'],
                    '사정율': rec.get('rate'), '기초금액': base, '하한율': lower, 'A값': num(row.get('A값'))}


def judge(entry, opened_at, price):
    opened = to_time(opened_at)
    if not opened or price <= 0 or to_time(entry['기록시각']) >= opened:
        return
    floor = floor_amount(price, entry['하한율'], entry['A값'])
    entry.update({'개찰일시': opened.strftime(FMT), '예정가격': price, '실제하한': floor,
                  '판정': '하한 통과' if entry['추천금액'] >= floor else '하한 미달'})


def evaluate(log, history, fetch_price, at, limit=40):
    """저장된 개찰이력으로 판정하고, 없으면 공고번호로 예정가격을 조회한다."""
    known = {str(h.get('공고번호')): h for h in history if h.get('공고번호')}
    asked = 0
    for bno, entry in sorted(log.items(), key=lambda kv: kv[1]['마감일시'], reverse=True):
        if entry.get('판정') or to_time(entry['마감일시']) > at:
            continue
        h = known.get(bno)
        if h:
            judge(entry, h.get('개찰일시'), num(h.get('개찰예정가격')))
        elif asked < limit and to_time(entry['마감일시']) > at - timedelta(days=30):
            asked += 1
            opened_at, price = fetch_price(entry['구분'], bno)
            judge(entry, opened_at, price)


def update(df, recommendations, history, fetch_price):
    at = now()
    log = load()
    record(log, df.to_dict('records') if not df.empty else [], recommendations, at)
    evaluate(log, history, fetch_price, at)
    LOG.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding='utf-8')
    done = sum(1 for e in log.values() if e.get('판정'))
    print(f'추천 기록 {len(log)}건, 판정 {done}건', flush=True)
    return log


def render_recent(history, limit=30):
    """저장된 개찰자료 중 강원 발주처의 최근 개찰 결과."""
    items = [h for h in history if str(h.get('수요기관') or '').startswith(('강원', '(주)강원랜드'))]
    items.sort(key=lambda h: str(h.get('개찰일시') or ''), reverse=True)
    latest = max((str(h.get('개찰일시') or '') for h in history), default='')[:10] or '없음'
    cols = ''.join(f'<th>{c}</th>' for c in ('개찰일시', '구분', '공고명', '수요기관', '기초금액', '예정가격', '사정율'))
    trs = ''.join(
        f"<tr><td>{escape(str(h.get('개찰일시') or ''))}</td><td>{escape(str(h.get('구분') or ''))}</td>"
        f"<td>{escape(str(h.get('공고명') or ''))}</td><td>{escape(str(h.get('수요기관') or ''))}</td>"
        f"<td>{num(h.get('기초금액')):,.0f}</td><td>{num(h.get('개찰예정가격')):,.0f}</td>"
        f"<td>{num(h.get('사정율')):.4f}%</td></tr>" for h in items[:limit])
    trs = trs or '<tr><td colspan="7">표시할 개찰 결과가 없습니다.</td></tr>'
    return (f'<section><h2>최근 개찰 결과 (강원)</h2><p>저장된 자료의 마지막 개찰일: {latest}</p>'
            f'<div style="overflow-x:auto"><table class="bid-table"><tr>{cols}</tr>{trs}</table></div></section>')


def render(log):
    done = sorted((e for e in log.values() if e.get('판정')), key=lambda e: e['개찰일시'], reverse=True)
    passed = sum(e['판정'] == '하한 통과' for e in done)
    head = '<h2>추천금액 검증 (개찰 전 기록분)</h2>'
    note = '<p>하한 통과는 낙찰을 뜻하지 않습니다.</p>'
    if not done:
        return f'<section>{head}<p>아직 개찰된 기록이 없습니다. 기록 중 {len(log)}건.</p>{note}</section>'
    trs = ''.join(
        f"<tr><td>{e['개찰일시']}</td><td>{escape(str(e['구분']))}</td><td>{escape(str(e['공고명']))}</td>"
        f"<td>{escape(str(e['수요기관']))}</td><td>{e['추천금액']:,.0f}</td><td>{e['실제하한']:,.0f}</td>"
        f"<td>{e['추천금액'] - e['실제하한']:+,.0f}</td><td>{e['판정']}</td></tr>" for e in [e for e in done if e['판정'] == '하한 통과'][:100])
    trs = trs or '<tr><td colspan="8">하한 통과 건이 아직 없습니다.</td></tr>'
    cols = ''.join(f'<th>{c}</th>' for c in ('개찰일시', '구분', '공고명', '수요기관', '추천금액', '실제 하한', '차액', '판정'))
    return (f'<section>{head}<p><strong>판정 {len(done)}건 · 하한 통과 {passed}건 ({passed / len(done) * 100:.1f}%) · 미달 {len(done) - passed}건</strong></p>{note}<p>표에는 하한 통과 건만 표시합니다.</p>'
            f'<div style="overflow-x:auto"><table><tr>{cols}</tr>{trs}</table></div></section>')
