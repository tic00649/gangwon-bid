"""
gangwon-bid 수요기관 정규화 및 사정율 추론 보정 모듈 (agency_inference_fix.py)

주요 기능:
1. normalize_agency_name(): 수요기관(동일기관) 명칭의 구/신 행정구역·법인 접두사·공백을 제거해 매칭 키 통일
2. infer_assessment_rate(): 동일기관 표본 수가 최소 기준(N_min=5) 미만일 때 최근 90일 공종 평균과 가중평균/폴백 적용
3. calculate_recommended_bid(): 기초금액 0원 파싱 오류를 감지하고 추천 투찰가를 계산
"""

from __future__ import annotations

import re
from typing import Iterable, Mapping, Any, Tuple


DEFAULT_MIN_SAMPLES = 5

# 공종별 최근 90일(또는 전체) 기본 평균 사정율 (2026-12-27 기준)
DEFAULT_CATEGORY_AVG_RATES = {
    "공사": 0.998669,  # 최근 90일 공사 674건
    "용역": 0.998525,  # 최근 90일 용역 123건
    "물품": 0.999622,  # 최근 90일 물품 68건
    "국방": 0.998768,  # 전체 이력 866건
}


def normalize_agency_name(name: str | None) -> str:
    """수요기관(동일기관) 매칭용 정규화 키를 반환합니다.

    예시:
        "강원특별자치도교육청 강원특별자치도홍천교육지원청" -> "홍천교육지원청"
        "강원도교육청 강원도홍천교육지원청" -> "홍천교육지원청"
        "(주)강원랜드" -> "강원랜드"
    """
    if not name:
        return ""
    s = str(name).strip()
    # 법인 표기 제거
    s = re.sub(r"\(주\)|주식회사|\(재\)|재단법인|\(사\)|사단법인", "", s)
    # 광역 교육청 / 행정구역 구·신 명칭 제거
    s = re.sub(r"강원특별자치도교육청|강원도교육청", "", s)
    s = re.sub(r"강원특별자치도|강원도", "", s)
    # 공백 및 특수기호 정리
    s = re.sub(r"[\s·ㆍ_\-]+", "", s)
    return s


def infer_assessment_rate(
    agency_name: str,
    category: str,
    history_records: Iterable[Mapping[str, Any]],
    min_samples: int = DEFAULT_MIN_SAMPLES,
    category_avg_rates: Mapping[str, float] | None = None,
) -> Tuple[float, str, int]:
    """수요기관 정규화 매칭 및 최소 표본 가중평균을 적용해 추천 사정율을 산출합니다.

    Args:
        agency_name: 공고의 수요기관명
        category: 공종 구분 ("공사", "용역", "물품", "국방")
        history_records: 과거 개찰 이력 목록 (각 항목은 agency, category, rate 키를 포함)
        min_samples: 동일기관 이력을 그대로 신뢰할 최소 표본 건수 (기본 5건)
        category_avg_rates: 공종별 평균 사정율 딕셔너리

    Returns:
        (추천_사정율, 추론_근거_문구, 동일기관_매칭_건수)
    """
    avg_map = category_avg_rates or DEFAULT_CATEGORY_AVG_RATES
    fallback_rate = float(avg_map.get(category, DEFAULT_CATEGORY_AVG_RATES["공사"]))

    target_key = normalize_agency_name(agency_name)
    matched_rates = []
    for rec in history_records:
        rec_key = normalize_agency_name(rec.get("agency", ""))
        rec_cat = rec.get("category", "")
        rec_rate = rec.get("rate")
        if rec_key == target_key and rec_cat == category and isinstance(rec_rate, (int, float)):
            matched_rates.append(float(rec_rate))

    n = len(matched_rates)
    if n == 0:
        return fallback_rate, f"최근90일 {category} 평균 대체 (동일기관 0건)", 0

    agency_avg = sum(matched_rates) / n
    if n >= min_samples:
        return agency_avg, f"동일기관 {n}건 ({target_key})", n

    # 표본이 min_samples 미만이면 공종 평균과 가중평균(블렌딩) 적용
    blended_rate = (agency_avg * n + fallback_rate * (min_samples - n)) / min_samples
    basis = f"동일기관 {n}건 + {category} 평균 가중보정 ({target_key})"
    return blended_rate, basis, n


def calculate_recommended_bid(
    base_amount: float,
    lower_limit_rate: float,
    a_value: float,
    assessment_rate: float,
) -> Tuple[int, str]:
    """기초금액·하한율·A값·추천 사정율로 추천 투찰가를 계산합니다.

    기초금액이 0원 이하이면 파싱 오류로 간주해 수동 확인 상태를 반환합니다.
    """
    if not base_amount or base_amount <= 0:
        return 0, "오류(기초금액 0원 · 원문 확인 필요)"
    if lower_limit_rate <= 0.01:
        return 0, "오류(하한율 이상 · 원문 확인 필요)"

    bid_price = round((base_amount - a_value) * assessment_rate * lower_limit_rate + a_value)
    return int(bid_price), "정상"


if __name__ == "__main__":
    # 동작 확인용 샘플 테스트
    sample_history = [
        {"agency": "강원도교육청 강원도홍천교육지원청", "category": "공사", "rate": 0.987623},
        {"agency": "강원특별자치도 횡성군", "category": "공사", "rate": 1.000161},
    ]

    rate, basis, cnt = infer_assessment_rate(
        "강원특별자치도교육청 강원특별자치도홍천교육지원청",
        "공사",
        sample_history,
    )
    bid, status = calculate_recommended_bid(1677291000, 0.8875, 105849626, rate)
    print(f"[홍천교육지원청] 매칭={cnt}건 | 추천사정율={rate:.4%} | 추천가={bid:,}원 | 근거={basis} | 상태={status}")

    rate2, basis2, cnt2 = infer_assessment_rate("한림대학교", "공사", sample_history)
    bid2, status2 = calculate_recommended_bid(0, 0.001, 0, rate2)
    print(f"[한림대학교] 매칭={cnt2}건 | 추천사정율={rate2:.4%} | 추천가={bid2:,}원 | 근거={basis2} | 상태={status2}")
