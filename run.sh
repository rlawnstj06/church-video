#!/bin/bash
# 맥이 켜질 때 자동으로 실행됩니다: 최신 버전으로 바꾼 뒤 사이트(서버)를 켭니다.
cd "$(dirname "$0")" || exit 1
eval "$(/opt/homebrew/bin/brew shellenv)"
export PATH="$HOME/.local/bin:$PATH"

# 자동 업데이트 (인터넷이 안 되면 그냥 지금 버전으로 켬)
if git fetch -q origin 2>/dev/null; then
  git reset -q --hard origin/main
fi
[ -f assets/logo.png ] || cp assets/default_logo.png assets/logo.png

# 필요한 라이브러리가 바뀌었으면 다시 설치
if [ "$(shasum requirements.txt)" != "$(cat .venv/req_hash 2>/dev/null)" ]; then
  ./.venv/bin/pip install -q -r requirements.txt && shasum requirements.txt > .venv/req_hash
fi

exec ./.venv/bin/python -m app.server
