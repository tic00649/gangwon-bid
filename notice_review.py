"""나라장터 첨부 공고서(PDF·HWPX·HWP)를 읽어 참가 지역을 판정한다."""
import io
import re
import struct
import zipfile
import zlib

SIDO = ('서울', '부산', '대구', '인천', '광주', '대전', '울산', '세종', '경기', '강원', '충청북', '충북', '충청남', '충남',
        '전라북', '전북', '전라남', '전남', '경상북', '경북', '경상남', '경남', '제주')
OTHER_GW = ('춘천', '원주', '강릉', '동해시', '태백', '속초', '삼척', '홍천', '횡성', '평창', '정선', '철원', '화천', '양구', '인제', '고성', '양양')
MAX_BYTES = 15 * 1024 * 1024


def hwp_text(data):
    import olefile
    ole = olefile.OleFileIO(io.BytesIO(data))
    packed = ole.openstream('FileHeader').read()[36] & 1
    out = []
    for path in ole.listdir():
        if path[0] != 'BodyText':
            continue
        raw = ole.openstream(path).read()
        if packed:
            raw = zlib.decompress(raw, -15)
        i = 0
        while i + 4 <= len(raw):
            head = struct.unpack_from('<I', raw, i)[0]
            tag, size = head & 0x3FF, head >> 20
            i += 4
            if size == 0xFFF:
                size = struct.unpack_from('<I', raw, i)[0]
                i += 4
            if tag == 67:  # 문단 글자
                chunk, j, chars = raw[i:i + size], 0, []
                while j + 2 <= len(chunk):
                    code = struct.unpack_from('<H', chunk, j)[0]
                    if code >= 32:
                        chars.append(chr(code))
                        j += 2
                    elif code in (0, 10, 13, 24, 25, 26, 27, 28, 29, 30, 31):
                        chars.append(' ')
                        j += 2
                    else:  # 표·개체 등 제어문자는 8글자 폭
                        j += 16
                out.append(''.join(chars))
            i += size
    return ' '.join(out)


def extract_text(name, data):
    if data[:4] == b'%PDF':
        from pypdf import PdfReader
        return ' '.join(p.extract_text() or '' for p in PdfReader(io.BytesIO(data)).pages[:30])
    if data[:4] == b'\xd0\xcf\x11\xe0':
        return hwp_text(data)
    if data[:2] == b'PK' and name.lower().endswith('.hwpx'):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = ' '.join(z.read(n).decode('utf-8', 'ignore') for n in z.namelist() if n.startswith('Contents/section'))
        return re.sub(r'<[^>]+>', ' ', xml)
    return ''


def judge(text):
    """('ok'|'no'|'unknown', 지역 표시, 근거 문장)"""
    t = ' '.join(text.split())
    if len(t) < 500 or '입찰' not in t and '견적' not in t:
        return 'unknown', '', ''
    clauses = []
    for m in re.finditer(r'주된\s*영업소|본점\s*소재지|본사\s*소재지', t):
        w = t[max(m.start() - 80, 0):m.end() + 120]
        if re.search(r'소재|둔|두고|있는', w) and (any(s in w for s in SIDO) or '영월' in w or any(c in w for c in OTHER_GW)):
            clauses.append(w)
    joint = bool(re.search(r'공동\s*(수급|이행|도급)', t))
    for w in clauses:
        if '영월' in w:
            return 'ok', '강원특별자치도 영월군', w
    for w in clauses:
        if '강원' in w and not any(c in w for c in OTHER_GW):
            return 'ok', '강원특별자치도', w
    if clauses:
        return ('unknown' if joint else 'no'), '', clauses[0]
    m = re.search(r'지역\s*제한\s*(은|을)?\s*(없|하지\s*않|두지\s*않)', t)
    if m:
        return 'ok', '전국', t[max(m.start() - 60, 0):m.end() + 40]
    # 참가자격은 있는데 영업소·소재지 제한 문구가 전혀 없으면 전국
    if '참가자격' in t and not re.search(r'주된\s*영업|본점|본사|영업장|소재|지역\s*제한', t):
        return 'ok', '전국', ''
    return 'unknown', '', ''


def review_notice(item, session):
    files = [(str(item.get(f'ntceSpecFileNm{i}') or ''), str(item.get(f'ntceSpecDocUrl{i}') or '')) for i in range(1, 11)]
    files = [(n, u) for n, u in files if u and n.lower().endswith(('.pdf', '.hwp', '.hwpx'))]
    files.sort(key=lambda f: '공고' not in f[0])
    error = '첨부 공고서 없음'
    for name, url in files[:3]:
        try:
            r = session.get(url, timeout=20, headers={'User-Agent': 'Mozilla/5.0'})
            if r.status_code != 200 or len(r.content) > MAX_BYTES:
                error = f'내려받기 실패 HTTP {r.status_code}'
                continue
            result = judge(extract_text(name, r.content))
            if result[0] != 'unknown':
                return result
            error = '판정 문구를 찾지 못함'
        except Exception as ex:
            error = f'읽기 실패 {type(ex).__name__}'
    return 'unknown', '', error
