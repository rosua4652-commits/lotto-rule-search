#!/usr/bin/env python3
"""당첨번호 데이터 갱신: 공개 저장소 smok95/lotto(동행복권 발표값 정리)의 all.json을 받아
검증한 뒤 lotto/data.json 으로 저장한다. 새 회차가 없으면 아무것도 바꾸지 않는다.
종료코드 0 = 정상(변경 여부는 stdout 'changed'/'nochange'), 1 = 검증 실패."""
import json, os, sys, urllib.request, datetime as dt

SRC = "https://raw.githubusercontent.com/smok95/lotto/main/results/all.json"
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DST = os.path.join(ROOT, "lotto", "data.json")

def fetch(path=None):
    if path:
        return json.load(open(path, encoding="utf-8"))
    req = urllib.request.Request(SRC, headers={"User-Agent": "lotto-note-updater"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)

def convert(src):
    out = []
    for i, r in enumerate(src):
        no = r["draw_no"]; nums = sorted(r["numbers"]); b = r["bonus_no"]
        date = r["date"][:10]
        assert no == i + 1, f"회차 불연속 {no}"
        assert len(set(nums)) == 6 and all(1 <= n <= 45 for n in nums), f"번호 이상 {no}"
        assert 1 <= b <= 45 and b not in nums, f"보너스 이상 {no}"
        if i:
            gap = (dt.date.fromisoformat(date) - dt.date.fromisoformat(out[-1][1])).days
            assert gap == 7, f"추첨일 간격 이상 {no}: {gap}"
        divs = r["divisions"]; assert len(divs) == 5, f"등수 이상 {no}"
        div = [[d.get("prize"), d.get("winners", 0)] for d in divs]
        w1 = div[0][1]
        assert (w1 == 0) == (div[0][0] is None), f"1등 표기 이상 {no}"
        sales = int(r["total_sales_amount"]); assert sales > 0, f"판매액 이상 {no}"
        out.append([no, date, nums, b, div, sales, r.get("winners_combination") or {}])
    return out

def main():
    src = fetch(sys.argv[1] if len(sys.argv) > 1 else None)
    rows = convert(src)
    old = None
    if os.path.exists(DST):
        old = json.load(open(DST, encoding="utf-8"))["d"]
        # 이미 있는 회차는 값이 바뀌면 안 된다
        for a, b in zip(old, rows):
            assert a == b, f"기존 회차 값 변경 감지 {a[0]}"
        if len(rows) == len(old):
            print("nochange"); return
        assert len(rows) > len(old), "회차 수가 줄었음"
    json.dump({"src": SRC, "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "d": rows},
              open(DST, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("changed", rows[-1][0])

if __name__ == "__main__":
    try:
        main()
    except AssertionError as e:
        print("검증 실패:", e); sys.exit(1)
