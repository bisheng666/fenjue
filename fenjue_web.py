# -*- coding: utf-8 -*-
"""焚决 · 提示词库（Web 版）

Python 负责：数据读写、文件对话框、剪贴板、打开链接/文件夹
HTML/CSS/JS 负责：全部界面（毛玻璃、圆角、动画）

数据文件与 tkinter 版共用，可直接迁移。
"""
import datetime
import json
import os
import sys
import tempfile
import threading
import time
import webbrowser

try:
    import webview
except ImportError:
    print("缺少 pywebview，请先运行： python -m pip install pywebview")
    sys.exit(1)

APP_NAME = "焚决 · 提示词库"
APP_VER = "2.0"
DEV_NAME = "装杯大王"
DEV_URL = ("https://www.douyin.com/user/"
           "MS4wLjABAAAACh8iYCv6BE5kmCOB4oMgTg87d9hKrikGSmOO2wrvpTY"
           "?from_tab_name=main")

# ---------------------------------------------------------------
# 路径：优先放程序同级，方便绿色版携带
# ---------------------------------------------------------------
IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"


def base_dir():
    """程序所在目录（用户能看到、能写的那一层）。

    macOS 打包成 .app 后，结构是：
        焚决.app/Contents/MacOS/焚决      ← sys.executable
    如果把数据放在 exe 旁边，就等于塞进 .app 里面 ——
    用户根本找不到，而且签名之后可能只读。
    所以 mac 上要往上退两层，回到 .app 所在的目录。
    """
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        if IS_MAC and ".app/Contents/MacOS" in sys.executable.replace("\\", "/"):
            # .../焚决.app/Contents/MacOS/焚决 → .../（.app 所在目录）
            p = exe_dir
            for _ in range(3):          # MacOS → Contents → 焚决.app → 上层
                p = os.path.dirname(p)
            return p
        return exe_dir
    return os.path.dirname(os.path.abspath(__file__))


def web_dir():
    """网页资源目录。
    Windows 目录版：exe 同级的 _internal\\web
    macOS .app     ：.app/Contents/Resources/web（或 Frameworks/web）
    单文件版       ：解包目录 _MEIPASS/web
    """
    if getattr(sys, "frozen", False):
        mei = getattr(sys, "_MEIPASS", None)
        cands = []
        if mei:
            cands.append(os.path.join(mei, "web"))
        # mac .app 里 PyInstaller 可能放 Resources 或 Frameworks
        if IS_MAC:
            exe_dir = os.path.dirname(sys.executable)
            contents = os.path.dirname(exe_dir)          # .../Contents
            cands.append(os.path.join(contents, "Resources", "web"))
            cands.append(os.path.join(contents, "Frameworks", "web"))
        # Windows 目录版
        cands.append(os.path.join(base_dir(), "_internal", "web"))
        cands.append(os.path.join(base_dir(), "web"))
        for c in cands:
            if os.path.isdir(c):
                return c
        return cands[0]
    return os.path.join(base_dir(), "web")


def _pick_data_dir():
    """决定「焚决数据」放哪。

    ★ 关键：不能无脑用 exe 同级目录。
      单文件版 exe 在 E:\\ZM\\ 下，数据在 E:\\ZM\\焚决数据\\；
      换成目录版后 exe 变成 E:\\ZM\\焚决提示词库-Web\\焚决提示词库-Web.exe，
      数据就会跑到 E:\\ZM\\焚决提示词库-Web\\焚决数据\\ —— 用户的 31 条
      提示词就"不见了"。

    查找顺序（先看有没有现成数据，再决定新建在哪）：
      1. 环境变量 FENJUE_DATA 指定
      2. exe 同级的 焚决数据
      3. exe 所在目录的【上一级】的 焚决数据   ← 目录版会命中这里
      4. 都没找到：建在 exe 同级
    """
    env = os.environ.get("FENJUE_DATA")
    if env:
        return env

    here = base_dir()
    cands = [
        os.path.join(here, "焚决数据"),
        os.path.join(os.path.dirname(here), "焚决数据"),
    ]
    for c in cands:
        if os.path.isfile(os.path.join(c, "prompts.json")):
            return c
    # 已有目录但没文件，也算"用户选的位置"
    for c in cands:
        if os.path.isdir(c):
            return c
    return cands[0]


DATA_DIR = _pick_data_dir()
DATA_FILE = os.path.join(DATA_DIR, "prompts.json")
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")

DEBUG = bool(os.environ.get("FENJUE_DEBUG"))
_FAULT_FILE = None
_LOGF = None

# 当前壁纸路径（由前端通过 set_wallpaper 告知，供 /__wallpaper 直通）
WALLPAPER = {"path": ""}

MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".bmp": "image/bmp", ".webp": "image/webp", ".gif": "image/gif",
    ".avif": "image/avif",
}


def _dbg(msg):
    """写日志文件（--windowed 打包后没有控制台，只能落盘）"""
    global _LOGF
    if not DEBUG:
        return
    try:
        if _LOGF is None:
            _LOGF = open(os.path.join(base_dir(), "fenjue-debug.log"),
                         "a", encoding="utf-8", buffering=1)
        # ★ 必须带毫秒时间戳：排查"启动到底卡在哪一步"时，
        #   没有时间戳的日志等于没有日志。
        stamp = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
        _LOGF.write("[%s] %s\n" % (stamp, msg))
    except Exception:
        pass

