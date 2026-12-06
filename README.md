# 줍줍 청약 일정 데이터

수도권(서울·경기·인천) 등 전국 아파트 무순위·잔여세대·임의공급·불법행위 재공급 청약 공고를 한국부동산원 청약홈 공개 화면에서 모아 `data/lots.json`으로 저장해요.

- 수집: `scripts/applyhome.py`(청약홈 목록·상세 클라이언트) + `scripts/build_lots.py`(앱 형식으로 변환). 접수가 끝난 지 14일 넘은 공고는 뺍니다.
- 실행: GitHub Actions `줍줍 공고 자동 갱신`, 하루 세 번(07:10, 12:10, 18:10 KST)
- 데이터 주소: `https://raw.githubusercontent.com/Cryptojjang/jupjup-data/main/data/lots.json`
- 앱: https://jupjup-today.pages.dev

공개된 공고를 정리한 데이터이며 청약을 권유하지 않아요. 신청 자격·일정·분양가는 청약홈 공고문이 기준이에요.