# 미국주식 타점 스캐너 (GitHub Actions + GitHub Pages)

S&P 500 및 Nasdaq Global Select Market 전체 종목을 대상으로 **일봉 EMA 200 + LazyBear 스퀴즈 모멘텀(SQZMOM_LB) + Supertrend(10, 3) + ATR(14) 손절** 전략을 매일 자동 스캔하고, 3단 인터랙티브 차트로 보여주는 무료 웹 대시보드입니다.

## 포함된 파일
- `fetch_data.py`: Yahoo Finance(`yfinance`)로 전 종목 일봉을 수집해 지표와 전략 타점을 계산하고 `data/` 폴더에 저장
- `.github/workflows/update_stocks.yml`: 매일 미국 장 마감 후(한국시간 화~토 오전 7시) 자동 실행되는 GitHub Actions 설정
- `index.html`: GitHub Pages에 표시되는 인터랙티브 웹 스캐너 및 3단 동기화 차트

## 5분 배포 방법
1. **GitHub 저장소 생성**: [github.com](https://github.com)에서 새 저장소(`Public`)를 만듭니다.
2. **파일 업로드**: 압축을 푼 뒤 `fetch_data.py`, `index.html`, `.github` 폴더(내부 `workflows/update_stocks.yml` 포함)를 저장소에 그대로 업로드(Push 또는 Upload files)합니다.
   - 주의: 윈도우/맥 탐색기에서 `.github` 숨김 폴더가 안 보일 수 있으니, 웹에서 업로드할 때 **숨김 파일 표시**를 켜거나 저장소에서 `Add file → Create new file`로 `.github/workflows/update_stocks.yml`을 직접 생성해도 됩니다.
3. **Actions 쓰기 권한 설정**:
   - 저장소 상단 `Settings` → 좌측 `Actions` → `General` → 맨 아래 **Workflow permissions**에서 `Read and write permissions` 선택 후 `Save`
4. **최초 1회 수동 실행**:
   - 저장소 상단 `Actions` 탭 → `Update US Stock Scanner Data` → 우측 `Run workflow` 클릭 (약 2~4분 소요)
5. **GitHub Pages 활성화**:
   - 저장소 상단 `Settings` → 좌측 `Pages` → Branch를 `main`, 폴더를 `/(root)`로 선택 후 `Save`
   - 1~2분 후 표시되는 `https://내아이디.github.io/저장소이름/` 주소로 접속하면 됩니다.
