"""개찰 결과(예정가격) 수집. 빠진 날짜까지 최신순으로 채운다. (m = build_bid_site 모듈)"""
import json
import time
from datetime import timedelta

LOOKBACK_DAYS = 14
KEEP_DAYS = 180
MAX_DETAILS = 300   # 한 번 실행당 예정가격 조회 상한
BUDGET = 240        # 총 시간(초)
TERMS = ('전기', '기계', '냉난방', '냉온수', '배관', '환기', '보일러', '계측', '계장', '제어')


class Stop(Exception):
    pass


def request(m, op, params):
    """재시도 없이 한 번 호출. 요청 주소에 인증키가 있어 오류 전문은 남기지 않는다."""
    try:
        r = m.SES.get(f'{m.URL_S}/{op}', timeout=(10, 30),
                      params={'serviceKey': m.KEY, 'numOfRows': 500, 'type': 'json', **params})
        if r.status_code != 200:
            raise Stop(f'HTTP {r.status_code}')
        resp = r.json().get('response') or {}
        if str((resp.get('header') or {}).get('resultCode', '')) != '00':
            raise Stop(f"API {(resp.get('header') or {}).get('resultCode')}")
    except Stop:
        raise
    except Exception as ex:
        raise Stop(type(ex).__name__)
    body = resp.get('body') or {}
    items = body.get('items') or []
    if isinstance(items, dict):
        items = items.get('item') or [items]
    return ([items] if isinstance(items, dict) else items), int(body.get('totalCount') or 0)


def key(x):
    return str(x.get('공고번호') or x.get('공고명') or ''), str(x.get('공고차수') or '')


def collect(m, history, records):
    known = {key(x)[0] for x in history}
    start_time, asked, fails = time.time(), 0, 0

    def over():
        return asked >= MAX_DETAILS or time.time() - start_time > BUDGET or fails >= 3

    for days_ago in range(1, LOOKBACK_DAYS + 1):  # 최신 날짜부터
        day = (m.NOW - timedelta(days=days_ago)).strftime('%Y%m%d')
        for kind, (suffix, detail_op) in m.OPENING_ENDPOINTS.items():
            if over():
                return asked
            items, page = [], 1
            try:
                while page <= 10:
                    part, total = request(m, f'getOpengResultListInfo{suffix}',
                                          {'pageNo': page, 'inqryDiv': '3', 'inqryBgnDt': day + '0000', 'inqryEndDt': day + '2359'})
                    items += part
                    if not part or len(items) >= total:
                        break
                    page += 1
                fails = 0
            except Stop as ex:
                fails += 1
                print(f'개찰 목록 실패 {kind} {day}: {ex}', flush=True)
                continue
            for item in items:
                bno, order = str(item.get('bidNtceNo') or ''), str(item.get('bidNtceOrd') or '')
                title = str(item.get('bidNtceNm') or '')
                opened = m.parse_opening_datetime(item.get('opengDt'))
                if not bno or bno in known or not opened or not any(t in title for t in TERMS):
                    continue
                if over():
                    return asked
                known.add(bno)
                asked += 1
                try:
                    rows, _ = request(m, detail_op, {'pageNo': 1, 'inqryDiv': '2', 'bidNtceNo': bno})
                    fails = 0
                except Stop as ex:
                    fails += 1
                    print(f'예정가격 조회 실패 {bno}: {ex}', flush=True)
                    continue
                for row in reversed(rows):
                    base, price = m.parse_api_number(row.get('bssamt')), m.parse_api_number(row.get('plnprc'))
                    if str(row.get('bidNtceNo')) == bno and base and price:
                        records.append({'공고번호': bno, '공고차수': order, '개찰일시': opened.strftime('%Y-%m-%d %H:%M:%S'),
                                        '구분': kind, '공고명': title, '수요기관': str(item.get('dminsttNm') or item.get('ntceInsttNm') or ''),
                                        '기초금액': base, '개찰예정가격': price, '사정율': round(price / base * 100, 4)})
                        break
    return asked


def update(m, history, path='openings_history.json'):
    records = []
    asked = collect(m, history, records)
    print(f'개찰 수집: 조회 {asked}건, 새 자료 {len(records)}건', flush=True)
    if not records:
        return history
    cutoff = (m.NOW - timedelta(days=KEEP_DAYS)).strftime('%Y-%m-%d')
    merged = {key(x): x for x in history + records if str(x.get('개찰일시') or '') >= cutoff}
    result = sorted(merged.values(), key=lambda x: str(x.get('개찰일시')), reverse=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    return result
