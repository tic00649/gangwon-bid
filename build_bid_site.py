"""일주일치 공고 필터 + 최단마감 강조 + 셀 구분선 패치 (build_bid_site-v4.py)"""
import re
from datetime import datetime, timedelta

def within_one_week(dt_str, days=7):
    digits = re.sub(r'\D', '', str(dt_str or ''))
    try:
        if len(digits) >= 12:
            dt = datetime.strptime(digits[:12], '%Y%m%d%H%M')
        elif len(digits) >= 8:
            dt = datetime.strptime(digits[:8], '%Y%m%d').replace(hour=23, minute=59)
        else:
            return False
    except ValueError:
        return False
    return NOW <= dt <= (NOW + timedelta(days=days))

CSS_PATCH = """
table, th, td { border-collapse: collapse; }
.bid-table, .bid-table th, .bid-table td { border: 1px solid #94a3b8 !important; }
.bid-table th { border-bottom: 2px solid #0f172a !important; }
.soonest-row td { background: #fef2f2 !important; font-weight: 800 !important; color: #7f1d1d !important; }
.soonest-badge { display: inline-block; margin-left: 6px; padding: 2px 6px; border-radius: 4px; background: #dc2626; color: #fff; font-size: 12px; font-weight: 800; vertical-align: middle; }
"""