DEFAULT_CONFIG = {
    "prefix_enabled": False,
    "prefix_text": "",
    "suffix_enabled": False,
    "suffix_text": "",
    "scheme": "default",
    "wallpaper": "",
    "glassBlur": 18,
    "glassAlpha": 55,
    "wpOpacity": 100,
    "lens": 100,          # 折射透镜带强度 %
    "locked": True,       # 列表锁：锁定后不可拖动排序
    "customBg": "#fbfaf8",
    "customFg": "#3a3733",
    "customAccent": "#8fa8c8",
}


def ensure_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def read_json(path, fallback):
    """读 JSON。
    ⚠ 必须用 utf-8-sig：记事本 / PowerShell 写的文件常带 BOM，
      用严格 utf-8 会解析失败 → 配置被静默忽略（壁纸、配色全部丢失）。
      这个坑很难查，所以两种编码都试。"""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with open(path, "r", encoding=enc) as f:
                return json.load(f)
        except FileNotFoundError:
            return fallback
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        except Exception:
            return fallback
    _dbg("read_json 无法解析 %s" % path)
    return fallback


def write_json(path, obj):
    """写 JSON。用 utf-8-sig 之外的无 BOM 编码，
    这样记事本打开也正常，且不会被自己的 read_json 误判。"""
    ensure_dir()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------------------------------------------------------------
# 剪贴板（跨平台，不依赖 tkinter）
# ---------------------------------------------------------------
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def _clipboard_write_win(text):
    """Windows：ctypes 直连 user32/kernel32。

    以前用 tkinter 做这事，代价是打包时必须带上整个 Tcl/Tk
    （69 个 .tcl 文件 + tk86t.dll + tcl86t.dll，约 1.5MB），
    只为调一个 OpenClipboard。
    """
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32

    u32.OpenClipboard.argtypes = [wintypes.HWND]
    u32.OpenClipboard.restype = wintypes.BOOL
    u32.EmptyClipboard.argtypes = []
    u32.EmptyClipboard.restype = wintypes.BOOL
    u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    u32.SetClipboardData.restype = wintypes.HANDLE
    u32.CloseClipboard.argtypes = []
    u32.CloseClipboard.restype = wintypes.BOOL

    k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k32.GlobalAlloc.restype = wintypes.HGLOBAL
    # ★ HGLOBAL 是指针，restype 必须显式声明为 c_void_p。
    #   不声明的话 ctypes 默认按 C int 返回，64 位下会被截断成 32 位，
    #   再 memmove 过去就是写坏内存 —— 表现为"写入返回成功但读回来是脏数据"。
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalUnlock.restype = wintypes.BOOL
    k32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    k32.GlobalFree.restype = wintypes.HGLOBAL

    data = str(text).encode("utf-16-le") + b"\x00\x00"
    n = len(data)

    opened = False
    for _ in range(10):
        if u32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.03)
    if not opened:
        raise RuntimeError("OpenClipboard 失败（剪贴板被占用）")

    try:
        u32.EmptyClipboard()
        h = k32.GlobalAlloc(GMEM_MOVEABLE, n)
        if not h:
            raise RuntimeError("GlobalAlloc 失败")
        p = k32.GlobalLock(h)
        if not p:
            raise RuntimeError("GlobalLock 失败")
        ctypes.memmove(p, data, n)
        k32.GlobalUnlock(h)
        if not u32.SetClipboardData(CF_UNICODETEXT, h):
            raise RuntimeError("SetClipboardData 失败")
        # ★ 成功后内存所有权归系统，不能再 GlobalFree
    finally:
        u32.CloseClipboard()

    return True


def _clipboard_write_mac(text):
    """macOS：用系统自带的 pbcopy。

    pbcopy 是每台 mac 都有的标准命令，不需要任何依赖。
    还能天然处理中文和 emoji —— 它按 UTF-8 收。
    """
    import subprocess
    p = subprocess.run(["pbcopy"], input=str(text).encode("utf-8"),
                       timeout=5, check=False)
    if p.returncode != 0:
        raise RuntimeError("pbcopy 返回码 %d" % p.returncode)


def _clipboard_write_linux(text):
    """Linux：依次尝试 xclip / xsel / wl-copy（Wayland）。"""
    import subprocess
    payload = str(text).encode("utf-8")
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"],
                ["xsel", "--clipboard", "--input"]):
        try:
            p = subprocess.run(cmd, input=payload, timeout=5, check=False)
            if p.returncode == 0:
                return
        except FileNotFoundError:
            continue
    raise RuntimeError("找不到可用的剪贴板工具（xclip / xsel / wl-copy）")


def _clipboard_write(text):
    """按平台分发。改这一处就能支持新系统。"""
    if IS_WIN:
        return _clipboard_write_win(text)
    if IS_MAC:
        return _clipboard_write_mac(text)
    return _clipboard_write_linux(text)


