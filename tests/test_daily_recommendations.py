import unittest
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

import build_bid_site as site


class DailyRecommendationTests(unittest.TestCase):
    def test_previous_day_median_updates_rate_and_amount(self):
        history = [
            {'개찰일시': '2026-12-24 09:00:00', '구분': '공사', '사정율': 99.2},
            {'개찰일시': '2026-12-24 10:00:00', '구분': '공사', '사정율': 100.2},
            {'개찰일시': '2026-12-24 11:00:00', '구분': '용역', '사정율': 98.0},
            {'개찰일시': '2026-12-25 09:00:00', '구분': '공사', '사정율': 110.0},
        ]
        today = pd.DataFrame([{
            '공고번호': 'TEST-1',
            '구분': '공사',
            '기초금액': 100_000_000,
            '하한율': 88,
            'A값': 1_000_000,
        }])

        recommendations, info = site.build_daily_recommendations(
            today, {}, history, date(2026, 12, 25)
        )

        self.assertEqual(recommendations['TEST-1']['rate'], 99.7)
        self.assertEqual(recommendations['TEST-1']['amount'], 87_856_000)
        self.assertEqual(info['yesterday_count'], 3)
        self.assertEqual(info['by_type']['공사']['source'], '전일 12-24 2건')

    def test_existing_rate_is_used_when_opening_history_is_empty(self):
        today = pd.DataFrame([{
            '공고번호': 'TEST-2',
            '구분': '공사',
            '기초금액': 10_000_000,
            '하한율': 88,
            'A값': 0,
        }])

        recommendations, info = site.build_daily_recommendations(
            today, {'TEST-2': {'rate': 100.0, 'amount': 0}}, [], date(2026, 12, 25)
        )

        self.assertEqual(recommendations['TEST-2'], {'rate': 100.0, 'amount': 8_800_000})
        self.assertEqual(info['latest_history_date'], None)

    def test_fetches_previous_day_actual_estimated_price_ratio(self):
        def fake_call_api(url, params, max_pages=10):
            if url.endswith('getOpengResultListInfoCnstwk'):
                self.assertEqual(params['inqryDiv'], '3')
                self.assertEqual(params['inqryBgnDt'], '202612240000')
                self.assertEqual(params['inqryEndDt'], '202612242359')
                return [{
                    'bidNtceNo': 'TEST-3',
                    'bidNtceOrd': '000',
                    'bidNtceNm': '기계설비공사 시험',
                    'opengDt': '2026-12-24 09:30:00',
                    'progrsDivCdNm': '개찰완료',
                    'dminsttNm': '영월군',
                }]
            if url.endswith('getOpengResultListInfoCnstwkPreparPcDetail'):
                self.assertEqual(params['inqryDiv'], '2')
                self.assertEqual(params['bidNtceNo'], 'TEST-3')
                self.assertEqual(params['bidNtceOrd'], '000')
                return [{
                    'bidNtceNo': 'TEST-3',
                    'bidNtceOrd': '000',
                    'opengDt': '2026-12-24 09:30:00',
                    'bssamt': '100,000,000',
                    'presmptPrce': '100,100,000',
                }]
            return []

        with patch.object(site, 'call_api', side_effect=fake_call_api):
            openings = site.fetch_yesterday_openings(date(2026, 12, 24))

        self.assertEqual(len(openings), 1)
        self.assertEqual(openings[0]['사정율'], 100.1)
        self.assertEqual(openings[0]['기초금액'], 100_000_000)
        self.assertEqual(openings[0]['개찰예정가격'], 100_100_000)

    def test_build_html_includes_last_update_banner(self):
        page = site.build_html(
            pd.DataFrame(),
            {},
            [],
            {'as_of_date': '2026-12-24', 'by_type': {}},
            datetime(2026, 12, 25, 7, 0),
        )

        self.assertIn('마지막 업데이트: 2026-12-25 07:00 KST', page)
        self.assertIn('추천금액은 하한율과 A값을 반영한 참고치', page)
        self.assertLess(page.index('오늘의 입찰공고'), page.index('최근 개찰 결과'))
        self.assertIn('table-scroll bid-list-scroll', page)
        self.assertIn('.bid-table{width:100%;min-width:1200px;table-layout:fixed;', page)
        self.assertIn('position:sticky;top:0', page)
        self.assertIn('.bid-list-scroll{max-height:none}', page)
        self.assertIn('.bid-table{table-layout:auto;min-width:0}', page)
        self.assertIn('recommendation-method" open', page)
        self.assertIn('예정가격 추정액 = 기초금액 × 추천 사정율 ÷ 100', page)
        self.assertIn('하한율 ÷ 100', page)
        self.assertIn('추천율 보정은 실제 추천과 1순위 결과가 충분히 쌓인 뒤 검증합니다', page)
        self.assertIn('공고서(변환 PDF) 확인 현황: 0/0건 완료', page)
        self.assertIn('<script src="excel_export.js" defer></script>', page)

    def test_bid_row_has_inference_download_next_to_notice_link(self):
        bid = pd.DataFrame([{
            '구분': '공사',
            '공고번호': 'TEST-EXCEL',
            '공고명': '기계설비공사 분석 시험',
            '수요기관': '영월군',
            '업종제한': '기계설비공사업',
            '지역': '강원특별자치도',
            '기초금액': 10_000_000,
            '하한율': 88.0,
            'A값': 100_000,
            '마감일시': '2026-12-30 10:00:00',
            'URL': 'https://example.test/bid',
        }])
        table = site.render_today_table(
            bid,
            {'TEST-EXCEL': {'rate': 99.5, 'amount': 8_771_000}},
            {'공사': {'source': '최근 30일 공사 6건', 'count': 6}},
        )

        self.assertLess(table.index('<th>링크</th>'), table.index('<th>추론근거</th>'))
        self.assertLess(table.index('<th>추론근거</th>'), table.index('<th>공고서 확인</th>'))
        self.assertLess(table.index('<th>공고서 확인</th>'), table.index('<th>적격심사</th>'))
        self.assertIn('class="btn-inference"', table)
        self.assertIn('notice-pdf-pending', table)
        self.assertIn('data-bid-no="TEST-EXCEL"', table)
        self.assertIn('data-recommended-rate="99.5000"', table)
        self.assertIn('data-recommendation-source="최근 30일 공사 6건"', table)

    def test_notice_pdf_summary_counts_only_explicitly_verified_documents(self):
        bid_numbers = pd.DataFrame({
            '공고번호': [site.SEOUL_JV_NOTICE_ID, 'PENDING-1', 'PENDING-1'],
        })

        summary = site.render_notice_pdf_summary(bid_numbers)

        self.assertIn('1/2건 완료', summary)
        self.assertIn('미확인 1건', summary)
        self.assertIn('참가자격을 아직 검토하지 않았습니다', summary)

    def test_verified_notice_row_is_marked_complete(self):
        bid = pd.DataFrame([{
            '구분': '공사',
            '공고번호': site.SEOUL_JV_NOTICE_ID,
            '공고명': '서남센터 건조시설(대기배출시설) 개선 사업 배관 공사',
            '수요기관': '서울물재생시설공단',
            '업종제한': '기계설비ㆍ가스공사업/6202',
            '지역': '확인필요',
            '기초금액': 1_155_764_000,
            '하한율': 88.75,
            'A값': 0,
            '마감일시': '2026-12-28 10:00:00',
            'URL': 'https://example.test/verified',
        }])

        table = site.render_today_table(bid)

        self.assertIn('notice-pdf-verified">PDF 확인완료</span>', table)
        self.assertIn('서울 업체 지분 49% 이상', table)

    def test_static_page_loads_the_inference_exporter(self):
        page = Path(site.__file__).with_name('index.html').read_text(encoding='utf-8')

        self.assertIn('<script src="excel_export.js" defer></script>', page)
        self.assertIn('.btn-inference', page)
        self.assertIn('.notice-pdf-pending', page)
        self.assertIn('변환 PDF 확인 전까지 미확인', page)

    def test_update_banner_shows_korean_timestamp_and_data_basis(self):
        banner = site.render_update_banner(
            {
                'as_of_date': '2026-12-24',
                'yesterday_count': 2,
                'by_type': {'공사': {'source': '전일 12-24 2건'}},
            },
            datetime(2026, 12, 25, 7, 0),
            ('공사',),
        )

        self.assertIn('마지막 업데이트: 2026-12-25 07:00 KST', banner)
        self.assertIn('전일(2026-12-24) 개찰 예정가격 자료 2건 반영', banner)
        self.assertIn('공사: 전일 12-24 2건', banner)

    def test_opening_history_is_saved_compactly_without_losing_records(self):
        history = [
            {'공고번호': 'R26TEST', '개찰일시': '2026-12-24 10:00:00', '사정율': 99.1234},
            {'공고명': '문자열 내부 공백은 유지합니다'},
        ]
        expected = '[\n' + ',\n'.join(
            site.json.dumps(item, ensure_ascii=False, separators=(',', ':'))
            for item in history
        ) + '\n]\n'

        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / 'openings_history.json'
            site.save_openings_history(history, output)

            self.assertEqual(output.read_text(encoding='utf-8'), expected)
            self.assertEqual(site.load_openings_history(output), history)


if __name__ == '__main__':
    unittest.main()
