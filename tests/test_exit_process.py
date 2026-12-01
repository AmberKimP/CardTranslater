"""앱·테스트를 끝낼 때 Qt 정리를 건너뛰고 끝내기 (app.qt.main.terminate_now): 종료 코드는 그대로, 출력은 비운다."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CODE = """
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication([])
w = QWidget()
w.show()
app.processEvents()
print("before-exit", flush=False)
from app.qt.main import terminate_now
terminate_now(3)
print("never")
"""


def test_terminate_now_keeps_exit_code_and_flushes_output():
    r = subprocess.run([sys.executable, "-c", CODE], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 3, r.stderr
    assert "before-exit" in r.stdout and "never" not in r.stdout


RAISE = """
import os, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import app.qt.main as m
def boom():
    raise ValueError("start-failed")
m.main = boom
sys.excepthook = lambda t, v, tb: print("hook:", v, flush=True)
m.run_and_exit()
print("never")
"""


def test_run_and_exit_logs_exception_and_exits_with_error():
    r = subprocess.run([sys.executable, "-c", RAISE], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 1, r.stderr
    assert "hook: start-failed" in r.stdout and "never" not in r.stdout