# ---------------------------------------------------------------
# 暴露给 JS 的接口
# ---------------------------------------------------------------
def _find_main_hwnd():
    """找本程序主窗口的 HWND（标题以 APP_NAME 开头）。

    只用来发 WM_CLOSE。刻意不碰 pywebview 的 Window 对象 ——
    那条路上全是跨线程 Control.Invoke，正是死锁的来源。
    """
    if not IS_WIN:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.WinDLL("user32", use_last_error=True)

        EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                                      wintypes.LPARAM)
        u32.EnumWindows.argtypes = [EnumProc, wintypes.LPARAM]
        u32.EnumWindows.restype = wintypes.BOOL
        u32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u32.GetWindowTextLengthW.restype = ctypes.c_int
        u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR,
                                       ctypes.c_int]
        u32.GetWindowTextW.restype = ctypes.c_int
        u32.IsWindowVisible.argtypes = [wintypes.HWND]
        u32.IsWindowVisible.restype = wintypes.BOOL

        found = []

        def cb(hwnd, _):
            if not u32.IsWindowVisible(hwnd):
                return True
            n = u32.GetWindowTextLengthW(hwnd)
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                u32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value.startswith(APP_NAME):
                    found.append(hwnd)
            return True

        u32.EnumWindows(EnumProc(cb), 0)
        return found[0] if found else None
    except Exception as e:
        _dbg("_find_main_hwnd 失败: %r" % (e,))
        return None


