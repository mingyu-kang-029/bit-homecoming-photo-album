"""명찰 해석 규칙 자체 점검. 실행: .venv/bin/python tests/test_nametags.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
from nametags import fix_with_roster, is_table_card, norm_cohort, owner_filter, parse_lines, tag_fit

ROSTER = [("12기", "홍길영"), ("12기", "홍길령"), ("30기", "최가람"), ("PEB", "정하늘")]
line = lambda text, x=0.1, y=0.1, w=0.3, h=0.08, conf=0.9: {"text": text, "x": x, "y": y, "w": w, "h": h, "conf": conf}

# 기수 오독(O→0, l→1) 교정
assert norm_cohort("l2") == "12기" and norm_cohort("O") == "0기" and norm_cohort("99") is None
# 한 글자 차이 이름이 많다: '홍길녕'은 홍길영·홍길령 둘 다와 자모 하나 차이라 고르지 않는다
assert fix_with_roster("12기", "홍길녕", ROSTER) is None
assert fix_with_roster("12기", "홍길염", ROSTER) == ("12기", "홍길영")
assert fix_with_roster("12기", "홍길영", ROSTER) == ("12기", "홍길영")
# 잘린 이름도 같은 기수에 하나뿐이면 복원
assert fix_with_roster("30기", "가람", ROSTER) == ("30기", "최가람")
# 이름이 정확하면 기수 오독보다 이름을 믿는다
assert fix_with_roster("31기", "최가람", ROSTER) == ("30기", "최가람")

# 한 줄 명찰과 두 줄 명찰
assert parse_lines([line("30기 최가람")], ROSTER)[:2] == ("30기", "최가람")
assert parse_lines([line("30기", y=0.1), line("최가람", y=0.25)], ROSTER)[:2] == ("30기", "최가람")
assert parse_lines([line("PEB 정하늘")], ROSTER)[:2] == ("PEB", "정하늘")
assert parse_lines([line("감사합니다")], ROSTER) is None

# 탁상 카드(가운데 정렬)는 거르고, 명찰(왼쪽 정렬)은 남긴다
assert is_table_card([line("30기", x=0.40, w=0.10, y=0.1), line("최가람", x=0.30, w=0.30, y=0.2)])
assert not is_table_card([line("30기", x=0.10, w=0.10, y=0.1), line("최가람", x=0.10, w=0.30, y=0.2)])

# 명찰은 얼굴 바로 아래 글자만. 너무 멀리 아래(탁상 위)면 그 사람 것이 아니다
face = {"x1": 0.40, "y1": 0.20, "x2": 0.50, "y2": 0.35}
assert tag_fit(0.45, 0.35 + 0.15 * 1.1, 0.015, face, 1000, 1000) is not None
assert tag_fit(0.45, 0.35 + 0.15 * 2.5, 0.015, face, 1000, 1000) is None
# 두 사람 사이에서 애매한 글자는 어느 쪽에도 붙이지 않는다
left, right = {"x1": 0.30, "y1": 0.20, "x2": 0.40, "y2": 0.35}, {"x1": 0.40, "y1": 0.20, "x2": 0.50, "y2": 0.35}
mid = {"text": "30기 최가람", "x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "conf": 0.9}
roi = (0.395 - 0.005, 0.51 - 0.0075, 0.01, 0.015)       # 두 얼굴 정확히 가운데
assert owner_filter([mid], roi, left, [right], 1000, 1000) == []
roi = (0.35 - 0.005, 0.51 - 0.0075, 0.01, 0.015)        # 왼쪽 사람 바로 아래
assert owner_filter([mid], roi, left, [right], 1000, 1000) == [mid]
print("명찰 규칙 점검 통과")
