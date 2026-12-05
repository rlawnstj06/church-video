#!/bin/bash
# 예배 영상 자동 편집: 맥에 처음 한 번 설치합니다.
# 사용법(터미널에 붙여 넣기):
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/rlawnstj06/church-video/main/install.sh)"
set -e

APP="$HOME/교회영상편집"
REPO="https://github.com/rlawnstj06/church-video.git"
LABEL="kr.church.video"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

say() { printf '\n\033[1m%s\033[0m\n' "$1"; }

say "== 예배 영상 자동 편집 설치를 시작합니다 (20분쯤 걸려요) =="

if [ "$(uname -m)" != "arm64" ]; then
  echo "이 프로그램은 M1~M4 맥(Apple 실리콘)에서만 돼요."; exit 1
fi

# 1) Homebrew (맥용 프로그램 설치 도구)
if [ ! -x /opt/homebrew/bin/brew ]; then
  say "1/6 기본 도구를 설치해요. 맥 비밀번호를 물어보면 입력해 주세요 (입력해도 화면에 안 보이는 게 정상이에요)."
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
fi
eval "$(/opt/homebrew/bin/brew shellenv)"

# 2) 영상 처리 도구
say "2/6 영상 처리 도구를 설치해요."
brew install git ffmpeg python@3.12

# 3) 프로그램 받기 (이미 있으면 최신으로)
say "3/6 프로그램을 받아요."
if [ -d "$APP/.git" ]; then
  git -C "$APP" fetch -q origin
  git -C "$APP" reset -q --hard origin/main
else
  git clone -q "$REPO" "$APP"
fi
cd "$APP"

# 예전 방식(문서/church-auto)으로 쓰던 설정·로그인·로고가 있으면 옮겨 오기
OLD="$HOME/Documents/church-auto"
if [ -d "$OLD" ]; then
  for f in settings.json youtube_token.json client_secret.json assets/logo.png; do
    if [ -f "$OLD/$f" ] && [ ! -f "$APP/$f" ]; then mkdir -p "$(dirname "$APP/$f")"; cp "$OLD/$f" "$APP/$f"; fi
  done
fi
[ -f assets/logo.png ] || cp assets/default_logo.png assets/logo.png
mkdir -p "$HOME/Library/Fonts" && cp -n assets/fonts/*.otf "$HOME/Library/Fonts/" 2>/dev/null || true   # 파이널컷 자막 글꼴

# 4) Claude (아빠 Claude 계정으로 로그인해서 씀)
say "4/6 Claude를 설치해요."
if ! command -v claude >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/claude" ]; then
  curl -fsSL https://claude.ai/install.sh | bash
fi

# 5) 프로그램에 필요한 라이브러리와 음성인식 모델 (약 1.6GB)
say "5/6 라이브러리와 음성인식 모델을 받아요. 여기서 가장 오래 걸려요."
[ -x .venv/bin/python ] || "$(brew --prefix python@3.12)/bin/python3.12" -m venv .venv
./.venv/bin/pip install -q --upgrade pip
./.venv/bin/pip install -q -r requirements.txt
shasum requirements.txt > .venv/req_hash
./.venv/bin/python -c "from huggingface_hub import snapshot_download; snapshot_download('mlx-community/whisper-large-v3-turbo')"

# 6) 맥을 켜면 자동으로 켜지게 + 독에 아이콘
say "6/6 맥을 켤 때 자동으로 켜지게 하고, 독에 아이콘을 만들어요."
mkdir -p "$HOME/Library/LaunchAgents" "$APP/작업중"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$APP/run.sh</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>EnvironmentVariables</key><dict><key>CHURCH_NO_BROWSER</key><string>1</string></dict>
  <key>StandardOutPath</key><string>$APP/작업중/server.log</string>
  <key>StandardErrorPath</key><string>$APP/작업중/server.log</string>
</dict>
</plist>
EOF
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
lsof -ti :8765 2>/dev/null | xargs kill 2>/dev/null || true   # 예전 방식으로 켜 둔 사이트가 있으면 끄기
sleep 1
launchctl bootstrap "gui/$(id -u)" "$PLIST"

ICON="$HOME/Applications/교회 영상.app"
mkdir -p "$HOME/Applications"
rm -rf "$ICON"
osacompile -o "$ICON" -e 'open location "http://localhost:8765"'
if ! defaults read com.apple.dock persistent-apps 2>/dev/null | grep -q "교회 영상.app"; then
  defaults write com.apple.dock persistent-apps -array-add "<dict><key>tile-data</key><dict><key>file-data</key><dict><key>_CFURLString</key><string>file://$ICON/</string><key>_CFURLStringType</key><integer>15</integer></dict></dict></dict>"
  killall Dock 2>/dev/null || true
fi

# 사이트가 켜질 때까지 기다렸다가 열기
for _ in $(seq 1 60); do
  curl -s -o /dev/null http://localhost:8765 && break
  sleep 2
done
open "http://localhost:8765"

say "✅ 설치 끝! 이 창은 닫아도 돼요."
echo "   앞으로는 독에 있는 '교회 영상' 아이콘을 누르면 사이트가 열려요."
echo "   사이트의 [계정 연결]에서 Claude 로그인, 유튜브 로그인을 해 주세요."