class Api:
    def __init__(self):
        self._window = None

    # ---- 数据 ----
    def load(self):
        _dbg("load() 被调用  DATA_FILE=%s" % DATA_FILE)
        try:
            items = read_json(DATA_FILE, None)
            if items is None:
                items = []
            cfg = read_json(CONFIG_FILE, {})
            merged = dict(DEFAULT_CONFIG)
            merged.update(cfg or {})
            _dbg("  items=%d  cfg.wallpaper=%r  cfg.scheme=%r"
                 % (len(items), merged.get("wallpaper"), merged.get("scheme")))
            return {"items": items, "cfg": merged}
        except Exception as e:
            _dbg("  !! load 异常: %r" % (e,))
            raise

    def save_items(self, items):
        try:
            write_json(DATA_FILE, items)
            return True
        except Exception as e:
            print("保存提示词失败:", e)
            return False

    def save_cfg(self, cfg):
        try:
            cur = read_json(CONFIG_FILE, {}) or {}
            cur.update(cfg or {})
            write_json(CONFIG_FILE, cur)
            return True
        except Exception as e:
            print("保存配置失败:", e)
            return False

    # ---- 剪贴板 ----
    def copy(self, text):
        """用 Win32 API 写剪贴板。

        以前是 import tkinter + tk.Tk() 来做这件事 —— 只为写个剪贴板
        就要拉起整个 Tcl/Tk 运行时，打包时被牵连进 69 个 .tcl 文件和
        1.47MB 的 tk86t.dll/tcl86t.dll。改用 ctypes 直连 user32，
        既快又省，还能把 Tcl/Tk 从包里整个剔掉。
        """
        try:
            _clipboard_write(str(text))
            return True
        except Exception as e:
            _dbg("剪贴板失败: %r" % (e,))
            return False

    # ---- 文件对话框 ----
    def open_dialog(self):
        try:
            res = self._window.create_file_dialog(
                webview.OPEN_DIALOG,
                allow_multiple=False,
                file_types=("JSON 备份 (*.json)", "所有文件 (*.*)"))
            if res:
                return res[0] if isinstance(res, (list, tuple)) else res
        except Exception as e:
            print("打开对话框失败:", e)
        return None

    def save_dialog(self, default_name):
        try:
            res = self._window.create_file_dialog(
                webview.SAVE_DIALOG,
                save_filename=default_name,
                file_types=("JSON 备份 (*.json)", "所有文件 (*.*)"))
            if res:
                return res if isinstance(res, str) else res[0]
        except Exception as e:
            print("保存对话框失败:", e)
        return None

    def open_image(self):
        try:
            res = self._window.create_file_dialog(
                webview.OPEN_DIALOG,
                allow_multiple=False,
                file_types=("图片 (*.png;*.jpg;*.jpeg;*.bmp;*.webp;*.gif)",
                            "所有文件 (*.*)"))
            if res:
                return res[0] if isinstance(res, (list, tuple)) else res
        except Exception as e:
            print("选择图片失败:", e)
        return None

    def read_text(self, path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except Exception as e:
            print("读取失败:", e)
            return None

    def write_text(self, path, text):
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            return True
        except Exception as e:
            print("写入失败:", e)
            return False

    # ---- 链接 / 文件夹 ----
    def open_url(self, url):
        try:
            webbrowser.open(url, new=2)
            return True
        except Exception:
            return False

    def open_data_dir(self):
        """在系统文件管理器里打开数据目录（跨平台）。"""
        try:
            ensure_dir()
            if IS_WIN:
                os.startfile(DATA_DIR)                       # noqa: S606
            elif IS_MAC:
                import subprocess
                subprocess.run(["open", DATA_DIR], check=False)
            else:
                import subprocess
                subprocess.run(["xdg-open", DATA_DIR], check=False)
            return True
        except Exception as e:
            _dbg("打开文件夹失败: %r" % (e,))
            return False

    def paths(self):
        ensure_dir()
        return {"prompts": DATA_FILE, "config": CONFIG_FILE,
                "dir": DATA_DIR, "app": APP_NAME, "ver": APP_VER}

    # ---- 壁纸直通（绕开 http→file 的安全限制）----
    def set_wallpaper(self, path):
        """前端告知当前壁纸路径，之后 /__wallpaper 会把它作为图片输出"""
        try:
            WALLPAPER["path"] = (path or "").strip()
            _dbg("set_wallpaper -> %r" % WALLPAPER["path"])
            return True
        except Exception as e:
            _dbg("set_wallpaper 失败: %r" % (e,))
            return False

    def wallpaper_url(self):
        """返回可直接放进 CSS background-image 的地址"""
        return "/__wallpaper?t=%d" % int(time.time() * 1000)

    # ---- 无边框窗口操作 ----
    # 注意：frameless 窗口的样式里没有 WS_THICKFRAME，也没有标题栏，
    # 所以"拖动窗口"和"拉伸边缘"都必须由前端发起、Python 执行。
    def win_state(self):
        """返回窗口位置/尺寸/是否最大化，供前端计算拖动与拉伸"""
        try:
            w = self._window
            return {"x": int(w.x), "y": int(w.y),
                    "w": int(w.width), "h": int(w.height),
                    "max": bool(getattr(self, "_maxed", False))}
        except Exception as e:
            _dbg("win_state 失败: %r" % (e,))
            return None

    def win_move(self, x, y):
        """把窗口移动到屏幕坐标 (x, y)"""
        try:
            if getattr(self, "_maxed", False):
                return False          # 最大化状态下不允许拖
            self._window.move(int(x), int(y))
            return True
        except Exception as e:
            _dbg("win_move 失败: %r" % (e,))
            return False

    def win_resize(self, w, h, anchor):
        """按锚点方向拉伸窗口。
        anchor 取值：nw / n / ne / w / e / sw / s / se（与 CSS 的光标方向一致）。
        锚点决定哪条边固定不动 —— 例如拖右边(e)时左边固定，所以锚点在西(WEST)。

        注意 FixPoint 是位标志：NORTH=1 WEST=2 EAST=4 SOUTH=8。
        默认值是 NORTH|WEST（左上固定），所以"按方向传"会解析错，
        必须把每一档都算清楚再传。
        """
        try:
            if getattr(self, "_maxed", False):
                return False
            from webview.window import FixPoint
            w = int(max(820, min(6000, w)))      # 与 min_size 保持一致
            h = int(max(560, min(4000, h)))
            a = (anchor or "se").strip().lower()

            # 固定边 = 与拖动方向相反的那一侧
            fix_left   = "e" in a       # 往右拉 → 左边固定
            fix_right  = "w" in a       # 往左拉 → 右边固定
            fix_top    = "s" in a       # 往下拉 → 上边固定
            fix_bottom = "n" in a       # 往上拉 → 下边固定

            # 只拉一边时，另一轴默认固定左侧/顶部
            if not fix_left and not fix_right:
                fix_left = True
            if not fix_top and not fix_bottom:
                fix_top = True

            fp = FixPoint(0)
            if fix_left:
                fp |= FixPoint.WEST
            if fix_right:
                fp |= FixPoint.EAST
            if fix_top:
                fp |= FixPoint.NORTH
            if fix_bottom:
                fp |= FixPoint.SOUTH

            self._window.resize(w, h, fp)
            return True
        except Exception as e:
            _dbg("win_resize 失败: %r" % (e,))
            return False

    def win_minimize(self):
        try:
            self._window.minimize()
            return True
        except Exception as e:
            _dbg("win_minimize 失败: %r" % (e,))
            return False

    def win_toggle_max(self):
        """最大化 / 还原，返回切换后的状态（True = 已最大化）"""
        try:
            if getattr(self, "_maxed", False):
                self._window.restore()
                self._maxed = False
            else:
                self._window.maximize()
                self._maxed = True
            return self._maxed
        except Exception as e:
            _dbg("win_toggle_max 失败: %r" % (e,))
            return getattr(self, "_maxed", False)

    def win_toggle_fullscreen(self):
        try:
            self._window.toggle_fullscreen()
            return True
        except Exception as e:
            _dbg("win_toggle_fullscreen 失败: %r" % (e,))
            return False

    def win_close(self):
        """关闭窗口。

        ★ 用 Win32 的 WM_CLOSE，而不是 window.destroy()。

        destroy() 内部是 `Control.Invoke(_close)` —— 同步切到 UI 线程并
        等它返回；而 _close() 里又会 `Application.Exit()` 把消息循环停掉。
        那个 Invoke 就永远等不到返回，窗口立刻"未响应"，点关闭关不掉，
        只能去任务管理器强杀 —— 也就是"用完了关不掉，只能重开一遍"。

        发 WM_CLOSE 是纯 Windows 消息，走 WinForms 自己的关闭流程
        （FormClosing → on_close → Application.Exit），全程都在 UI 线程里，
        没有任何跨线程等待，所以不会死锁。
        """
        if IS_WIN:
            try:
                hwnd = _find_main_hwnd()
                if hwnd:
                    import ctypes
                    u32 = ctypes.WinDLL("user32", use_last_error=True)
                    u32.PostMessageW.argtypes = [ctypes.c_void_p,
                                                 ctypes.c_uint,
                                                 ctypes.c_void_p,
                                                 ctypes.c_void_p]
                    u32.PostMessageW.restype = ctypes.c_int
                    u32.IsWindow.argtypes = [ctypes.c_void_p]
                    u32.IsWindow.restype = ctypes.c_int
                    u32.PostMessageW(hwnd, 0x0010, None, None)   # WM_CLOSE
                    _dbg("win_close: 已发送 WM_CLOSE")

                    # ★ 看门狗：窗口 3 秒内没消失就硬退。
                    #   WebView2 偶尔会把关闭流程拖住十几秒，用户看到的
                    #   就是"点了关闭没反应"。数据每次编辑都已落盘，
                    #   硬退不丢东西，代价只是下次启动多花点时间重建缓存。
                    def _force():
                        time.sleep(3.0)
                        try:
                            if u32.IsWindow(hwnd):
                                _dbg("win_close: 3 秒仍未关闭，强制结束")
                                os._exit(0)
                        except Exception:
                            pass

                    threading.Thread(target=_force, daemon=True).start()
                    return True
            except Exception as e:
                _dbg("win_close 发送 WM_CLOSE 失败: %r" % (e,))

        # 兜底（非 Windows / 没找到窗口）：异步 destroy
        def _later():
            time.sleep(0.35)
            try:
                self._window.destroy()
            except Exception as e:
                _dbg("win_close 兜底 destroy 失败: %r" % (e,))

        try:
            threading.Thread(target=_later, daemon=True).start()
            return True
        except Exception as e:
            _dbg("win_close 失败: %r" % (e,))
            return False


# ---------------------------------------------------------------
# 本地 HTTP 服务
# 直接 file:// 打开会有两个坑：
#   1) 相对路径的图片/脚本在部分内核下被拒
#   2) localStorage 在 file:// 下受限、fetch 不可用
# 所以内部起一个只绑 127.0.0.1 的静态服务，端口随机，仅本机可访问。
# ---------------------------------------------------------------
import http.server
import socketserver
import threading
import functools


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        if DEBUG:
            _dbg("HTTP " + (fmt % args))

    def log_error(self, fmt, *args):
        # 404 之类一定要记下来，否则打包后黑屏无从排查
        _dbg("HTTP-ERR " + (fmt % args))

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    # ★ 首页注入初始数据。
    #   之前靠前端异步等 pywebview 桥就绪再调 load()，但 pywebview 会在
    #   桥还是【空对象】时就派发 pywebviewready，前端容易误判而静默回落
    #   localStorage —— 表现就是"配置读不到、壁纸不显示"。
    #   改成由 Python 在返回 HTML 时把数据以同步脚本注入，彻底消除竞态。
    def do_GET(self):
        path = self.path.split("?")[0]
        if path.startswith("/__wallpaper"):
            return self._serve_wallpaper()
        if path in ("/", "/index.html"):
            return self._serve_index()
        return super().do_GET()

    def do_HEAD(self):
        path = self.path.split("?")[0]
        if path.startswith("/__wallpaper"):
            return self._serve_wallpaper(head_only=True)
        return super().do_HEAD()

    def _serve_index(self):
        # 这是"窗口出现"到"页面真正开始加载"的分界点。
        # 记下来才能区分：用户看到的空白是窗口刚建好，还是页面还没来。
        _startup_log("页面请求 index.html")
        try:
            with open(os.path.join(self.directory, "index.html"),
                      "r", encoding="utf-8") as f:
                html = f.read()
            items = read_json(DATA_FILE, [])
            if not isinstance(items, list):
                items = []
            cfg = dict(DEFAULT_CONFIG)
            cfg.update(read_json(CONFIG_FILE, {}) or {})
            boot = json.dumps(
                {
                    "items": items, "cfg": cfg, "api": True,
                    # ★ 前端要知道自己在哪个系统上：
                    #   Windows → 无边框 + 自绘标题栏 + 自绘窗口按钮
                    #   macOS   → 原生标题栏（红绿灯），隐藏自绘那些
                    "platform": "win" if IS_WIN else ("mac" if IS_MAC else "linux"),
                    "customChrome": bool(IS_WIN),   # 只有 Windows 用自绘窗口
                },
                ensure_ascii=False)
            # 放在所有脚本之前，app.js 一执行就能同步拿到
            tag = ('<script id="__boot_data__" type="application/json">'
                   + boot.replace("</", "<\\/") + "</script>")
            if "</head>" in html:
                html = html.replace("</head>", tag + "\n</head>", 1)
            else:
                html = tag + html
            data = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            _dbg("首页已注入初始数据: items=%d wallpaper=%r"
                 % (len(items), cfg.get("wallpaper")))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            _dbg("注入首页失败: %r" % (e,))
            return super().do_GET()

    def _serve_wallpaper(self, head_only=False):
        path = WALLPAPER["path"]
        try:
            if not path or not os.path.isfile(path):
                self.send_error(404, "no wallpaper")
                return
            ext = os.path.splitext(path)[1].lower()
            ctype = MIME.get(ext, "application/octet-stream")
            size = os.path.getsize(path)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            _dbg("壁纸直通 %s (%d 字节, %s)" % (path, size, ctype))
            if head_only:
                return
            with open(path, "rb") as f:
                while True:
                    chunk = f.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            _dbg("壁纸直通失败: %r" % (e,))
            try:
                self.send_error(500, "wallpaper error")
            except Exception:
                pass


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def start_server(directory):
    handler = functools.partial(_QuietHandler, directory=directory)
    httpd = _Server(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, port


# ---------------------------------------------------------------
# 单实例
#
# ★ 为什么必须有这一段：
#   程序把 WebView2 的用户数据目录固定成 exe 同级的「缓存\EBWebView」。
#   这个目录是【独占】的 —— 一个进程占着，另一个进程就初始化不起来。
#   于是第二个实例的窗口虽然会冒出来，但 WebView2 永远起不来，
#   UI 线程直接死锁，Windows 判定「无响应」。
#   用户看到的就是：打开后一直转圈，关掉再开一遍才能用。
#
#   而它特别容易被触发：第一次双击后界面要 2~3 秒才出来，
#   用户以为没点到、又双击了一次 —— 第二个实例就死在那儿了。
#
#   解决办法只有两个：要么单实例（这里），要么每个实例各用一份 profile。
#   选单实例：只留一个窗口，第二次双击 = 把已有窗口调到前面。
# ---------------------------------------------------------------
MUTEX_NAME = "FenjuePromptLibraryWeb.SingleInstance.v2"
_MUTEX_HANDLE = None
_LOCK_FILE = None


def acquire_single_instance():
    """尝试占住「唯一实例」的位置。

    返回 True  = 我是第一个，可以继续启动。
    返回 False = 已经有一个在跑，本进程应该退出。
    """
    global _MUTEX_HANDLE, _LOCK_FILE
    if IS_WIN:
        try:
            import ctypes
            from ctypes import wintypes
            # ★ 必须 use_last_error=True，否则 GetLastError 会被 ctypes
            #   自己的中间调用覆盖掉，拿到的错误码不可信。
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL,
                                         wintypes.LPCWSTR]
            k32.CreateMutexW.restype = wintypes.HANDLE
            h = k32.CreateMutexW(None, False, MUTEX_NAME)
            if not h:
                _dbg("CreateMutexW 失败，跳过单实例检查")
                return True
            # ★ 句柄必须一直持有：一旦释放，锁就没了，后面拦不住第二个实例。
            _MUTEX_HANDLE = h
            return ctypes.get_last_error() != 183      # ERROR_ALREADY_EXISTS
        except Exception as e:
            _dbg("单实例检查异常: %r" % (e,))
            return True

    # macOS / Linux：用文件锁
    try:
        import fcntl
        p = os.path.join(tempfile.gettempdir(), MUTEX_NAME + ".lock")
        _LOCK_FILE = open(p, "a+")
        fcntl.flock(_LOCK_FILE.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except Exception:
        return False


def focus_existing_window(timeout=12.0):
    """把已经在跑的那个窗口调到最前。

    ★ 超时为什么给到 12 秒：
      第一次双击后，窗口要 1~3 秒才建出来。用户往往以为没点中，
      于是又点一次 —— 那个进程会走到这里。如果只等 3 秒就放弃退出，
      用户看到的仍然是"怎么点都没反应"，只能继续连点。
      给足 12 秒，保证"补的那一下"一定能把即将出现的窗口拉到前台。
    """
    if not IS_WIN:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.WinDLL("user32", use_last_error=True)

        EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                                      wintypes.LPARAM)
        # ★ 64 位下 HWND 是指针，argtypes 不声明就会按 int 截断，
        #   枚举出来的句柄全是无效值。
        u32.EnumWindows.argtypes = [EnumProc, wintypes.LPARAM]
        u32.EnumWindows.restype = wintypes.BOOL
        u32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u32.GetWindowTextLengthW.restype = ctypes.c_int
        u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR,
                                       ctypes.c_int]
        u32.GetWindowTextW.restype = ctypes.c_int
        u32.IsWindowVisible.argtypes = [wintypes.HWND]
        u32.IsWindowVisible.restype = wintypes.BOOL
        u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u32.ShowWindow.restype = wintypes.BOOL
        u32.SetForegroundWindow.argtypes = [wintypes.HWND]
        u32.SetForegroundWindow.restype = wintypes.BOOL
        u32.BringWindowToTop.argtypes = [wintypes.HWND]
        u32.BringWindowToTop.restype = wintypes.BOOL
        u32.GetForegroundWindow.restype = wintypes.HWND
        u32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND, ctypes.POINTER(ctypes.c_uint32)]
        u32.GetWindowThreadProcessId.restype = ctypes.c_uint32
        u32.AttachThreadInput.argtypes = [ctypes.c_uint32,
                                          ctypes.c_uint32,
                                          wintypes.BOOL]
        u32.AttachThreadInput.restype = wintypes.BOOL

        def activate(h):
            """把窗口强制拉到前台。

            ★ 只调 SetForegroundWindow 是不够的。
              Windows 有"防焦点窃取"：后台进程调用它会被静默忽略，
              窗口只会在任务栏闪一下、不会真的前置 —— 用户看到的就是
              "我点了啊，怎么还是不出来"，于是继续连点。
              必须先把自己线程的输入队列附加到当前前台线程和目标窗口
              线程上，系统才认可这次焦点切换。
            """
            try:
                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                cur = int(k32.GetCurrentThreadId())
                fg = u32.GetForegroundWindow()
                fg_tid = u32.GetWindowThreadProcessId(fg, None) if fg else 0
                tg_tid = u32.GetWindowThreadProcessId(h, None)
                attached = []
                try:
                    for tid in (fg_tid, tg_tid):
                        if tid and tid != cur:
                            if u32.AttachThreadInput(cur, tid, True):
                                attached.append(tid)
                    u32.ShowWindow(h, 9)          # SW_RESTORE
                    u32.BringWindowToTop(h)
                    u32.SetForegroundWindow(h)
                finally:
                    for tid in attached:
                        u32.AttachThreadInput(cur, tid, False)
            except Exception as e:
                _dbg("activate 失败: %r" % (e,))

        def find():
            hits = []

            def cb(hwnd, _):
                if not u32.IsWindowVisible(hwnd):
                    return True
                n = u32.GetWindowTextLengthW(hwnd)
                if n > 0:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    u32.GetWindowTextW(hwnd, buf, n + 1)
                    if buf.value.startswith(APP_NAME):
                        hits.append(hwnd)
                return True

            u32.EnumWindows(EnumProc(cb), 0)
            return hits

        # 第一个实例可能还在启动（窗口还没建出来），给它几秒钟
        t0 = time.time()
        while time.time() - t0 < timeout:
            hits = find()
            if hits:
                for h in hits:
                    activate(h)
                return True
            time.sleep(0.15)
        return False
    except Exception as e:
        _dbg("激活已有窗口失败: %r" % (e,))
        return False


