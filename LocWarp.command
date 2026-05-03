#!/usr/bin/env bash
# LocWarp 開發模式啟動器 (macOS)
#
# 雙擊此檔案會在 Terminal 開啟並執行 start.py。
# iOS 17+ 的 RemoteServiceDiscovery tunnel 需要 root，
# 所以這裡用 sudo 重啟自己一次（會跳出 Touch ID / 密碼提示）。

set -e

# 切到此檔案所在資料夾，避免相對路徑出錯
cd "$(dirname "$0")"

# 找一個夠新的 python3（>=3.10，因為後端用 PEP 604 的 `X | None` 語法）。
# 系統 /usr/bin/python3 是 3.9，會直接 import error，所以**不能**列入候選。
PYTHON_BIN=""
for candidate in \
  /opt/homebrew/bin/python3.13 \
  /opt/homebrew/bin/python3.12 \
  /opt/homebrew/bin/python3.11 \
  /opt/homebrew/bin/python3.10 \
  /usr/local/bin/python3.13 \
  /usr/local/bin/python3.12 \
  /usr/local/bin/python3.11 \
  /usr/local/bin/python3.10 \
  /opt/homebrew/bin/python3 \
  /usr/local/bin/python3
do
  if [ -x "$candidate" ]; then
    # 確認版本 >= 3.10
    if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      PYTHON_BIN="$candidate"
      break
    fi
  fi
done

if [ -z "$PYTHON_BIN" ]; then
  echo "❌ 找不到 Python 3.10 以上的版本"
  echo "   後端需要 Python 3.10+（推薦 3.13）"
  echo ""
  echo "   建議安裝:"
  echo "     brew install python@3.13"
  echo "   或從 https://www.python.org/downloads/macos/ 下載"
  echo ""
  read -p "按 Enter 離開..."
  exit 1
fi

echo "✓ 找到可用的 Python: $PYTHON_BIN ($("$PYTHON_BIN" --version))"

# 第一次跑時取得 sudo（避免 start.py 中途才提示），免得 backend 起來後
# 才彈密碼框中斷流程。如果使用者只想單純連 USB 跑開發模式不想 sudo，
# 可以改用：python3 start.py 直接跑。
if [ "$EUID" -ne 0 ]; then
  echo "🔐 LocWarp 需要 root 才能建立 RSD tunnel (iOS 17+)"
  echo "   會用 sudo 重新啟動自己 — 請輸入密碼 (Touch ID 也支援)"
  echo ""
  # 把選好的 Python 路徑透過環境變數傳給 sudo'd 自己，避免 root 重新挑到別的
  exec sudo --preserve-env=PATH,HOME LOCWARP_PYTHON="$PYTHON_BIN" "$0" "$@"
fi

# 在 root 重啟後跑到這裡：優先用上層 sudo 之前選好的 Python
if [ -n "${LOCWARP_PYTHON:-}" ] && [ -x "$LOCWARP_PYTHON" ]; then
  PYTHON_BIN="$LOCWARP_PYTHON"
fi

exec "$PYTHON_BIN" start.py
