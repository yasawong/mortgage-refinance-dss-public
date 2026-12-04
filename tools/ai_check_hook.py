"""Stop hook for Claude Code: run the self-test before Claude is allowed to finish a turn.

Registered in .claude/settings.json. Claude Code runs it every time Claude wants to stop.

* If the code or data (app/, main.py, tests/, tools/, data/) has not changed since the last passing run,
  it does nothing, so ordinary questions do not wait for the self-test.
* Otherwise it runs `python main.py --check`. When a check fails it exits with code 2: Claude Code then
  does not stop, and the failing lines below are sent back to Claude, which fixes the code and tries again.
* After 3 failed rounds in a row it lets Claude stop and asks for a person, so it can never loop forever
  (Claude Code sets stop_hook_active while Claude is continuing because of this hook).
* Without db_config.ini or a running MySQL it only prints a note: the self-test needs MySQL.

State is kept in .claude/ai_check_state.json (ignored by git).
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / ".claude" / "ai_check_state.json"
WATCHED = ["main.py", "app", "tests", "tools", "data"]
MAX_ROUNDS = 3


def fingerprint() -> str:
    h = hashlib.sha256()
    for name in WATCHED:
        p = ROOT / name
        files = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file() and "__pycache__" not in x.parts)
        for f in files:
            h.update(str(f.relative_to(ROOT)).encode())
            h.update(f.read_bytes())
    return h.hexdigest()


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state), encoding="utf-8")


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        event = {}
    state = load_state()
    if not event.get("stop_hook_active"):
        state["rounds"] = 0                       # a new turn: start counting again
    if not (ROOT / "db_config.ini").exists():
        print("ai_check_hook: ไม่มี db_config.ini จึงไม่ได้รันชุดตรวจ (รัน python main.py --setup-db ก่อน)", file=sys.stderr)
        return 0
    current = fingerprint()
    if state.get("passed") == current:
        return 0                                  # nothing changed since the last passing run

    cmd = [sys.executable, "main.py", "--check"]
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
        cmd = ["xvfb-run", "-a"] + cmd            # lets the GUI smoke check open a window
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}  # Windows pipes default to the machine encoding (cp1252, cp874)
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout + proc.stderr).splitlines()

    if proc.returncode == 0:
        state.update(passed=current, rounds=0)
        save_state(state)
        return 0
    if any("ติดต่อ MySQL" in line or "Can't connect to MySQL" in line for line in out):
        print("ai_check_hook: ติดต่อ MySQL ไม่ได้ จึงไม่ได้รันชุดตรวจ เปิดบริการ MySQL แล้วรัน python main.py --check เอง",
              file=sys.stderr)
        return 0

    state["rounds"] = state.get("rounds", 0) + 1
    save_state(state)
    failed = [line for line in out if line.startswith("[FAIL]")] or out[-30:]
    if state["rounds"] > MAX_ROUNDS:
        print(f"ai_check_hook: ชุดตรวจยังไม่ผ่านหลังแก้ {MAX_ROUNDS} รอบ หยุดให้สมาชิกตรวจเอง:\n" + "\n".join(failed[:20]),
              file=sys.stderr)
        return 0
    print("ชุดตรวจระบบ (python main.py --check) ไม่ผ่าน ห้ามจบงาน ให้หาสาเหตุ แก้โค้ด แล้วรันชุดตรวจซ้ำจนผ่าน "
          f"(รอบที่ {state['rounds']} จาก {MAX_ROUNDS}):\n" + "\n".join(failed[:20]), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