def _startup_log(msg):
    """启动/关闭时间线，永远写盘（不看 DEBUG）。

    ★ 为什么必须无条件写：
      "重启后第一次打开卡住"这类问题，用户没法在卡住的当下导出日志，
      事后又什么都留不下。有了这条时间线，至少能区分
      "根本没起来" / "起来了但窗口很久不响应" / "正常"，以及差多少毫秒。
      文件超过 200KB 就重开，不会无限增长。
    """
    try:
        p = os.path.join(base_dir(), "fenjue-startup.log")
        if os.path.isfile(p) and os.path.getsize(p) > 200 * 1024:
            os.remove(p)
        with open(p, "a", encoding="utf-8") as f:
            f.write("%s  %s\n" % (
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                msg))
    except Exception:
        pass


# ---------------------------------------------------------------
def main():
    t0 = time.time()
    ensure_dir()
    _startup_log("=== 启动 ===  frozen=%s" % getattr(sys, "frozen", False))

    # ★ 卡死现场自动留证：每 5 秒把所有线程的调用栈 dump 到
    #   fenjue-stacks.log，只在前 120 秒开（启动期最容易出问题）。
    #   设 FENJUE_NOFAULT=1 可以关掉。
    #
    #   注意：这里【不能】提前 import webview.platforms.edgechromium
    #   去 patch clear_user_data —— 那会过早初始化 .NET/CLR，
    #   反而改变 pywebview 的初始化顺序。补丁挪到窗口 shown 之后再打。
    if not os.environ.get("FENJUE_NOFAULT"):
        global _FAULT_FILE
        try:
            import faulthandler
            _FAULT_FILE = open(os.path.join(base_dir(), "fenjue-stacks.log"),
                               "w", encoding="utf-8", buffering=1)
            faulthandler.dump_traceback_later(5, repeat=True,
                                              file=_FAULT_FILE)
            # ★ Timer 必须是 daemon，否则它会吊住进程不让退出
            _ft = threading.Timer(
                120, faulthandler.cancel_dump_traceback_later)
            _ft.daemon = True
            _ft.start()
        except Exception as e:
            _startup_log("faulthandler 启用失败: %r" % (e,))

    # ★ 先抢单实例，再碰任何窗口/WebView2 资源。
    if not acquire_single_instance():
        _dbg("已有实例在运行 → 激活它，本进程退出")
        ok = focus_existing_window()
        print("焚决已经在运行了。" + ("" if ok else "（没找到窗口，可能正在启动）"))
        return

    root = web_dir()
    index = os.path.join(root, "index.html")
    _dbg("=== 启动 ===")
    _dbg("frozen     = %s" % getattr(sys, "frozen", False))
    _dbg("base_dir   = %s" % base_dir())
    _dbg("web_dir    = %s" % root)
    _dbg("web 存在   = %s" % os.path.isdir(root))
    if os.path.isdir(root):
        for n in sorted(os.listdir(root)):
            _dbg("   %-16s %8d" % (n, os.path.getsize(os.path.join(root, n))
                                   if os.path.isfile(os.path.join(root, n)) else -1))
    _dbg("index 存在 = %s" % os.path.isfile(index))

    if not os.path.isfile(index):
        _dbg("!! 找不到 index.html，退出")
        print("找不到网页资源:", index)
        sys.exit(1)

    httpd, port = start_server(root)
    url = "http://127.0.0.1:%d/index.html" % port
    _dbg("服务地址 = %s" % url)
    print("界面地址:", url)
    print("数据目录:", DATA_DIR)

    api = Api()
    # ★ 窗口风格按平台分：
    #   Windows —— 无边框 + 自绘标题栏和窗口按钮（很 Windows 风格的定制）
    #   macOS   —— 用【原生标题栏】。Mac 用户习惯左上角红黄绿三个按钮，
    #              自己画一套反而别扭；而且 .app 拖拽/全屏交给系统更稳。
    #   Linux   —— 同样用原生标题栏。
    use_custom_chrome = IS_WIN and not bool(os.environ.get("FENJUE_CHROME"))
    window = webview.create_window(
        "%s v%s" % (APP_NAME, APP_VER),
        url=url,
        js_api=api,
        width=1060, height=740,
        min_size=(820, 560),
        background_color="#fbfaf8",
        text_select=True,
        frameless=use_custom_chrome,
        easy_drag=False,
    )
    _dbg("窗口风格: %s" % ("自绘(无边框)" if use_custom_chrome else "原生标题栏"))
    api._window = window
    _dbg("窗口已创建，进入 start()")

    # 窗口真正显示之后：
    #   ① 记下启动耗时（判断"慢"还是"卡死"的关键数据）
    #   ② 打补丁禁止关闭时 rmtree 缓存目录
    #      —— 必须等 edgechromium 已导入后再打，否则会提前初始化 .NET
    def _on_shown():
        try:
            _startup_log("窗口 shown，耗时 %.0f ms"
                         % ((time.time() - t0) * 1000))
        except Exception:
            pass
        try:
            from webview.platforms.edgechromium import EdgeChrome
            EdgeChrome.clear_user_data = lambda self: None
            _startup_log("已禁用 clear_user_data（保留缓存）")
        except Exception as e:
            _startup_log("禁用 clear_user_data 失败: %r" % (e,))

    try:
        window.events.shown += _on_shown
    except Exception as e:
        _startup_log("注册 shown 事件失败: %r" % (e,))

    # ★ 窗口一关就尽快退出进程。
    #
    #   实测：窗口 350ms 就消失了，但进程还要挂 7~8 秒做收尾
    #   （WebView2 浏览器进程退出 + Python 清理）。这 7 秒里单实例锁
    #   一直被占着 —— 用户关掉窗口后想马上再打开，新进程就被这把锁
    #   挡住，白等 12 秒后静默退出，表现就是"点了没反应、打不开"。
    #
    #   数据在每次编辑时就已经落盘，提前退出不会丢东西；
    #   留 0.6 秒是给 WebView2 把缓存写回磁盘的时间。
    def _on_closed():
        _startup_log("窗口已关闭，0.6 秒后退出进程")

        def _exit():
            time.sleep(0.6)
            os._exit(0)

        th = threading.Thread(target=_exit, daemon=True)
        th.start()

    try:
        window.events.closed += _on_closed
    except Exception as e:
        _startup_log("注册 closed 事件失败: %r" % (e,))

    # WebView2 的用户数据目录默认写 %APPDATA%\pywebview，时间久了会攒到几百 MB。
    # 固定到程序自己的目录（便携 + 换机器能一起带走）。
    try:
        storage = os.path.join(base_dir(), "缓存")
        os.makedirs(storage, exist_ok=True)
    except Exception:
        storage = None
    _dbg("storage_path = %r" % (storage,))

    # ★ private_mode 千万不要动，保持 pywebview 的默认值 True。
    #   有两点是实测踩出来的：
    #   1) 改成 False（持久化 profile）后，WebView2 要初始化整份用户数据
    #      （组件、扩展、服务全都要建），UI 线程会被堵住十秒以上，
    #      Windows 直接判定"无响应"——比它要治的毛病更严重。
    #   2) 私用模式确实会在关闭时把 profile 目录 rmtree 掉，
    #      导致下次启动要从零重建、慢一点；但那是"慢"，不是"卡死"，
    #      二者之间宁可要慢。真正让用户卡死的是双实例抢目录，
    #      那个已经用上面的单实例锁从根上解决了。
    _startup_log("准备 webview.start，耗时 %.0f ms"
                 % ((time.time() - t0) * 1000))
    try:
        webview.start(debug=DEBUG, storage_path=storage)
    except TypeError:
        # 老版本 pywebview 不认 storage_path，退回默认
        _dbg("storage_path 不被支持，改用默认")
        webview.start(debug=DEBUG)
    except Exception:
        # ★ 这里绝对不能静默吞掉。
        #   打包成 --windowed 后没有控制台，一旦在这里吞掉异常，
        #   用户看到的就是"双击一下、窗口没出来"，而日志里一片空白。
        #   所以：不管 DEBUG 开没开，异常都要落一个 fenjue-error.log。
        import traceback
        msg = traceback.format_exc()
        _dbg("webview.start 异常:\n" + msg)
        try:
            with open(os.path.join(base_dir(), "fenjue-error.log"),
                      "a", encoding="utf-8") as f:
                f.write(datetime.datetime.now().isoformat(timespec="seconds")
                        + "\n" + msg + "\n")
        except Exception:
            pass
        try:
            print(msg, file=sys.stderr)
        except Exception:
            pass
    finally:
        _dbg("=== 退出 ===")
        try:
            httpd.shutdown()
        except Exception:
            pass


if __name__ == "__main__":
    main()
