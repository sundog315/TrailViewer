# -*- coding: utf-8 -*-
"""
Check of the packaged-app behaviour of viewer.py on throw-away copies (a
window appears briefly):

  - first start asks for the data folder, then measures it
  - later starts do not ask again
  - the same data under another path (another drive letter) keeps its results
  - another data set gets its own results; the old ones are kept aside

Everything the program writes goes to a temporary program folder through
AUTOFILTER_APP_DIR, so the project folder is untouched.

    python _selftest/test_package.py
"""
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
REAL = r"E:\天文\原始记录\data\楚雄紫溪山"
sys.path.insert(0, PROJECT)

TMP = os.path.join(HERE, "tmp_pkg")
# The environment variable must precede the imports (they place their files from
# it), so it is set at import time. Nothing else may happen at import time:
# the rescan's worker processes import this script again.
os.environ["AUTOFILTER_APP_DIR"] = os.path.join(TMP, "program")


def main():
    for stale in ("appdir_src", "tmp_pkg"):      # leftovers of earlier runs
        shutil.rmtree(os.path.join(HERE, stale), ignore_errors=True)
    import pandas as pd
    import viewer
    import review
    import scan_all
    import survey_headers
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QApplication

    results = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok), detail))
        print(("PASS " if ok else "FAIL ") + name + (f"   [{detail}]" if detail else ""), flush=True)

    app_dir = os.environ["AUTOFILTER_APP_DIR"]
    data_a, data_a2, data_b = (os.path.join(TMP, n) for n in ("dataA", "Moved_dataA", "dataB"))
    for d in (data_a, data_b):
        os.makedirs(os.path.join(d, "TargetX"))
    # three frames nobody is cleaning up right now: round ones (elongation < 1.10) that still exist.
    # The data set is being edited through the viewer, so nothing here is hard-coded.
    table = pd.read_csv(os.path.join(PROJECT, "scan_results.csv"), on_bad_lines="skip")
    sources = [rel for rel in table[table.elong < 1.10].sort_values("elong").path
               if os.path.exists(os.path.join(REAL, rel))][:3]
    check("three round frames found to copy", len(sources) == 3)
    copies = {}
    for key, (root, rel) in zip(("a1", "a2", "b1"), zip((data_a, data_a, data_b), sources)):
        dst = os.path.join(root, "TargetX", "T_" + os.path.basename(rel))
        shutil.copy2(os.path.join(REAL, rel), dst)
        copies[key] = (rel, root, dst)

    check("1 program files live in the (temporary) program folder",
          all(p.startswith(app_dir) for p in (viewer.SETTINGS, viewer.LOG, review.SCAN, scan_all.OUT,
                                               survey_headers.OUT, viewer.SELFTEST_REPORT)))

    app = QApplication([])
    viewer.apply_style(app)
    viewer.SCAN_WORKERS = 4

    class FakeDialog:
        answer, calls = None, []

        @staticmethod
        def getExistingDirectory(parent, title, start):
            FakeDialog.calls.append(parent)
            return FakeDialog.answer

    class FakeBox:
        Question = Information = Warning = Critical = AcceptRole = DestructiveRole = RejectRole = 0
        Yes = No = Ok = 1
        seen = []

        def __init__(self, parent=None): self.buttons = []
        def setWindowTitle(self, t): pass
        def setIcon(self, i): pass
        def setText(self, t): pass
        def setInformativeText(self, t): pass
        def addButton(self, text, role): self.buttons.append(text); return text
        def clickedButton(self): return self.buttons[0]
        def exec_(self): return 0

        @staticmethod
        def warning(parent, title, text, *a, **k):
            FakeBox.seen.append(f"{title}: {text}")
            return 1

        @staticmethod
        def information(parent, title, text, *a, **k):
            FakeBox.seen.append(f"{title}: {text}")
            return 1

        @staticmethod
        def critical(parent, title, text, *a, **k):
            FakeBox.seen.append(f"{title}: {text}")
            return 1

    viewer.QFileDialog, viewer.QMessageBox = FakeDialog, FakeBox

    def window():
        return next((w for w in QApplication.topLevelWidgets()
                     if isinstance(w, viewer.MainWindow) and w.isVisible()), None)

    def run_main_until(cond, action=None, timeout=300.0):
        """viewer.main() blocks in the event loop; leave it once `cond(window)` holds.
        `action(window)` runs once the window is up (a button to click, say)."""
        state = {"t0": time.time(), "ok": False, "done": False}

        def poll():
            w = window()
            if w is not None and action is not None and not state["done"]:
                state["done"] = True
                action(w)
            if w is not None and cond(w):
                state["ok"] = True
                w._save()                          # what closing the window would do
                app.quit()
            elif time.time() - state["t0"] > timeout:
                app.quit()
            else:
                QTimer.singleShot(150, poll)

        QTimer.singleShot(300, poll)
        viewer.main([])
        pump(200)
        return state["ok"], window()

    def close_window():
        for w in [w for w in QApplication.topLevelWidgets() if isinstance(w, viewer.MainWindow)]:
            w.close()
            w.deleteLater()
        pump(200)

    def pump(ms):
        end = time.time() + ms / 1000
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def rows():
        return len(pd.read_csv(review.SCAN, keep_default_na=False)) if os.path.exists(review.SCAN) else 0

    def current_window_title(w):
        return w.windowTitle()

    # ---- 1. first start on a machine where the built-in default folder does not exist
    scan_all.ROOT = review.ROOT = survey_headers.ROOT = r"Z:\no_such_drive\nowhere"
    FakeDialog.answer = data_a
    ok, w = run_main_until(lambda w: w._scan_thread is None and len(w.records) == 2 and rows() == 2)
    check("1 first start asks for the data folder", len(FakeDialog.calls) == 1 and FakeDialog.calls[0] is None, str(len(FakeDialog.calls)))
    check("1 then measures the folder without further questions", ok and rows() == 2,
          f"{len(w.records) if w else None} records, {rows()} rows, dialogs: {FakeBox.seen}")
    check("1 all modules point at the chosen folder", os.path.normcase(scan_all.ROOT) == os.path.normcase(data_a)
          and os.path.normcase(review.ROOT) == os.path.normcase(data_a)
          and os.path.normcase(survey_headers.ROOT) == os.path.normcase(data_a))
    check("1 the window title names the data folder", w is not None and current_window_title(w) == "拖尾查看器 — dataA", current_window_title(w) if w else "")
    saved = json.load(open(viewer.SETTINGS, encoding="utf-8"))
    check("1 the folder is remembered", os.path.normcase(saved.get("data_root", "")) == os.path.normcase(data_a))
    close_window()

    # ---- 2. next start: no question, no scan
    n = len(FakeDialog.calls)
    ok, w = run_main_until(lambda w: w._scan_thread is None and len(w.records) == 2)
    check("2 later start asks nothing and rescans nothing", ok and len(FakeDialog.calls) == n)
    close_window()

    # ---- 3. the same data under another path (another drive letter)
    os.rename(data_a, data_a2)
    FakeDialog.answer = data_a2
    ok, w = run_main_until(lambda w: w._scan_thread is None and len(w.records) == 2)
    kept = [f for f in os.listdir(app_dir) if f.startswith("scan_results_来自_")]
    check("3 asks for the moved folder (the remembered one is gone)", len(FakeDialog.calls) == n + 1)
    check("3 recognises the same data: results kept, nothing measured again", ok and rows() == 2 and not kept,
          f"{rows()} rows, set aside: {kept}")
    close_window()

    # ---- 4. another data set, through the 数据文件夹… button
    n = len(FakeDialog.calls)
    FakeDialog.answer = data_b
    ok, w = run_main_until(lambda w: w._scan_thread is None and len(w.records) == 1 and rows() == 1,
                           action=lambda w: w.change_data_root())
    kept = [f for f in os.listdir(app_dir) if f.startswith("scan_results_来自_")]
    old = pd.read_csv(os.path.join(app_dir, kept[0]), keep_default_na=False) if kept else pd.DataFrame()
    check("4 the picker opens from the button", len(FakeDialog.calls) == n + 1)
    check("4 old results are set aside, not lost", len(kept) == 1 and "Moved_dataA" in kept[0] and len(old) == 2, str(kept))
    check("4 the new folder is measured for itself",
          ok and rows() == 1 and "T_" + os.path.basename(copies["b1"][0]) in " ".join(pd.read_csv(review.SCAN)["path"]))
    check("4 window title follows", current_window_title(w) == "拖尾查看器 — dataB", current_window_title(w))
    close_window()

    # ---- 5. the program folder is the only place anything was written
    check("5 nothing leaked into the project folder",
          not any(os.path.exists(os.path.join(PROJECT, f)) for f in ("selftest_report.txt",))
          and not os.path.exists(os.path.join(PROJECT, "scan_results_来自_")))
    check("5 the real results table was not rewritten by this test",
          len(pd.read_csv(os.path.join(PROJECT, "scan_results.csv"), on_bad_lines="skip")) == len(table))

    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)} passed, {len(bad)} failed")
    for name, _, detail in bad:
        print("  FAILED:", name, detail)
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
