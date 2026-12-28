(function () {
  'use strict';

  const TABLE_ID = 'todayBidTable';
  const HISTORY_URL = './openings_history.json';
  const LABELS = {
    bidNo: '공고번호',
    type: '구분',
    title: '공고명',
    institution: '수요기관',
    license: '업종제한',
    region: '지역',
    base: '기초금액',
    lowerRate: '하한율',
    aValue: 'A값',
    recommendedRate: '1순위 추천 사정율',
    recommendedAmount: '1순위 추천 투찰가',
    deadline: '마감일시'
  };
  const WORK_GROUPS = [
    { name: '전기안전관리대행', notice: ['전기안전관리대행', '안전관리대행'], history: ['전기안전관리', '안전관리대행'] },
    { name: '계측·제어', notice: ['자동제어', '계측제어', '계측', '계장', '제어'], history: ['자동제어', '계측', '계장', '제어'] },
    { name: '기계설비', notice: ['기계설비', '기계', '냉난방', '냉온수', '냉각탑', '배관', '환기', '보일러'], history: ['기계', '냉난방', '냉온수', '냉각탑', '배관', '환기', '보일러'] },
    { name: '전기공사', notice: ['전기공사', '전기공사업', '전기시설', '전기설비', '배전반', '전기'], history: ['전기', '배전반'] }
  ];
  let historyPromise;

  function normalize(value) {
    return String(value || '').replace(/[^가-힣A-Za-z0-9]+/g, '').toLowerCase();
  }

  function readCell(row, label) {
    const cell = Array.from(row.cells).find(function (item) {
      return item.dataset.label === label;
    });
    return cell ? cell.textContent.trim() : '';
  }

  function parseNumber(value) {
    const match = String(value || '').replace(/,/g, '').match(/-?\d+(?:\.\d+)?/);
    return match ? Number(match[0]) : null;
  }

  function createInferenceCell(row, linkIndex) {
    const cell = document.createElement('td');
    cell.dataset.label = '추론근거';
    cell.className = 'action-cell';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn-inference';
    button.textContent = '추론';
    button.setAttribute('aria-label', '공고 추론근거 엑셀 다운로드');

    Object.keys(LABELS).forEach(function (key) {
      button.dataset[key] = readCell(row, LABELS[key]);
    });
    row.insertBefore(cell, row.cells[linkIndex + 1] || null);
    cell.appendChild(button);
  }

  function ensureInferenceColumn() {
    const table = document.getElementById(TABLE_ID);
    if (!table || !table.tHead || !table.tHead.rows.length) return;
    const header = table.tHead.rows[0];
    let inferenceIndex = Array.from(header.cells).findIndex(function (cell) {
      return cell.textContent.trim() === '추론근거';
    });
    const linkIndex = Array.from(header.cells).findIndex(function (cell) {
      return cell.textContent.trim() === '링크';
    });
    if (linkIndex < 0) return;

    if (inferenceIndex < 0) {
      const newHeader = document.createElement('th');
      newHeader.textContent = '추론근거';
      header.insertBefore(newHeader, header.cells[linkIndex + 1] || null);
      inferenceIndex = linkIndex + 1;
    }

    Array.from(table.tBodies[0] ? table.tBodies[0].rows : []).forEach(function (row) {
      if (row.querySelector('.empty')) return;
      const hasInferenceCell = Array.from(row.cells).some(function (cell) {
        return cell.dataset.label === '추론근거';
      });
      if (!hasInferenceCell) createInferenceCell(row, linkIndex);
    });
  }

  function ensureNoticePdfReviewColumn() {
    const table = document.getElementById(TABLE_ID);
    if (!table || !table.tHead || !table.tHead.rows.length) return;
    const header = table.tHead.rows[0];
    const inferenceIndex = Array.from(header.cells).findIndex(function (cell) {
      return cell.textContent.trim() === '추론근거';
    });
    if (inferenceIndex < 0) return;

    let reviewIndex = Array.from(header.cells).findIndex(function (cell) {
      return cell.textContent.trim() === '공고서 확인';
    });
    if (reviewIndex < 0) {
      const reviewHeader = document.createElement('th');
      reviewHeader.textContent = '공고서 확인';
      header.insertBefore(reviewHeader, header.cells[inferenceIndex + 1] || null);
      reviewIndex = inferenceIndex + 1;
    }

    const verifiedNumbers = new Set(Array.from(
      document.querySelectorAll('.notice-eligibility strong')
    ).map(function (item) {
      return item.textContent.split('·')[0].trim();
    }).filter(Boolean));
    const noticeNumbers = new Set();
    const verifiedRows = new Set();
    const rows = Array.from(table.tBodies[0] ? table.tBodies[0].rows : [])
      .filter(function (row) { return !row.querySelector('.empty'); });

    rows.forEach(function (row, index) {
      const bidNo = readCell(row, LABELS.bidNo) || 'row-' + index;
      const cell = Array.from(row.cells).find(function (item) {
        return item.dataset.label === '공고서 확인';
      }) || document.createElement('td');
      const verified = verifiedNumbers.has(bidNo) ||
        Boolean(cell.querySelector('.notice-pdf-verified'));
      let badge = cell.querySelector('.notice-pdf-status');
      if (!badge) {
        badge = document.createElement('span');
        badge.className = 'notice-pdf-status';
        cell.appendChild(badge);
      }
      cell.dataset.label = '공고서 확인';
      cell.className = 'notice-pdf-status-cell';
      cell.title = verified ? '공고서 변환 PDF 확인 완료' : '공고서 원문 PDF 미검토';
      badge.className = 'notice-pdf-status ' +
        (verified ? 'notice-pdf-verified' : 'notice-pdf-pending');
      badge.textContent = verified ? 'PDF 확인완료' : '미확인';
      if (!cell.parentElement) {
        row.insertBefore(cell, row.cells[reviewIndex] || null);
      }
      noticeNumbers.add(bidNo);
      if (verified) verifiedRows.add(bidNo);
    });

    let summary = document.getElementById('noticePdfReviewSummary');
    if (!summary) {
      summary = document.createElement('aside');
      summary.id = 'noticePdfReviewSummary';
      summary.className = 'notice-pdf-summary';
      summary.setAttribute('aria-label', '공고서 PDF 확인 현황');
      const tableContainer = table.closest('.table-scroll') || table;
      tableContainer.parentNode.insertBefore(summary, tableContainer);
    }
    let heading = summary.querySelector('strong');
    if (!heading) {
      heading = document.createElement('strong');
      summary.appendChild(heading);
    }
    let detail = summary.querySelector('span');
    if (!detail) {
      detail = document.createElement('span');
      summary.appendChild(detail);
    }
    heading.textContent = '공고서(변환 PDF) 확인 현황: ' +
      verifiedRows.size + '/' + noticeNumbers.size + '건 완료';
    detail.textContent = '미확인 ' + (noticeNumbers.size - verifiedRows.size) +
      '건은 참가자격을 아직 검토하지 않았습니다. 각 공고의 “보기”에서 PDF를 확인하고, 실제 검토 기록이 등록된 경우에만 완료로 표시합니다.';
  }

  function classifyWork(title, license) {
    const noticeText = normalize(title + license);
    return WORK_GROUPS.find(function (group) {
      return group.notice.some(function (term) {
        return noticeText.includes(normalize(term));
      });
    }) || null;
  }

  function getHistory() {
    if (!historyPromise) {
      historyPromise = fetch(HISTORY_URL, { cache: 'no-cache' })
        .then(function (response) {
          if (!response.ok) throw new Error('개찰 이력 파일을 가져오지 못했습니다. (' + response.status + ')');
          return response.json();
        })
        .then(function (items) {
          if (!Array.isArray(items)) throw new Error('개찰 이력 데이터 형식이 올바르지 않습니다.');
          return items;
        })
        .catch(function (error) {
          historyPromise = null;
          throw error;
        });
    }
    return historyPromise;
  }

  function selectHistory(allHistory, notice) {
    const group = classifyWork(notice.title, notice.license);
    const matches = allHistory.filter(function (item) {
      // 용역과 물품은 한 범주로 분석
      const kindGroup = function (k) { return k === '용역' || k === '물품' ? '용역·물품' : k; };
      if (kindGroup(String(item['구분'] || '')) !== kindGroup(notice.type) || !parseNumber(item['사정율'])) return false;
      // 같은 발주처(수요기관)의 개찰 이력만 사용
      if (!normalize(notice.institution) || normalize(item['수요기관']) !== normalize(notice.institution)) return false;
      if (!group) return true;
      const openingText = normalize(item['공고명']);
      return group.history.some(function (term) {
        return openingText.includes(normalize(term));
      });
    }).map(function (item) {
      return {
        date: String(item['개찰일시'] || ''),
        type: String(item['구분'] || ''),
        bidNo: String(item['공고번호'] || ''),
        title: String(item['공고명'] || ''),
        institution: String(item['수요기관'] || ''),
        base: parseNumber(item['기초금액']),
        estimated: parseNumber(item['개찰예정가격']),
        rate: parseNumber(item['사정율'])
      };
    }).filter(function (item) {
      return item.date && item.rate !== null;
    }).sort(function (left, right) {
      return left.date.localeCompare(right.date);
    });
    let sum = 0;
    matches.forEach(function (item, index) {
      sum += item.rate;
      if (index >= 5) sum -= matches[index - 5].rate;
      item.movingAverage = index >= 4 ? sum / 5 : null;
    });
    return { group: group ? group.name : '동일 구분 전체', items: matches };
  }

  function xmlEscape(value) {
    return String(value === null || value === undefined ? '' : value)
      .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&apos;');
  }

  function columnName(index) {
    let name = '';
    while (index > 0) {
      const remainder = (index - 1) % 26;
      name = String.fromCharCode(65 + remainder) + name;
      index = Math.floor((index - 1) / 26);
    }
    return name;
  }

  function cellXml(reference, value, style) {
    const styleAttribute = style ? ' s="' + style + '"' : '';
    if (typeof value === 'number' && Number.isFinite(value)) {
      return '<c r="' + reference + '"' + styleAttribute + '><v>' + value + '</v></c>';
    }
    if (value === null || value === undefined || value === '') {
      return '<c r="' + reference + '"' + styleAttribute + '/>';
    }
    return '<c r="' + reference + '" t="inlineStr"' + styleAttribute + '><is><t xml:space="preserve">' +
      xmlEscape(value) + '</t></is></c>';
  }

  function sheetXml(rows, columnStyles, drawing, columnWidths) {
    const sheetRows = rows.map(function (row, rowIndex) {
      const cells = row.map(function (value, columnIndex) {
        const style = rowIndex === 0 ? 1 : (columnStyles[columnIndex] || 0);
        return cellXml(columnName(columnIndex + 1) + (rowIndex + 1), value, style);
      }).join('');
      return '<row r="' + (rowIndex + 1) + '">' + cells + '</row>';
    }).join('');
    const drawingTag = drawing ? '<drawing r:id="rId1"/>' : '';
    const columns = columnWidths
      ? '<cols>' + columnWidths.map(function (width, index) {
        return '<col min="' + (index + 1) + '" max="' + (index + 1) + '" width="' + width + '" customWidth="1"/>';
      }).join('') + '</cols>'
      : '';
    return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">' +
      '<sheetViews><sheetView workbookViewId="0"/></sheetViews><sheetFormatPr defaultRowHeight="18"/>' +
      columns + '<sheetData>' + sheetRows + '</sheetData>' + drawingTag + '</worksheet>';
  }

  function chartSeries(name, column, index, dates, values, color, trendline) {
    const endRow = dates.length + 1;
    const cache = values.map(function (value, pointIndex) {
      if (value === null || value === undefined || !Number.isFinite(value)) return '';
      return '<c:pt idx="' + pointIndex + '"><c:v>' + value + '</c:v></c:pt>';
    }).join('');
    const linearTrend = trendline
      ? '<c:trendline><c:name val="선형 추세선"/><c:spPr><a:ln w="25400"><a:solidFill><a:srgbClr val="F59E0B"/></a:solidFill><a:prstDash val="dash"/></a:ln></c:spPr><c:trendlineType val="linear"/><c:dispRSqr val="0"/><c:dispEq val="0"/></c:trendline>'
      : '';
    const categories = dates.map(function (date, pointIndex) {
      return '<c:pt idx="' + pointIndex + '"><c:v>' + xmlEscape(date) + '</c:v></c:pt>';
    }).join('');
    return '<c:ser><c:idx val="' + index + '"/><c:order val="' + index + '"/>' +
      '<c:tx><c:v>' + xmlEscape(name) + '</c:v></c:tx>' +
      '<c:spPr><a:ln w="28575"><a:solidFill><a:srgbClr val="' + color + '"/></a:solidFill></a:ln></c:spPr>' +
      '<c:marker><c:symbol val="' + (index === 0 ? 'circle' : 'none') + '"/><c:size val="5"/></c:marker>' +
      linearTrend +
      '<c:cat><c:strRef><c:f>\'개찰추이\'!$A$2:$A$' + endRow + '</c:f><c:strCache><c:ptCount val="' + dates.length + '"/>' + categories + '</c:strCache></c:strRef></c:cat>' +
      '<c:val><c:numRef><c:f>\'개찰추이\'!$' + column + '$2:$' + column + '$' + endRow + '</c:f><c:numCache><c:formatCode>0.0000</c:formatCode><c:ptCount val="' + dates.length + '"/>' + cache + '</c:numCache></c:numRef></c:val>' +
      '</c:ser>';
  }

  function chartXml(items) {
    const dates = items.map(function (item) { return item.date; });
    const rates = items.map(function (item) { return item.rate; });
    const movingAverages = items.map(function (item) { return item.movingAverage; });
    const categoryAxisId = '1048576';
    const valueAxisId = '1048577';
    return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">' +
      '<c:lang val="ko-KR"/><c:chart><c:title><c:tx><c:rich><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr/></a:pPr><a:r><a:rPr lang="ko-KR" sz="1400"/><a:t>개찰 사정율 추세와 5건 이동평균</a:t></a:r><a:endParaRPr lang="ko-KR"/></a:p></c:rich></c:tx><c:overlay val="0"/></c:title>' +
      '<c:plotArea><c:layout/><c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>' +
      chartSeries('실제 사정율 (%)', 'H', 0, dates, rates, '2563EB', true) +
      chartSeries('5건 이동평균 (%)', 'I', 1, dates, movingAverages, '16A34A', false) +
      '<c:axId val="' + categoryAxisId + '"/><c:axId val="' + valueAxisId + '"/></c:lineChart>' +
      '<c:catAx><c:axId val="' + categoryAxisId + '"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:axPos val="b"/><c:tickLblPos val="nextTo"/><c:crossAx val="' + valueAxisId + '"/><c:crosses val="autoZero"/><c:auto val="1"/><c:lblAlgn val="ctr"/><c:lblOffset val="100"/></c:catAx>' +
      '<c:valAx><c:axId val="' + valueAxisId + '"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:axPos val="l"/><c:majorGridlines/><c:numFmt formatCode="0.0000" sourceLinked="0"/><c:tickLblPos val="nextTo"/><c:crossAx val="' + categoryAxisId + '"/><c:crosses val="autoZero"/><c:crossBetween val="between"/></c:valAx>' +
      '</c:plotArea><c:legend><c:legendPos val="b"/><c:layout/></c:legend><c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/><c:showDLblsOverMax val="0"/></c:chart><c:printSettings><c:headerFooter/><c:pageMargins b="0.75" l="0.7" r="0.7" t="0.75" header="0.3" footer="0.3"/><c:pageSetup/></c:printSettings></c:chartSpace>';
  }

  function drawingXml(firstRow) {
    const lastRow = firstRow + 18;
    return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">' +
      '<xdr:twoCellAnchor><xdr:from><xdr:col>0</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>' + firstRow + '</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>' +
      '<xdr:to><xdr:col>12</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>' + lastRow + '</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>' +
      '<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="2" name="개찰 추세 차트"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr>' +
      '<xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart"><c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="rId1"/></a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:twoCellAnchor></xdr:wsDr>';
  }

  function stylesXml() {
    return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">' +
      '<numFmts count="2"><numFmt numFmtId="164" formatCode="#,##0"/><numFmt numFmtId="165" formatCode="0.0000"/></numFmts>' +
      '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts>' +
      '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF1E3A5F"/><bgColor indexed="64"/></patternFill></fill></fills>' +
      '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>' +
      '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>' +
      '<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/><xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/><xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>' +
      '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>';
  }

  function buildWorkbook(notice, selected, sourceText) {
    const items = selected.items;
    const dateRange = items.length
      ? items[0].date + ' ~ ' + items[items.length - 1].date
      : '동일 발주처의 개찰 이력이 없습니다.';
    const summaryRows = [
      ['항목', '공고 분석값', '산출 근거'],
      ['공고번호', notice.bidNo, '나라장터 공고 식별자'],
      ['공고명', notice.title, ''],
      ['구분', notice.type, ''],
      ['수요기관', notice.institution, ''],
      ['업종제한', notice.license, ''],
      ['지역', notice.region, ''],
      ['기초금액 (원)', notice.base, '공고에 표시된 기초금액'],
      ['낙찰하한율 (%)', notice.lowerRate, '공고에 표시된 하한율'],
      ['A값 (원)', notice.aValue, '공고에 표시된 A값'],
      ['현재 추천 사정율 (%)', notice.recommendedRate, sourceText || '페이지 추천 기준 안내 참조'],
      ['현재 추천 투찰가 (원)', notice.recommendedAmount, '사이트의 참고 추천값이며 낙찰을 보장하지 않습니다.'],
      ['표본 선택 기준', selected.group, '수요기관이 같고 구분·공종 키워드가 맞는 개찰 이력만 선별'],
      ['개찰 표본 수', items.length, '사이트의 최근 개찰 이력 파일 중 선택한 표본'],
      ['분석 기간', dateRange, '개찰일 기준 최근 180일 보관 이력 범위'],
      ['이동평균', '5건 단순 이동평균', '현재 건과 직전 4건의 실제 사정율 평균. 첫 4개 표본은 공란.'],
      ['선형 추세선', '실제 사정율 시리즈에 추가', '과거 개찰 기록의 시각화이며 미래 낙찰률 예측이나 보장이 아닙니다.'],
      ['자료 기준', '최근 개찰 이력', '개찰일이 오래된 순서로 정렬. 동일 발주처의 과거 공고만 포함합니다.']
    ];
    const openingRows = [['개찰일시', '구분', '과거 공고번호', '과거 공고명', '수요기관', '기초금액 (원)', '개찰예정가격 (원)', '실제 사정율 (%)', '5건 이동평균 (%)']]
      .concat(items.map(function (item) {
        return [item.date, item.type, item.bidNo, item.title, item.institution, item.base, item.estimated, item.rate, item.movingAverage];
      }));
    const hasChart = items.length > 0;
    const sheet2Relationships = hasChart
      ? '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing" Target="../drawings/drawing1.xml"/></Relationships>'
      : '';
    const drawingRelationships = hasChart
      ? '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart" Target="../charts/chart1.xml"/></Relationships>'
      : '';
    const files = [
      ['[Content_Types].xml', '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>' +
        (hasChart ? '<Override PartName="/xl/drawings/drawing1.xml" ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/><Override PartName="/xl/charts/chart1.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/>' : '') + '</Types>'],
      ['_rels/.rels', '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'],
      ['xl/workbook.xml', '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><bookViews><workbookView/></bookViews><sheets><sheet name="추론요약" sheetId="1" r:id="rId1"/><sheet name="개찰추이" sheetId="2" r:id="rId2"/></sheets><calcPr calcId="191029"/></workbook>'],
      ['xl/_rels/workbook.xml.rels', '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/><Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>'],
      ['xl/styles.xml', stylesXml()],
      ['xl/worksheets/sheet1.xml', sheetXml(summaryRows, [0, 0, 0], false, [28, 48, 80])],
      ['xl/worksheets/sheet2.xml', sheetXml(openingRows, [0, 0, 0, 0, 0, 2, 2, 3, 3], hasChart, [21, 12, 24, 52, 36, 19, 21, 21, 22])]
    ];
    if (hasChart) {
      files.push(
        ['xl/worksheets/_rels/sheet2.xml.rels', sheet2Relationships],
        ['xl/drawings/drawing1.xml', drawingXml(items.length + 3)],
        ['xl/drawings/_rels/drawing1.xml.rels', drawingRelationships],
        ['xl/charts/chart1.xml', chartXml(items)]
      );
    }
    return createZip(files);
  }

  function crc32(bytes) {
    let crc = -1;
    for (let index = 0; index < bytes.length; index += 1) {
      crc ^= bytes[index];
      for (let bit = 0; bit < 8; bit += 1) {
        crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
      }
    }
    return (crc ^ -1) >>> 0;
  }

  function write16(view, offset, value) {
    view.setUint16(offset, value, true);
  }

  function write32(view, offset, value) {
    view.setUint32(offset, value >>> 0, true);
  }

  function createZip(entries) {
    const encoder = new TextEncoder();
    const localParts = [];
    const centralParts = [];
    let offset = 0;
    entries.forEach(function (entry) {
      const name = encoder.encode(entry[0]);
      const data = encoder.encode(entry[1]);
      const crc = crc32(data);
      const localHeader = new Uint8Array(30 + name.length);
      const localView = new DataView(localHeader.buffer);
      write32(localView, 0, 0x04034b50);
      write16(localView, 4, 20);
      write16(localView, 6, 0x0800);
      write16(localView, 8, 0);
      write16(localView, 10, 0);
      write16(localView, 12, 0x0021);
      write32(localView, 14, crc);
      write32(localView, 18, data.length);
      write32(localView, 22, data.length);
      write16(localView, 26, name.length);
      write16(localView, 28, 0);
      localHeader.set(name, 30);
      localParts.push(localHeader, data);

      const centralHeader = new Uint8Array(46 + name.length);
      const centralView = new DataView(centralHeader.buffer);
      write32(centralView, 0, 0x02014b50);
      write16(centralView, 4, 20);
      write16(centralView, 6, 20);
      write16(centralView, 8, 0x0800);
      write16(centralView, 10, 0);
      write16(centralView, 12, 0);
      write16(centralView, 14, 0x0021);
      write32(centralView, 16, crc);
      write32(centralView, 20, data.length);
      write32(centralView, 24, data.length);
      write16(centralView, 28, name.length);
      write16(centralView, 30, 0);
      write16(centralView, 32, 0);
      write16(centralView, 34, 0);
      write16(centralView, 36, 0);
      write32(centralView, 38, 0);
      write32(centralView, 42, offset);
      centralHeader.set(name, 46);
      centralParts.push(centralHeader);
      offset += localHeader.length + data.length;
    });

    const centralSize = centralParts.reduce(function (total, part) { return total + part.length; }, 0);
    const end = new Uint8Array(22);
    const endView = new DataView(end.buffer);
    write32(endView, 0, 0x06054b50);
    write16(endView, 4, 0);
    write16(endView, 6, 0);
    write16(endView, 8, entries.length);
    write16(endView, 10, entries.length);
    write32(endView, 12, centralSize);
    write32(endView, 16, offset);
    write16(endView, 20, 0);
    return concatenate(localParts.concat(centralParts, [end]));
  }

  function concatenate(parts) {
    const length = parts.reduce(function (total, part) { return total + part.length; }, 0);
    const result = new Uint8Array(length);
    let offset = 0;
    parts.forEach(function (part) {
      result.set(part, offset);
      offset += part.length;
    });
    return result;
  }

  function readNotice(button) {
    const row = button.closest('tr');
    return {
      bidNo: button.dataset.bidNo || readCell(row, LABELS.bidNo),
      title: button.dataset.title || readCell(row, LABELS.title),
      type: button.dataset.type || readCell(row, LABELS.type),
      institution: button.dataset.institution || readCell(row, LABELS.institution),
      license: button.dataset.license || readCell(row, LABELS.license),
      region: button.dataset.region || readCell(row, LABELS.region),
      base: parseNumber(button.dataset.base || readCell(row, LABELS.base)),
      lowerRate: parseNumber(button.dataset.lowerRate || readCell(row, LABELS.lowerRate)),
      aValue: parseNumber(button.dataset.aValue || readCell(row, LABELS.aValue)),
      recommendedRate: parseNumber(button.dataset.recommendedRate || readCell(row, LABELS.recommendedRate)),
      recommendedAmount: parseNumber(button.dataset.recommendedAmount || readCell(row, LABELS.recommendedAmount)),
      deadline: button.dataset.deadline || readCell(row, LABELS.deadline)
    };
  }

  function getRecommendationSource(button) {
    if (button.dataset.recommendationSource) return button.dataset.recommendationSource;
    const update = document.querySelector('.site-update');
    return update ? update.textContent.replace(/\s+/g, ' ').trim() : '추천 산출 기준은 입찰 페이지의 산출 조건 안내를 참조하세요.';
  }

  function download(button) {
    const originalText = button.textContent;
    button.disabled = true;
    button.textContent = '생성중';
    const notice = readNotice(button);
    getHistory().then(function (history) {
      const selected = selectHistory(history, notice);
      const workbook = buildWorkbook(notice, selected, getRecommendationSource(button));
      const blob = new Blob([workbook], {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = (notice.bidNo || 'bid') + '_추론근거.xlsx';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    }).catch(function (error) {
      window.alert('추론근거 엑셀 생성에 실패했습니다: ' + error.message);
    }).finally(function () {
      button.disabled = false;
      button.textContent = originalText;
    });
  }

  function init() {
    ensureInferenceColumn();
    ensureNoticePdfReviewColumn();
    document.addEventListener('click', function (event) {
      const button = event.target.closest('.btn-inference');
      if (button) download(button);
    });
  }

  window.buildBidInferenceWorkbook = buildWorkbook;
  window.selectBidInferenceHistory = selectHistory;
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
}());
