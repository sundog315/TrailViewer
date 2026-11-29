# -*- coding: utf-8 -*-
"""
Build the standalone Windows program (the target machine needs no Python).

    打包.bat            (or: python build_exe.py)

1. A minimal build environment holding exactly the libraries the tools use,
   pinned to the versions they were tested with, lives under
   %LOCALAPPDATA%\\AstroTrailFilter\\buildenv. It is created the first time
   (about 550 MB, a few minutes of downloads) and reused afterwards. It has to
   sit under an ASCII-only path: the pip build of PyQt5 mangles its own
   location when that contains non-ASCII characters - as this project's
   folder does - and then neither the viewer nor PyInstaller finds Qt's
   plugins. Building straight from the Anaconda base environment works too,
   but drags in 1.2 GB of unrelated packages and takes 15 minutes.
2. PyInstaller, one-folder mode without a console window, from that
   environment.
3. The result goes to dist\\拖尾查看器\\ with a short guide next to the exe,
   the packaged program's own self-test is run on it, and a zip is written
   next to it for carrying elsewhere.
"""
import os
import shutil
import subprocess
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD_ROOT = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "AstroTrailFilter")
BUILD_ENV = os.path.join(BUILD_ROOT, "buildenv")
PY = os.path.join(BUILD_ENV, "Scripts", "python.exe")
PIP_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"     # fast in China; plain PyPI is tried if it fails
PINS = [                                                  # the versions of the Anaconda install the tools were tested on
    "pyinstaller==6.18.0", "pyinstaller-hooks-contrib==2026.0", "numpy==1.26.4", "scipy==1.11.1",
    "pandas==2.0.3", "astropy==5.2.2", "pillow==9.4.0", "PyQt5==5.15.7", "PyQt5-Qt5==5.15.2",
    "PyQt5-sip==12.11.0", "Send2Trash==1.8.0", "PyYAML==6.0", "python-dateutil==2.8.2",
    "pytz==2023.3.post1", "tzdata==2023.3", "packaging==23.1",
]
IMPORTS = ("import PyInstaller, numpy, scipy.optimize, scipy.ndimage, scipy.sparse, pandas, astropy.io.fits, "
           "PIL, send2trash, PyQt5.QtCore, PyQt5.QtGui, PyQt5.QtWidgets")
NAME = "TrailViewer"          # PyInstaller builds under this ASCII name ...
OUT_NAME = "拖尾查看器"        # ... the folder and the exe are renamed afterwards
DIST = os.path.join(HERE, "dist")
PROGRAM = os.path.join(DIST, OUT_NAME)
ZIP = os.path.join(DIST, OUT_NAME + "_Win64.zip")

GUIDE = f"""{OUT_NAME} — 天文照片拖尾筛查工具（免安装，目标电脑不需要装 Python）

运行：双击 {OUT_NAME}.exe。适用于 64 位 Windows 10 / 11。

第一次运行会让你选择存放 FITS 文件的文件夹（可以是移动硬盘或网络盘），然后把这个文件夹里的照片
全部测量一遍：每张约 5 秒，可以点"取消"中断，之后点"重新扫描"会接着做。
以后再启动不会重复询问。换盘符也没关系：扫描结果里记的是相对路径，同一批数据换个盘符能直接认出来。

程序只在自己所在的文件夹里保存文件：
    scan_results.csv      测量结果表
    headers.csv           文件清单
    viewer_settings.json  你的设置（勾选的判定、拉伸、窗口布局、数据文件夹）
    deleted_log.txt       删除记录
所以整个文件夹可以随意挪动。把 {OUT_NAME} 文件夹和 FITS 数据一起拷到另一台电脑，
连同 scan_results.csv 一起带过去，就不必重新测量。

删除的文件默认进回收站（可以恢复）；勾选"彻底删除"才真正删除。

自检：在命令提示符里运行
    {OUT_NAME}.exe --selftest
结果写在同一个文件夹的 selftest_report.txt，最后一行是 RESULT: all steps passed 表示正常。

如果 Windows 弹出"已保护你的电脑"，点"更多信息"，再点"仍要运行"。
"""
GUIDE_NAME = "使用说明.txt"
OURS = {NAME + ".exe", OUT_NAME + ".exe", GUIDE_NAME, "selftest_report.txt", "_internal"}   # what a build puts there


def run(cmd, **kw):
    print(">", " ".join(str(c) for c in cmd[:6]), "..." if len(cmd) > 6 else "", flush=True)
    return subprocess.run([str(c) for c in cmd], **kw)


