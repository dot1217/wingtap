# 🪂 WingTap (윙탭) — 무료 AI 컴퓨터 조종사

> **0원 무료** AI 컴퓨터 조종사 앱이에요.
> 말하거나 글씨로 시키면 → AI가 화면을 보고 → **초록/하늘색 동그라미 + 말풍선**으로 어디를 누를지 알려 주고 → 직접 마우스·키보드로 클릭·입력까지 해 줘요.

- 💰 **비용 0원**: 신용카드 없이 발급하는 **무료 Gemini API 키**(`AIza…` / `AQ.…`) 또는 **무료 Groq API 키**(`gsk_…`)를 쓰거나, 키 없이 **오프라인 매크로 모드**로도 쓸 수 있어요.
- ⚡ **Groq 자동 지원**: 키가 `gsk_…` 로 시작하면 자동으로 Groq(`api.groq.com/openai/v1/chat/completions`, `Authorization: Bearer`)을 사용해요 — 화면 분석 `qwen/qwen3.8-27b`, 텍스트 `openai/gpt-oss-120b`.
- ✨ **Gemini 최신 모델**: 기본 모델은 `gemini-3.8-flash` — 2026년 12월 현역 안정 모델 `gemini-3.8-flash` → `gemini-3.6-flash` → `gemini-3.5-flash-lite` 순으로 자동 폴백하고, `~/.wingtap/config.json`에 남은 구모델(`gemini-2.5-flash`·`gemini-2.0-flash` 등)은 실행 시 자동으로 `gemini-3.8-flash`로 바뀌어요.
- 🖥️ **Windows 10/11(부트캠프 포함) + macOS** 지원
- 🎨 화면 위 투명 오버레이에 **동그라미 + 말풍선 주석** ("여기를 누를게요!") + **AI 전용 커서**(빛나는 화살표 + 클릭 리플)
- 🛑 안전장치: `Esc` 3번 연타 · `■ 중지` 버튼 · 마우스를 화면 모서리로 이동(`FAILSAFE`) · 민감한 동작 전 3초 카운트다운

👉 브라우저에서 바로 체험하는 라이브 데모: **https://dot1217.github.io/wingtap/**

---

## ⚡ 윈도우 바로 실행 — `WingTap.exe`

Python을 따로 설치하지 않아도 되는 실행 파일이에요. 아래 링크를 누르면 **최신 `WingTap.exe`** 가 바로 받아져요.

- ⬇️ **WingTap.exe 바로 받기**: <https://github.com/dot1217/wingtap/releases/latest/download/WingTap.exe>
- 처음 실행 때 Windows Defender(SmartScreen) 경고가 뜨면 **추가 정보 → 실행**을 누르면 돼요.
- 새 버전은 소스가 올라올 때마다 **GitHub Actions**(`.github/workflows/build-exe.yml`)가 자동으로 빌드해 Release에 올려요.

---

## 📦 파일 구성

| 파일 | 설명 |
|---|---|
| `wingtap.py` | 앱 본체 (Python + tkinter) — Muse 스타일 사이드바·3탭, 연속 명령(멀티스텝), 로컬 기억(`~/.wingtap/memory.json`), AI 커서 오버레이 |
| `run_windows.bat` | 윈도우에서 **더블클릭**하면 가상환경·패키지 설치 후 실행 |
| `requirements.txt` | 필요한 파이썬 패키지 목록 |
| `index.html` | GitHub Pages 웹 시뮬레이터 + 다운로드 허브 |
| `README.md` | 지금 보고 있는 설명서 |
| `.github/workflows/build-exe.yml` | GitHub Actions — `WingTap.exe` 자동 빌드·Release |
| `tests/test_wingtap.py` | 단위 테스트 (`python -m unittest discover -s tests`) |

한 번에 받기 (ZIP): https://github.com/dot1217/wingtap/archive/refs/heads/main.zip

---

## 🪟 윈도우에서 실행하기 (가장 쉬워요)

1. **Python 설치** (이미 있으면 건너뛰기)
   - https://www.python.org/downloads/ 에서 Python 3.10 이상을 내려받아 설치해요.
   - 설치 첫 화면의 **“Add python.exe to PATH”** 를 꼭 체크! ✅
2. 이 저장소를 ZIP으로 받아서 압축을 풀어요. (또는 `git clone https://github.com/dot1217/wingtap.git`)
3. 폴더 안의 **`run_windows.bat`을 더블클릭**!
   - 처음 한 번만 가상환경(`.venv`)을 만들고 패키지를 자동 설치해요 (1~3분).
   - 그다음부터는 더블클릭하면 바로 실행돼요.
