"""예비가격 추첨 몬테카를로 시뮬레이션(화면에서 실행)."""

SCRIPT = r"""<script>
function mcSimulate(low, high, n) {
  // 범위를 15칸으로 나눠 예비가격 1개씩 만들고, 그중 4개를 무작위 추첨해 평균
  var out = new Array(n), step = (high - low) / 15;
  for (var k = 0; k < n; k++) {
    var p = [], i, j, t, sum = 0;
    for (i = 0; i < 15; i++) p.push(100 + low + step * (i + Math.random()));
    for (i = 0; i < 4; i++) {
      j = i + Math.floor(Math.random() * (15 - i));
      t = p[i]; p[i] = p[j]; p[j] = t; sum += p[i];
    }
    out[k] = sum / 4;
  }
  return out.sort(function (a, b) { return a - b; });
}
function mcFloor(base, rate, lower, a) {
  var est = base * rate / 100, v = a > 0 && est > a ? a + (est - a) * lower / 100 : est * lower / 100;
  return Math.ceil(Math.round(v * 10000) / 10000);
}
function mcOpen(btn) {
  var d = btn.dataset, base = +d.base, lower = +d.lower, a = +d.a;
  var r = mcSimulate(+d.low, +d.high, 20000);
  var floors = r.map(function (x) { return mcFloor(base, x, lower, a); });
  var won = function (v) { return v.toLocaleString('ko-KR') + '원'; };
  var q = function (p) { return Math.min(r.length - 1, Math.floor(r.length * p)); };
  var bins = new Array(20).fill(0);
  r.forEach(function (x) { bins[Math.min(19, Math.floor((x - 100 - d.low) / (d.high - d.low) * 20))]++; });
  var max = Math.max.apply(null, bins);
  var bars = bins.map(function (c) { return '<i style="flex:1;background:#2563eb;height:' + (c / max * 100) + '%"></i>'; }).join('');
  var rows = [0.1, 0.25, 0.5, 0.75, 0.9, 0.95].map(function (p) {
    return '<tr><td>' + Math.round(p * 100) + '%</td><td>' + r[q(p)].toFixed(4) + '%</td><td>' + won(floors[q(p)]) + '</td></tr>';
  }).join('');
  var box = document.createElement('dialog');
  box.style.cssText = 'max-width:440px;width:92%;border-radius:10px;border:1px solid #94a3b8';
  box.innerHTML = '<h3>몬테카를로 시뮬레이션 (2만 회)</h3><p>사정율 분포</p>' +
    '<div style="display:flex;align-items:flex-end;gap:1px;height:90px">' + bars + '</div>' +
    '<div style="display:flex;justify-content:space-between"><span>' + (100 + +d.low) + '%</span><span>' + (100 + +d.high) + '%</span></div>' +
    '<table style="width:100%"><tr><th>하한 미달이 아닐 확률</th><th>사정율</th><th>투찰금액</th></tr>' + rows + '</table>' +
    '<p>내 투찰금액 <input inputmode="numeric" style="width:150px"> <b></b></p>' +
    '<p style="font-size:12px">낙찰 확률이 아닙니다. 예비가격을 가정한 모의 추첨이며 실제 결과를 예측하지 않습니다.</p>' +
    '<button type="button">닫기</button>';
  document.body.appendChild(box);
  box.querySelector('input').oninput = function () {
    var v = +this.value.replace(/[^0-9]/g, ''), lo = 0, hi = floors.length;
    while (lo < hi) { var m = (lo + hi) >> 1; if (floors[m] <= v) lo = m + 1; else hi = m; }
    box.querySelector('b').textContent = v ? '하한 미달이 아닐 확률 ' + (lo / floors.length * 100).toFixed(1) + '%' : '';
  };
  box.querySelector('button').onclick = function () { box.close(); box.remove(); };
  box.showModal();
}
</script>"""


def button(base, lower, a_value, low, high):
    return (f'<button type="button" class="mc-btn" onclick="event.stopPropagation();mcOpen(this)" data-base="{base}" '
            f'data-lower="{lower}" data-a="{a_value}" data-low="{low}" data-high="{high}">시뮬레이션</button>')
