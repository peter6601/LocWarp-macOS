"""
LocWarp 一鍵啟動器 (macOS 版)
雙擊 LocWarp.command 即可啟動 LocWarp

設計原則:
  * 後端依賴 一律安裝到 ~/.locwarp/venv,避免污染系統 Python /
    Homebrew Python,也徹底繞開 macOS 14.4+ 的 PEP 668
    "externally-managed-environment" 保護。
  * 前端 node_modules 仍裝在 frontend/ 內,因為 Vite 路徑解析
    依賴 frontend/node_modules。
"""

import subprocess
import sys
import os
import time
import shutil
import socket
from pathlib import Path

# 在 sudo 之下,HOME 預設會被改成 /var/root,導致
# ~/.locwarp/venv 跑到 /var/root/.locwarp/venv,使用者下次不用 sudo
# 跑時又會重建一次。在最早的時間點把 HOME 校回原使用者的家目錄,
# venv / logs / desktop_token / bookmarks 才會放對地方,並且讓
# subprocess 啟動的 backend 也繼承到正確的 HOME。
if os.geteuid() == 0 and os.environ.get("SUDO_USER"):
    try:
        import pwd
        os.environ["HOME"] = pwd.getpwnam(os.environ["SUDO_USER"]).pw_dir
    except (KeyError, ImportError):
        pass

# 路徑設定
ROOT = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(ROOT, "backend")
FRONTEND = os.path.join(ROOT, "frontend")

VENV_DIR = Path(os.environ["HOME"]) / ".locwarp" / "venv"
VENV_PY = VENV_DIR / "bin" / "python"

BACKEND_PORT = 8777
FRONTEND_PORT = 5173

procs = []


def print_banner():
    print()
    print("  ╔══════════════════════════════════════════╗")
    print("  ║   LocWarp — iOS 虛擬定位模擬器 (macOS)  ║")
    print("  ╚══════════════════════════════════════════╝")
    print()


def check_tool(name, hint):
    if shutil.which(name):
        print(f"  [✓] 已找到 {name}")
        return True
    else:
        print(f"  [✗] 找不到 {name},請先安裝:{hint}")
        return False


def is_port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except (ConnectionRefusedError, OSError, TimeoutError):
        return False


def kill_port(port):
    """清理佔用指定 port 的進程 (macOS 用 lsof + kill)"""
    try:
        result = subprocess.run(
            ["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"],
            capture_output=True, text=True,
        )
        for pid in result.stdout.strip().splitlines():
            pid = pid.strip()
            if pid:
                subprocess.run(["kill", "-9", pid], capture_output=True)
    except FileNotFoundError:
        pass


def wait_for_port(port, label, timeout=60):
    print(f"      等待{label}啟動中", end="", flush=True)
    start = time.time()
    while time.time() - start < timeout:
        if is_port_open(port):
            print(" OK ✓")
            return True
        print(".", end="", flush=True)
        time.sleep(2)
    print(" 超時!")
    return False


def ensure_venv():
    """確保 ~/.locwarp/venv 存在;不存在則用當前 Python 建立。"""
    if VENV_PY.exists():
        return
    print(f"      建立隔離環境: {VENV_DIR} ...", flush=True)
    VENV_DIR.parent.mkdir(parents=True, exist_ok=True)
    # 用當前 Python (LocWarp.command 已驗過 >= 3.10) 開 venv
    subprocess.run(
        [sys.executable, "-m", "venv", str(VENV_DIR)],
        check=True,
    )
    # 升級 pip,避免太舊的 pip 對新版套件解析失敗
    subprocess.run(
        [str(VENV_PY), "-m", "pip", "install", "--quiet", "--upgrade", "pip"],
        check=False,
    )


def install_backend():
    """把 requirements.txt 安裝進 venv。判斷"已就緒"的方式改成
    直接 import 關鍵套件,避免依賴 pip --dry-run 的輸出格式
    (在 PEP 668 環境下這個輸出會變成錯誤訊息,造成誤判)。"""
    print("  [1/4] 檢查後端依賴...", end=" ", flush=True)
    ensure_venv()
    req = os.path.join(BACKEND, "requirements.txt")

    # 嘗試直接 import 幾個必要套件,任何一個缺就重跑 pip install
    probe = subprocess.run(
        [str(VENV_PY), "-c",
         "import uvicorn, fastapi, pymobiledevice3, pydantic, gpxpy, httpx, multipart"],
        capture_output=True,
    )
    if probe.returncode == 0:
        print("已就緒 ✓")
        return

    print("安裝中(首次需要 1~3 分鐘)...")
    result = subprocess.run(
        [str(VENV_PY), "-m", "pip", "install", "-q", "-r", req],
        cwd=BACKEND,
    )
    if result.returncode != 0:
        print("        [✗] 安裝失敗,請查看上方錯誤訊息")
        sys.exit(1)
    print("        完成 ✓")