4. 화면 아래쪽에 **WingTap 바**가 나타나면 준비 완료! 🎉

> 직접 실행하고 싶다면:
> ```bat
> pip install -r requirements.txt
> python wingtap.py
> ```

---

## 🍎 맥(macOS)에서 실행하기

터미널을 열고 저장소 폴더에서:

```bash
# 1) 마이크(PyAudio)를 쓰려면 먼저 portaudio 설치 (Homebrew 필요)
brew install portaudio

# 2) 가상환경 + 패키지 설치
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3) 실행
python wingtap.py
```

- 처음 실행하면 **화면 기록(Screen Recording)** 과 **접근성(Accessibility)**, **마이크** 권한을 묻게 돼요.
  → `시스템 설정 → 개인정보 보호 및 보안` 에서 **터미널(또는 Python)** 에 권한을 켜 주세요. (한 번만!)
- 맥에서도 `Esc` 3번 감지를 쓰려면 `pip install pynput` 을 추가로 설치하면 돼요. (없어도 `■ 중지` 버튼과 마우스 모서리 정지가 동작해요.)

---

## 🔑 AI API 키 발급 — Gemini · Groq · OpenRouter · OpenAI

키를 넣으면 접두사로 자동 연결돼요: **`gsk_…` → Groq**, **`sk-or-…` → OpenRouter**, **`sk-…` → OpenAI** (음 `sk-ant-…`는 제외), 그 외(`AIza…`, `AQ.…`)는 **Gemini**.

### Gemini 키
1. 브라우저에서 **https://aistudio.google.com/apikey** 열기
2. 구글 계정으로 로그인 → **Create API key** 클릭
3. 만들어지는 키(`AIza...` 또는 `AQ....`)를 **복사**

### Groq 키
1. 브라우저에서 **https://console.groq.com** 열고 가입·로그인 (신용카드 필요 없음)
2. **API Keys → Create API Key** → `gsk_...` 키 **복사**
   - Groq 모델: 이미지 화면 분석 `qwen/qwen3.8-27b`, 텍스트 `openai/gpt-oss-120b` (자동 선택)

### OpenRouter 키
1. **https://openrouter.ai/keys** 에서 **Create Key** → `sk-or-...` 키 **복사**
   - OpenRouter 모델: `google/gemini-2.5-flash` → `qwen/qwen3-vl-8b-instruct:free`(무료) → `openai/gpt-4o-mini` 순으로 자동 폴백

### OpenAI 키
1. **https://platform.openai.com/api-keys** 에서 **Create new secret key** → `sk-...` 키 **복사**
   - OpenAI 모델: `gpt-4o-mini` (텍스트 폴백 `gpt-4.1-mini`)

### 넣는 곳
4. WingTap **⚙️ 설정** 탭의 **🔑 무료 AI API 키** 칸에 키를 붙여넣고 → **💾 키·모델 저장**
   - Gemini 모델은 `gemini-3.8-flash`(기본) 그대로 두면 돼요. 드롭다운에서 `gemini-3.6-flash` · `gemini-3.5-flash-lite`를 고르거나 필요하면 모델명을 직접 입력할 수도 있어요. 종료된 구모델 설정은 자동으로 `gemini-3.8-flash`로 바뀌며 404가 나면 다음 모델로 자동 폴백해요. (Groq · OpenRouter · OpenAI 키는 모델 자동 선택)
   - 키는 이 컴퓨터의 `~/.wingtap/config.json` 에만 저장돼요. (외부로 보내지 않아요. 선택된 AI API로만 전송돼요.)

> 💡 무료 한도가 막히면 “무료 사용 한도를 잠깐 넘었어요”라는 안내가 떠요. 1분쯤 뒤에 다시 하면 돼요.
> 💡 API 키가 없어도 **⚡ 오프라인 매크로 모드**로 앱 실행·검색·볼륨·스크린샷·타이핑 등은 바로 쓸 수 있어요.

---

## 🎮 사용법

화면 아래에 뜨는 **WingTap 바**에서:

| 버튼/입력 | 하는 일 |
|---|---|
| 🎤 **마이크** | 말로 명령해요 (한국어, 무료 음성 인식) |
| **입력창 + ▶ 실행** | 글씨로 명령해요 (Enter 키도 OK) |
| **■ 중지** | 하는 일을 바로 멈춰요 |
| **모드** | 🤖 자동(키 있으면 AI, 없으면 매크로) · ✨ AI 모드(Gemini 또는 Groq 자동) · ⚡ 오프라인 매크로 |
| **확인 모드** | 켜면 모든 동작 전에 3초 카운트다운을 해요 |
| **🔑 API 키** | 무료 AI API 키 (Gemini `AIza…`/`AQ.…` · Groq `gsk_…`) · 모델 설정 |
| **✕** | 앱 종료 |