def ensure_env():
    """The build environment, created on first use."""
    if not BUILD_ROOT.isascii():
        sys.exit(f"The build environment must live under an ASCII-only path, but {BUILD_ROOT} is not.\n"
                 "Set LOCALAPPDATA accordingly, or edit BUILD_ROOT in this script.")
    fresh = not os.path.exists(PY)
    if fresh:
        run([sys.executable, "-m", "venv", BUILD_ENV], check=True)
    if not fresh and run([PY, "-c", IMPORTS]).returncode == 0:
        return
    base = [PY, "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:"]
    for index in (PIP_INDEX, None):
        cmd = base + (["-i", index] if index else []) + PINS
        if run(cmd).returncode == 0:
            break
        print("  ... retrying with the other package index", flush=True)
    else:
        sys.exit("could not install the build libraries (no network?)")
    run([PY, "-c", IMPORTS], check=True)


def build():
    shutil.rmtree(os.path.join(DIST, NAME), ignore_errors=True)
    shutil.rmtree(os.path.join(HERE, "build"), ignore_errors=True)
    run([PY, "-X", "utf8", "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
         "--name", NAME, "--paths", ".", "--distpath", DIST, "--workpath", "build", "--specpath", ".",
         "--log-level", "WARN", "viewer.py"], check=True, cwd=HERE)
    shutil.rmtree(os.path.join(HERE, "build"), ignore_errors=True)     # intermediates


def finish():
    """Chinese names for the folder and the exe, plus the guide. Anything the
    program itself wrote into an earlier program folder (results table,
    settings, deletion log) is carried over: someone may have run it there."""
    keep = []
    if os.path.isdir(PROGRAM):
        keep = [f for f in os.listdir(PROGRAM) if f not in OURS]
    parking = os.path.join(DIST, "_kept files")
    shutil.rmtree(parking, ignore_errors=True)
    os.makedirs(parking)
    for f in keep:
        shutil.move(os.path.join(PROGRAM, f), os.path.join(parking, f))
    shutil.rmtree(PROGRAM, ignore_errors=True)
    os.replace(os.path.join(DIST, NAME), PROGRAM)
    exe = os.path.join(PROGRAM, OUT_NAME + ".exe")
    os.replace(os.path.join(PROGRAM, NAME + ".exe"), exe)
    for f in keep:                                    # back into the new program folder
        shutil.move(os.path.join(parking, f), os.path.join(PROGRAM, f))
    os.rmdir(parking)
    if keep:
        print("kept from the previous program folder:", ", ".join(keep))
    with open(os.path.join(PROGRAM, GUIDE_NAME), "w", encoding="utf-8-sig") as f:     # BOM: Notepad shows it right
        f.write(GUIDE)
    return exe


def selftest(exe):
    """Run the packaged program's own check on it."""
    sys.path.insert(0, HERE)
    import scan_all
    data = scan_all.ROOT if os.path.isdir(scan_all.ROOT) else None
    if data is None:
        print("self-test skipped: the default data folder does not exist on this machine")
        return True
    report = os.path.join(PROGRAM, "selftest_report.txt")
    if os.path.exists(report):
        os.remove(report)
    t0 = time.time()
    run([exe, "--selftest", data], timeout=900)
    ok = False
    if os.path.exists(report):
        text = open(report, encoding="utf-8").read()
        print(text)
        ok = text.rstrip().endswith("RESULT: all steps passed")
        os.remove(report)                     # not part of the deliverable
    print(f"self-test {'passed' if ok else 'FAILED'} in {time.time() - t0:.0f} s")
    return ok


def make_zip():
    """dist/<name>_Win64.zip holding the program folder, for carrying it elsewhere."""
    if os.path.exists(ZIP):
        os.remove(ZIP)
    t0 = time.time()
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED) as z:
        for dp, _, files in os.walk(PROGRAM):
            for f in sorted(files):
                path = os.path.join(dp, f)
                z.write(path, os.path.relpath(path, DIST))
    print(f"{ZIP}   {os.path.getsize(ZIP) / 1048576:.0f} MB   ({time.time() - t0:.0f} s)")


def size_of(folder):
    return sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(folder) for f in fs) / 1048576


def main():
    t0 = time.time()
    ensure_env()
    build()
    exe = finish()
    ok = selftest(exe)
    make_zip()
    print(f"\nprogram: {PROGRAM}   ({size_of(PROGRAM):.0f} MB, {os.path.getsize(exe) / 1048576:.0f} MB exe)"
          f"\nbuild environment: {BUILD_ENV}   ({size_of(BUILD_ENV):.0f} MB, kept for the next build)"
          f"\ntotal {time.time() - t0:.0f} s")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