def install_frontend():
    print("  [2/4] 檢查前端依賴...", end=" ", flush=True)
    nm = os.path.join(FRONTEND, "node_modules")
    if os.path.isdir(nm):
        print("已就緒 ✓")
    else:
        print("安裝中...")
        subprocess.run(["npm", "install"], cwd=FRONTEND)
        print("        完成 ✓")


def start_backend():
    print(f"  [3/4] 啟動後端服務 (port {BACKEND_PORT})...")

    if is_port_open(BACKEND_PORT):
        print(f"      Port {BACKEND_PORT} 被佔用,清理中...")
        kill_port(BACKEND_PORT)
        time.sleep(1)

    p = subprocess.Popen(
        [str(VENV_PY), "main.py"],
        cwd=BACKEND,
    )
    procs.append(p)
    return wait_for_port(BACKEND_PORT, "後端")


def start_frontend():
    print(f"  [4/4] 啟動前端服務 (port {FRONTEND_PORT})...")

    if is_port_open(FRONTEND_PORT):
        print(f"      Port {FRONTEND_PORT} 被佔用,清理中...")
        kill_port(FRONTEND_PORT)
        time.sleep(1)

    p = subprocess.Popen(
        ["npx", "vite", "--host", "--port", str(FRONTEND_PORT), "--strictPort"],
        cwd=FRONTEND,
    )
    procs.append(p)
    if not wait_for_port(FRONTEND_PORT, "前端"):
        return False

    # Vite 起來後再啟 Electron 殼,讓 window.electronAPI (定位 Mac、讀
    # desktop_token) 可用。dev 模式下 Electron 會載入
    # http://localhost:5173,等同瀏覽器但多一層 IPC bridge。
    print("      啟動 Electron 殼層...")
    e = subprocess.Popen(
        ["npx", "electron", ".", "--dev"],
        cwd=FRONTEND,
    )
    procs.append(e)
    return True


def cleanup():
    print("\n  正在關閉所有服務...")
    for p in procs:
        try:
            p.terminate()
            p.wait(timeout=5)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
    kill_port(BACKEND_PORT)
    kill_port(FRONTEND_PORT)
    print("  已停止。再見!")


def check_root():
    return os.geteuid() == 0


def main():
    print_banner()

    # macOS iOS 17+ 通道需要 root
    if not check_root():
        print("  [!] 未以 root 身份執行")
        print("      iOS 17+ 裝置需要 sudo 才能建立 RemoteServiceDiscovery 通道")
        print("      建議用:sudo python3 start.py")
        print("      (或直接雙擊 LocWarp.command,會自動提示輸入密碼)")
        print()

    # 顯示目前 Python 版本(方便除錯)
    print(f"  使用 Python: {sys.executable}")
    print(f"           版本: {sys.version.split()[0]}")
    print()

    # 檢查 Python 版本
    if sys.version_info < (3, 10):
        print("  [✗] Python 版本太舊,後端需要 3.10+")
        print(f"      目前: {sys.version.split()[0]}")
        print(f"      建議: brew install python@3.13")
        input("  按 Enter 離開...")
        return

    ok = check_tool("node", "https://nodejs.org/ 或 brew install node")
    ok = check_tool("npm", "隨 Node.js 一起安裝") and ok
    print()

    if not ok:
        input("  缺少必要工具,請安裝後重試。按 Enter 離開...")
        return

    install_backend()
    print()
    install_frontend()
    print()

    if not start_backend():
        print("  [錯誤] 後端啟動失敗,請查看上方錯誤訊息")
        cleanup()
        input("  按 Enter 離開...")
        return
    print()

    if not start_frontend():
        print("  [錯誤] 前端啟動失敗")
        cleanup()
        input("  按 Enter 離開...")
        return
    print()

    print("  ╔══════════════════════════════════════════╗")
    print("  ║          LocWarp 已就緒!                ║")
    print("  ╠══════════════════════════════════════════╣")
    print(f"  ║  Electron 視窗應已開啟                   ║")
    print(f"  ║  後端 API:  http://localhost:{BACKEND_PORT}        ║")
    print(f"  ║  API 文件:  http://localhost:{BACKEND_PORT}/docs   ║")
    print(f"  ║  瀏覽器版:  http://localhost:{FRONTEND_PORT}        ║")
    print("  ╠══════════════════════════════════════════╣")
    print("  ║  按 Enter 停止所有服務                   ║")
    print("  ╚══════════════════════════════════════════╝")
    print()

    try:
        input()
    except (KeyboardInterrupt, EOFError):
        pass

    cleanup()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        cleanup()