### ✨ Gemini AI 모드에서 이렇게 말해 봐요
- “크롬 열고 유튜브에서 로블록스 검색해줘”
- “메모장 열어서 '내일 수학 숙제 23쪽'이라고 적어줘”
- “계산기 열어서 12 곱하기 3 계산해줘”
- “현재 화면을 캡처해서 바탕화면에 저장해줘”

AI는 매 단계마다 **화면 스크린샷을 보고** → 어디를 누를지 말풍선으로 알려 주고 → 동그라미를 띄우고 → 실제로 움직여요. (최대 15단계)

### ⚡ 오프라인 매크로 모드 — API 키 없이 되는 명령들

| 명령 예시 | 동작 |
|---|---|
| 메모장 열어줘 / 계산기 켜줘 / 크롬 열어줘 / 탐색기 열어줘 / 설정 열어줘 | 앱 실행 |
| 유튜브에서 로블록스 검색해줘 | 유튜브 검색 결과 열기 |
| 구글에서 날씨 검색해줘 / 네이버에서 아이유 찾아줘 | 구글·네이버 검색 |
| 메모장에 숙제 적어줘 / 메모장에 "집 가자" 라고 써줘 | 메모장을 열고 글쓰기 |
| 타이핑해줘 안녕하세요 | 지금 커서 자리에 붙여넣기 (한글 OK) |
| 볼륨 올려줘 / 줄여줘 / 음소거 | 소리 조절 |
| 스크린샷 찍어줘 | 바탕화면에 PNG 저장 |
| 창 전환 / 바탕화면 보기 / 창 닫아줘 | Alt+Tab · Win+D · Alt+F4 |
| 몇 시야 | 현재 시간 알려 주기 |
| 엔터 / 복사 / 붙여넣기 / 전체 선택 / 저장 / 새로고침 / 주소창 | 단축키 |

---

## 🛑 안전장치 (멈추는 방법)

1. **■ 중지** 버튼 — 언제든 즉시 멈춰요.
2. **Esc 키 3번 연타** (1.3초 안에) — 윈도우는 전역 감지, 맥은 `pynput` 설치 시.
3. **마우스를 화면 구석으로 확 밀기** — `pyautogui.FAILSAFE`가 즉시 중단해요.
4. **민감한 동작 카운트다운** — 결제·구매·송금·삭제·전송·비밀번호 입력·로그아웃 등은 3초 카운트다운 뒤에만 실행돼요. (`확인 모드`를 켜면 모든 동작 전에 3초!)
5. 오버레이는 `-transparentcolor`(윈도우)로 **마우스 클릭을 통과**시켜요. (맥은 표시 중 1초 뒤 숨기고 동작)

---

## 🧯 문제 해결

| 증상 | 해결 |
|---|---|
| `python`을 못 찾는다고 나와요 | Python 설치 때 “Add python.exe to PATH” 체크 후 다시 설치 |
| 마이크를 못 쓴다고 나와요 | `pip install PyAudio` (맥: `brew install portaudio` 후) — 텍스트 입력은 그대로 돼요 |
| AI 오류 400/401/403 | 🔑 API 키를 다시 복사해 붙여넣어요 (앞뒤 공백 주의) |
| AI 오류 429 | 무료 한도 초과 — 잠시 뒤 다시 시도 (Groq는 하루 100회 무료 한도) |
| 동작이 화면과 어긋나요 | 디스플레이 배율(스케일)을 100%로 맞추거나, 앱을 껐다 다시 실행 |
| 소리 조절이 안 돼요 (맥) | `osascript` 권한(자동화) 허용 |
| 멀티 모니터 | 주 모니터만 캡처·조작해요 |

---

## 📝 참고

- 이 프로젝트는 유료 AI 서비스와 아무런 관련이 없는 **개인용 무료 프로젝트**예요.
- Gemini API 사용에는 Google의 약관이, Groq API 사용에는 Groq의 약관이 적용돼요. (무료 등급에는 요청 한도가 있어요.)
- 화면 캡처 이미지는 선택한 AI API(Gemini 또는 Groq)로만 전송돼요. 다른 어디에도 저장·전송하지 않아요.
- `index.html`의 라이브 데모는 브라우저 안의 **가상 데스크톱 시뮬레이터**예요. 실제 컴퓨터를 조종하지 않아요.
