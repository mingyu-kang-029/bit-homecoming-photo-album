"""사용법: .venv/bin/python pipeline/bit.py 단계
  faces   얼굴 찾기(중단해도 이어서)        tags    명찰 읽기·확대 판독·해석
  parse   명찰 해석만 다시(명단·규칙 수정 시)  people  사람별로 묶기
  review  검수 도구(127.0.0.1:8765)        site    웹사이트 파일 만들기
  all     faces부터 people까지"""
import sys
import faces, nametags, people, review, website

steps = {
    "faces": [faces.run],
    "tags": [nametags.read, nametags.parse, nametags.reread, nametags.parse],   # 확대 판독은 1차 해석에서 못 찾은 얼굴만 한다
    "parse": [nametags.parse],
    "people": [people.run],
    "review": [review.run],
    "site": [website.run],
}
steps["all"] = steps["faces"] + steps["tags"] + steps["people"]
if len(sys.argv) != 2 or sys.argv[1] not in steps:
    sys.exit(__doc__)
for step in steps[sys.argv[1]]:
    step()
