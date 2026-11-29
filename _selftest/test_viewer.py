# -*- coding: utf-8 -*-
"""
End-to-end check of viewer.py and scan_all.rescan() on a throw-away copy of
the data layout (a window appears briefly).

Four frames nobody is cleaning up right now (round ones) are copied into
_selftest/tmp/data and the scan and the viewer are pointed at that folder, so
nothing under the real data tree is written, moved or deleted - and nothing
in the project folder either: the program's own files go to _selftest/tmp/program
through AUTOFILTER_APP_DIR. The real results table, settings and deletion log
belong to a viewer session that may be running; they are only compared.

    python _selftest/test_viewer.py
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

TMP = os.path.join(HERE, "tmp")
# Before the imports, which place their files from it. Nothing else may happen
# at import time: the rescan's worker processes import this script again.
os.environ["AUTOFILTER_APP_DIR"] = os.path.join(TMP, "program")


def stamp(path):
    """(size, mtime) of a file: to prove it was not rewritten meanwhile."""
    try:
        st = os.stat(path)
        return st.st_size, st.st_mtime
    except OSError:
        return None


def main():
    shutil.rmtree(TMP, ignore_errors=True)        # leftovers of an earlier run
    import pandas as pd
    import review
    import scan_all
    import survey_headers
    import viewer
    from PyQt5.QtCore import QItemSelectionModel, Qt
    from PyQt5.QtWidgets import QApplication, QMessageBox

    DATA = os.path.join(TMP, "data")
    os.makedirs(os.path.join(DATA, "TargetA"))
    os.makedirs(os.path.join(DATA, "TargetB"))
    real_scan = os.path.join(PROJECT, "scan_results.csv")
    untouched = {f: stamp(os.path.join(PROJECT, f)) for f in
                 ("scan_results.csv", "viewer_settings.json", "deleted_log.txt", "viewer_error.log")}

    # everything the tools write goes to the temporary folder
    scan_all.ROOT = DATA
    scan_all.OUT = os.path.join(TMP, "scan_results.csv")
    survey_headers.OUT = os.path.join(TMP, "headers.csv")
    review.SCAN = scan_all.OUT
    viewer.LOG = os.path.join(TMP, "deleted_log.txt")
    viewer.SETTINGS = os.path.join(TMP, "settings.json")
    viewer.ERROR_LOG = os.path.join(TMP, "viewer_error.log")
    viewer.SCAN_WORKERS = 2

    table = pd.read_csv(real_scan, on_bad_lines="skip")
    sources = [rel for rel in table[table.elong < 1.10].sort_values("elong").path
               if os.path.exists(os.path.join(REAL, rel))][:4]
    names = {k: os.path.join(folder, f"Test{i}_" + os.path.basename(rel)) for i, (k, folder, rel) in enumerate(
        zip(("a", "b", "c", "late"), ("TargetA", "TargetA", "TargetA", "TargetB"), sources))}
    paths = {}
    if len(sources) < 4:
        print(f"only {len(sources)} round frames left to copy - nothing done")
        return 1

    def copy(key):
        dst = os.path.join(DATA, names[key])
        shutil.copy2(os.path.join(REAL, sources["abcd".index(key) if key in "abcd" else 3]), dst)
        paths[key] = dst
        return dst

    results = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok), detail))
        print(("PASS " if ok else "FAIL ") + name + (f"   [{detail}]" if detail else ""), flush=True)

    def csv_paths():
        return set(pd.read_csv(scan_all.OUT, keep_default_na=False)["path"])

    # ------------------------------------------------------------ A. scan_all.rescan
    for stale in os.listdir(HERE):                  # screenshots of earlier runs
        if stale.startswith("shot_"):
            os.remove(os.path.join(HERE, stale))
    copy("a")
    copy("b")
    with open(os.path.join(DATA, "TargetA", "broken.fit"), "w") as f:
        f.write("not a FITS file")
    seen = []
    info = scan_all.rescan(workers=2, progress=lambda d, n, t: seen.append((d, n, t)))
    check("A1 first rescan measures the two frames, skips the broken file",
          info["found"] == 3 and info["total"] == 2 and info["measured"] == 2 and info["failed"] == 0, str(info))
    check("A1 progress reported", seen and seen[0][0] == 0 and seen[-1][:2] == (2, 2), f"{len(seen)} calls, last {seen[-1] if seen else None}")
    check("A1 rows carry a verdict-able measurement",
          csv_paths() == {names["a"], names["b"]} and pd.read_csv(scan_all.OUT)["elong"].notna().all())

    info = scan_all.rescan(workers=2)
    check("A2 second rescan measures nothing", info["measured"] == 0 and info["pruned"] == 0, str(info))

    shutil.move(scan_all.OUT, scan_all.OUT + ".keep")
    info = scan_all.rescan(workers=2, should_stop=lambda: True)
    check("A3 cancel stops early and keeps what was measured", info["cancelled"] and info["measured"] <= 2
          and os.path.exists(scan_all.OUT), str(info))
    os.remove(scan_all.OUT)
    shutil.move(scan_all.OUT + ".keep", scan_all.OUT)

    backups = lambda: [f for f in os.listdir(TMP) if "scan_results_before_" in f]
    before = len(backups())
    info = scan_all.rescan(workers=2, full=True)
    check("A4 full rescan measures everything again and keeps a dated backup",
          info["measured"] == 2 and len(csv_paths()) == 2 and len(backups()) == before + 1, str(info))

    copy("c")
    info = scan_all.rescan(workers=2)
    check("A5 a new file is found and measured", info["measured"] == 1 and len(csv_paths()) == 3, str(info))
    os.remove(paths["b"])                          # deleted outside the tools
    info = scan_all.rescan(workers=2)
    check("A6 a row whose file is gone is pruned", info["pruned"] == 1 and len(csv_paths()) == 2
          and names["b"] not in csv_paths(), str(info))
    n = scan_all.forget([names["c"], "no\\such\\file.fit"])
    check("A7 forget() drops exactly the given rows", n == 1 and csv_paths() == {names["a"]}, str(n))
    copy("b")
    scan_all.rescan(workers=2)                     # c has no row any more, so it is measured again too
    check("A8 table is back to three frames", csv_paths() == {names["a"], names["b"], names["c"]})

    # ------------------------------------------------------------ B. the viewer
    app = QApplication([])
    viewer.apply_style(app)

    class FakeBox:
        Question = Information = Warning = Critical = 0
        AcceptRole = DestructiveRole = RejectRole = 0
        Yes, No, Cancel, Ok = 1, 0, 2, 1
        pick, yes, calls = 0, 1, []                  # pick: 0 only-new, 1 full, 2 cancel

        def __init__(self, parent=None):
            self.buttons, self.text = [], ""

        def setWindowTitle(self, t): pass
        def setIcon(self, i): pass
        def setText(self, t): self.text = t
        def setInformativeText(self, t): pass
        def addButton(self, text, role):
            self.buttons.append(text)
            return text
        def clickedButton(self): return self.buttons[FakeBox.pick]
        def exec_(self): FakeBox.calls.append(("exec", self.text)); return 0

        @staticmethod
        def warning(parent, title, text, *a, **k):
            FakeBox.calls.append(("warning", title, text))
            return FakeBox.yes

        @staticmethod
        def information(parent, title, text, *a, **k):
            FakeBox.calls.append(("info", title, text))
            return 1

        @staticmethod
        def critical(*a, **k): return 1

    viewer.QMessageBox = FakeBox

    def pump(ms):
        end = time.time() + ms / 1000
        while time.time() < end:
            app.processEvents()
            time.sleep(0.004)

    def wait_for(cond, timeout=240.0):
        end = time.time() + timeout
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)
            if cond():
                return True
        return False

    def row_of(path):
        return next((r for r in range(win.table.rowCount()) if win.table.item(r, 0).text() == path), None)

    def select(path):
        win.table.clearSelection()
        win.table.selectionModel().select(win.table.model().index(row_of(path), 0),
                                          QItemSelectionModel.Select | QItemSelectionModel.Rows)

    def tick_all(on=True):
        for v in viewer.ORDER:
            win.checks[v].setChecked(on)

    recs = viewer.load_records()
    by = {k: next(r for r in recs if r["path"] == paths[k]) for k in ("a", "b", "c")}
    worst_first = lambda rs: sorted(rs, key=lambda r: (viewer.SEVERITY.get(r["verdict"], 9), -r["elong"]))
    check("B1 every measured frame is loaded, worst first", len(recs) == 3 and recs == worst_first(recs)
          and all(r["verdict"] in viewer.SEVERITY for r in recs), str([(r["verdict"], round(r["elong"], 3)) for r in recs]))
    win = viewer.MainWindow(recs)
    win.resize(1900, 1000)
    win.show()
    pump(600)
    flagged = sorted(k for k, r in by.items() if r["verdict"] in viewer.DEFAULT_CHECKED)
    check("B2 default ticks list the flagged frames", win.visible_rows() == list(range(len(flagged)))
          and win.shown_label.text() == f"显示 {len(flagged)} / 3", win.shown_label.text())
    counts = {v: sum(1 for r in recs if r["verdict"] == v) for v in viewer.ORDER}
    texts = [win.checks[v].text() for v in viewer.ORDER]
    check("B2 check boxes carry counts", texts == [f"{viewer.short(v)} ({counts[v]})" for v in viewer.ORDER], str(texts))
    check("B2 nothing ticked for the round frames shows no frame (if so) or the first flagged one",
          (win.frame is None) == (not flagged), str(win.frame is not None))
    win.grab().save(os.path.join(HERE, "shot_v2_default.png"))
    tick_all()
    pump(1200)
    check("B2 ticking everything lists all three and shows the first", win.visible_rows() == [0, 1, 2]
          and win.frame is not None and win.frame.path == recs[0]["path"])
    win.grab().save(os.path.join(HERE, "shot_v2_fit.png"))

    saved = json.load(open(viewer.SETTINGS, encoding="utf-8"))
    check("B3 the choice is remembered", saved["verdicts"] == viewer.ORDER, str(saved.get("verdicts")))
    win.checks["正常"].setChecked(False)
    normal = sum(1 for r in recs if r["verdict"] == "正常")
    check("B3 unticking a verdict hides its frames", len(win.visible_rows()) == 3 - normal, win.shown_label.text())
    win.checks["正常"].setChecked(True)
    check("B3 ticking it again brings them back", win.visible_rows() == [0, 1, 2])

    FakeBox.pick = 2                                  # 取消
    win.rescan()
    pump(200)
    check("B4 cancelling the rescan dialog does nothing", win._scan_thread is None and win._scan_dlg is None
          and len(csv_paths()) == 3)

    copy("late")
    FakeBox.pick, FakeBox.calls = 0, []
    win.rescan()
    pump(250)
    if win._scan_dlg is not None:
        win._scan_dlg.grab().save(os.path.join(HERE, "shot_v2_rescan.png"))
    check("B5 rescan runs in the background and finds the new file",
          wait_for(lambda: win._scan_thread is None) and len(csv_paths()) == 4 and len(win.records) == 4,
          f"{len(win.records)} records")
    v_late = win.records[paths["late"]]["verdict"]
    check("B5 list refreshed, current frame kept", win.visible_rows() == [0, 1, 2, 3]
          and win.current_path == recs[0]["path"], str([(win.table.item(r, 1).text(), win.table.item(r, 9).text()[:12]) for r in win.visible_rows()]))
    check("B5 summary dialog shown", any(c[0] == "info" and "新测量 1" in c[2] for c in FakeBox.calls), str(FakeBox.calls[-1])[:90])
    n_late = sum(1 for r in win.records.values() if r["verdict"] == v_late)
    check("B5 check box counts updated", win.checks[v_late].text() == f"{viewer.short(v_late)} ({n_late})", win.checks[v_late].text())

    os.remove(paths["c"])                           # deleted in Explorer while the viewer is open
    check("B6 the list still shows it until the next scan or delete", row_of(paths["c"]) is not None)
    FakeBox.pick, FakeBox.calls = 0, []
    win.rescan()
    check("B6 rescan drops it", wait_for(lambda: win._scan_thread is None) and len(csv_paths()) == 3
          and row_of(paths["c"]) is None and len(win.records) == 3)
    check("B6 summary mentions the pruned row", any(c[0] == "info" and "移除已不存在的记录 1" in c[2] for c in FakeBox.calls), str(FakeBox.calls[-1])[:90])
    win.grab().save(os.path.join(HERE, "shot_v2_after_rescan.png"))

    # GUI delete: the list, the results table and the log must all drop the file
    v_b, e_b = by["b"]["verdict"], by["b"]["elong"]
    win.permanent_box.setChecked(True)
    select(paths["b"])
    FakeBox.calls = []
    win.delete_selected()
    pump(400)
    log = open(viewer.LOG, encoding="utf-8").read()
    check("B7 delete removes the file", not os.path.exists(paths["b"]))
    check("B7 delete removes it from the list", row_of(paths["b"]) is None and paths["b"] not in win.records
          and len(win.visible_rows()) == 2, win.shown_label.text())
    check("B7 delete removes it from scan_results.csv", names["b"] not in csv_paths() and len(csv_paths()) == 2)
    check("B7 deletion logged with its measurements",
          log.splitlines()[0] == viewer.LOG_HEADER and f"\t彻底删除\t{v_b}\t{e_b:.3f}\t" in log and "Test1_" in log,
          log.splitlines()[-1][:80])
    n_b = sum(1 for r in win.records.values() if r["verdict"] == v_b)
    check("B7 counts follow", win.checks[v_b].text() == f"{viewer.short(v_b)} ({n_b})" and win.shown_label.text() == "显示 2 / 2")
    check("B7 moves on to a remaining frame",
          win.current_path in win.records and win.current_path != paths["b"]
          and wait_for(lambda: win.frame is not None and win.frame.path == win.current_path, 10.0),
          os.path.basename(win.current_path))

    os.remove(paths["a"])                           # gone behind the viewer's back
    win.permanent_box.setChecked(False)
    select(paths["a"])
    FakeBox.calls = []
    win.delete_selected()
    pump(400)
    log = open(viewer.LOG, encoding="utf-8").read()
    check("B8 a file that is already gone just leaves the list",
          row_of(paths["a"]) is None and len(csv_paths()) == 1 and "\t已不存在\t" in log, win.statusBar().currentMessage())
    check("B8 the dialog says so beforehand", any("已经不存在" in c[2] for c in FakeBox.calls if c[0] == "warning"))

    FakeBox.yes = 0                                 # answering No
    select(paths["late"])
    win.delete_selected()
    pump(200)
    check("B9 answering No keeps the file, the row and the table",
          os.path.exists(paths["late"]) and row_of(paths["late"]) is not None and len(csv_paths()) == 1)

    tick_all(False)
    check("B10 unticking everything empties the list", win.visible_rows() == [] and win.delete_btn.text() == "删除所选 (0)")
    win.checks[v_late].setChecked(True)
    pump(900)
    check("B10 ticking again brings the frames back and selects one", win.visible_rows() == [0]
          and win.current_path == paths["late"], win.current_path and os.path.basename(win.current_path))
    win.set_zoom(1)
    win.stretch.setValue(60)
    win.close()
    pump(200)
    saved = json.load(open(viewer.SETTINGS, encoding="utf-8"))
    check("B11 stretch, zoom, window layout and data folder are remembered too",
          saved.get("stretch") == 60 and saved.get("zoom") == 1 and len(saved.get("split", [])) == 2
          and isinstance(saved.get("geometry"), str) and os.path.normcase(saved.get("data_root", "")) == os.path.normcase(DATA),
          str({k: v for k, v in saved.items() if k != "geometry"}))
    again = viewer.MainWindow(viewer.load_records())
    checked = [v for v in viewer.ORDER if again.checks[v].isChecked()]
    check("B11 reopening restores them", again.stretch.value() == 60 and again.view.zoom == 1 and checked == [v_late],
          f"stretch {again.stretch.value()}, zoom {again.view.zoom}, ticked {checked}")
    again.deleteLater()
    pump(100)

    # ------------------------------------------------------------ C. the real list, read-only
    review.SCAN, scan_all.ROOT = real_scan, REAL
    os.remove(viewer.SETTINGS)                      # default ticks, as on a first start
    t0 = time.time()
    all_recs = viewer.load_records()
    win = viewer.MainWindow(all_recs)
    t1 = time.time()
    n_flagged = sum(1 for r in all_recs if r["verdict"] in viewer.DEFAULT_CHECKED)
    n_normal = sum(1 for r in all_recs if r["verdict"] == "正常")
    check("C1 the real list opens with the flagged frames only", len(all_recs) == len(table)
          and win.table.rowCount() == n_flagged and win.visible_rows() == list(range(n_flagged)),
          f"{len(all_recs)} frames, {n_flagged} flagged, load + build {t1 - t0:.2f} s")
    tick_all()
    pump(300)
    t2 = time.time()
    check("C1 ticking the rest adds every frame", win.table.rowCount() == len(all_recs)
          and win.visible_rows() == list(range(len(all_recs))) and win.checks["正常"].text() == f"正常 ({n_normal})",
          f"adding {len(all_recs) - n_flagged} rows {t2 - t1:.2f} s")
    win.checks["正常"].setChecked(False)
    check("C1 unticking hides without losing the rows", len(win.visible_rows()) == len(all_recs) - n_normal
          and win.table.rowCount() == len(all_recs))
    tick_all()
    win.show()
    pump(900)
    win.grab().save(os.path.join(HERE, "shot_v2_real.png"))
    win.close()
    pump(200)
    check("C1 the real results table, settings, deletion log and error log were not rewritten",
          all(stamp(os.path.join(PROJECT, f)) == untouched[f] for f in untouched), str(untouched))

    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)} passed, {len(bad)} failed")
    for name, _, detail in bad:
        print("  FAILED:", name, detail)
    app.quit()
    shutil.rmtree(TMP, ignore_errors=True)          # the copies made here
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
