"""
LocWarp 一鍵停止 (macOS 版)
"""

import subprocess


def kill_port(port):
    try:
        result = subprocess.run(
            ["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"],
            capture_output=True, text=True,
        )
        for pid in result.stdout.strip().splitlines():
            pid = pid.strip()
            if pid:
                subprocess.run(
                    ["kill", "-9", pid],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
    except FileNotFoundError:
        pass


def main():
    print("  正在停止 LocWarp...")
    for port in [8777, 5173]:
        kill_port(port)
    print("  LocWarp 已停止。")


if __name__ == "__main__":
    main()
    input("  按 Enter 離開...")
