# 로또 규칙 무한 탐색

https://lottonote.kro.kr/lab/ 페이지의 계산을 돌리는 저장소입니다.

- `tools/lotto/search.py`: 번호마다 지표 26개(같은 추첨기 빈도 포함)를 만들고, 그중 2~6개와 가중치를 무작위로 골라 규칙을 만들어 1회부터 백테스트합니다.
- 순위는 101~700회(조정 구간) 성적으로만 매기고, 701회~최신(검증 구간) 성적은 기록만 합니다.
- 실전 기록: 토요일 20:00 판매 마감 때의 1위 번호를 고정해 두고 추첨 뒤 채점합니다.
- `.github/workflows/search.yml`: 매시간 병렬 3개 x 45분. 결과는 `lotto/search.json`.
- 당첨번호 출처: github.com/smok95/lotto (동행복권 발표값 정리).

과거 번호로 다음 번호를 맞힐 수 있다는 근거는 아직 없습니다. 이 저장소는 그걸 확인하는 실험입니다.
- 추첨기(호기) 자료 `lotto/machine.json`: github.com/joodevapp/lottoScan-data(262~1245회) + lottotapa.com(1205~1254회, 겹치는 41회 일치 확인).
