# -*- coding: utf-8 -*-
"""
DGUT 校园网连接助手 (GUI)
- 双击打开: 显示网络状态, 自动开启后台守护, 支持手动登录、双模式断网测试与开机自启
- 守护逻辑复用 campus_login.py
"""
import ctypes
import os
import sys
import threading
import tkinter as tk
from tkinter import ttk, messagebox

# 配置与日志目录由核心模块统一决定: 源码运行用脚本目录, exe 运行用 exe 所在目录
BASE_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_SCRIPT_DIR)

import campus_login as core  # noqa: E402

BASE_DIR = core.BASE_DIR
APP_TITLE = "DGUT 校园网助手"

# 调色板: 浅色卡片风格
C_BG = "#F4F6FA"
C_CARD = "#FFFFFF"
C_BORDER = "#E2E8F0"
C_TEXT = "#0F172A"
C_SUB = "#64748B"
C_MUTED = "#94A3B8"
C_PRIMARY = "#2563EB"
C_PRIMARY_HOVER = "#1D4ED8"
C_BTN = "#F8FAFC"
C_BTN_HOVER = "#EFF6FF"
C_BTN_BORDER = "#CBD5E1"
C_OK_BG = "#DCFCE7"
C_OK_FG = "#15803D"
C_ERR_BG = "#FEE2E2"
C_ERR_FG = "#B91C1C"
C_WAIT_BG = "#E2E8F0"
C_WAIT_FG = "#475569"

FONT_TITLE = ("Microsoft YaHei UI", 14, "bold")
FONT_STATUS = ("Microsoft YaHei UI", 10, "bold")
FONT_BODY = ("Microsoft YaHei UI", 9)
FONT_BTN = ("Microsoft YaHei UI", 9, "bold")
FONT_SMALL = ("Microsoft YaHei UI", 8)


def _enable_dpi_awareness():
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _find_icon_path():
    roots = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        roots.append(sys._MEIPASS)
    roots.extend([BASE_SCRIPT_DIR, BASE_DIR])
    for r in roots:
        cand = os.path.join(r, "assets", "icon.ico")
        if os.path.isfile(cand):
            return cand
    return ""


class App:
    def __init__(self, root):
        self.root = root
        root.title(APP_TITLE)
        root.configure(bg=C_BG)

        icon_path = _find_icon_path()
        if icon_path:
            try:
                root.iconbitmap(icon_path)
            except Exception:
                pass

        self.daemon_thread = None
        self.daemon_stop = threading.Event()
        self.checking = False
        self.testing = False
        self.pwd_visible = False
        self.check_interval = 30
        # windowed 模式下 Tk 回调异常默认被吞掉, 必须接到日志里
        root.report_callback_exception = self._tk_error

        self._setup_styles()
        self._build_ui()
        self._fit_window()
        self._load_cfg()
        self._refresh_status()
        # 打开即自动开启守护, 双击应用就进入保护状态
        self.root.after(800, self._auto_start_daemon)
        # 每 15 秒自动刷新状态
        self.root.after(15000, self._auto_refresh)

    def _tk_error(self, exc, val, tb):
        core.log.error("Tk 回调异常: %s", val, exc_info=(exc, val, tb))

    def _setup_styles(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Accent.Horizontal.TProgressbar",
            troughcolor="#E2E8F0",
            background=C_PRIMARY,
            bordercolor="#E2E8F0",
            lightcolor=C_PRIMARY,
            darkcolor=C_PRIMARY,
            thickness=5,
        )

    def _fit_window(self):
        self.root.update_idletasks()
        w = max(436, self.root.winfo_reqwidth() + 4)
        h = max(476, self.root.winfo_reqheight() + 4)
        self.root.geometry("%dx%d" % (w, h))
        self.root.resizable(False, False)

    def _make_btn(self, parent, text, cmd, primary=False, width=None):
        bg = C_PRIMARY if primary else C_BTN
        fg = "#FFFFFF" if primary else C_TEXT
        hover = C_PRIMARY_HOVER if primary else C_BTN_HOVER
        bd_color = C_PRIMARY if primary else C_BTN_BORDER
        wrap = tk.Frame(parent, bg=bd_color, padx=1, pady=1)
        kw = {"width": width} if width else {}
        btn = tk.Button(
            wrap, text=text, font=FONT_BTN, bg=bg, fg=fg,
            activebackground=hover, activeforeground=fg,
            relief="flat", bd=0, padx=10, pady=6, cursor="hand2",
            command=cmd, **kw)
        btn.pack(fill="both", expand=True)
        btn.bind("<Enter>", lambda _e: btn.cget("state") == "normal" and btn.config(bg=hover))
        btn.bind("<Leave>", lambda _e: btn.cget("state") == "normal" and btn.config(bg=bg))
        return wrap, btn

    def _progress_start(self):
        self.progress.config(mode="indeterminate")
        self.progress.start(12)

    def _progress_stop(self):
        # indeterminate 模式下 stop() 会把进度块停在原地, 看起来像卡死,
        # 切回 determinate 清空才能真正归零
        self.progress.stop()
        self.progress.config(mode="determinate", value=0)

    def _auto_start_daemon(self):
        try:
            # 首次使用还没填账号时先不启动守护, 避免空账号反复敲门户
            if not self.ent_user.get().strip() or not self.ent_pwd.get():
                core.log.info("[GUI] 尚未配置账号密码, 守护未启动")
                self.lbl_detail.config(text="请先在下方填写学号和密码，再点「启动守护」")
                self.lbl_daemon_state.config(text="守护状态: 未启动（等待填写账号）", fg=C_SUB)
                messagebox.showinfo(
                    "首次使用",
                    "请先在下方填写你的校园网学号和密码，\n"
                    "然后点击「启动守护」，之后断网会自动重连。")
                return
            if not (self.daemon_thread and self.daemon_thread.is_alive()):
                self.daemon_stop.clear()
                self.daemon_thread = threading.Thread(target=self._daemon_loop, daemon=True)
                self.daemon_thread.start()
                self.root.after(1000, self._update_daemon_label)
        except Exception:
            core.log.exception("[GUI] 自动启动守护失败")

    # ---------- UI ----------
    def _build_ui(self):
        outer = tk.Frame(self.root, bg=C_BG, padx=16, pady=14)
        outer.pack(fill="both", expand=True)

        # 顶部状态卡片
        card_status = tk.Frame(outer, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1, padx=16, pady=14)
        card_status.pack(fill="x", pady=(0, 12))

        top_row = tk.Frame(card_status, bg=C_CARD)
        top_row.pack(fill="x")

        title_box = tk.Frame(top_row, bg=C_CARD)
        title_box.pack(side="left", anchor="w")
        tk.Label(title_box, text="DGUT 校园网", font=FONT_TITLE, bg=C_CARD, fg=C_TEXT).pack(anchor="w")
        tk.Label(title_box, text="eportal 无浏览器自动认证", font=FONT_SMALL, bg=C_CARD, fg=C_MUTED).pack(anchor="w")

        self.lbl_status = tk.Label(
            top_row, text="◌ 检测中...", font=FONT_STATUS,
            bg=C_WAIT_BG, fg=C_WAIT_FG, padx=10, pady=4)
        self.lbl_status.pack(side="right", anchor="ne")

        self.lbl_detail = tk.Label(
            card_status, text="正在检查网络连接...", font=FONT_BODY,
            bg=C_CARD, fg=C_SUB, anchor="w", justify="left", wraplength=372)
        self.lbl_detail.pack(fill="x", pady=(10, 8))

        self.progress = ttk.Progressbar(
            card_status, mode="indeterminate", style="Accent.Horizontal.TProgressbar")
        self.progress.pack(fill="x")
        self._progress_stop()

        # 操作区
        frm_btn = tk.Frame(outer, bg=C_BG)
        frm_btn.pack(fill="x", pady=(0, 12))
        frm_btn.columnconfigure(0, weight=1, uniform="btn")
        frm_btn.columnconfigure(1, weight=1, uniform="btn")

        w_chk, self.btn_check = self._make_btn(frm_btn, "刷新状态", self._refresh_status)
        w_chk.grid(row=0, column=0, sticky="ew", padx=(0, 5), pady=(0, 8))

        w_log, self.btn_login = self._make_btn(frm_btn, "立即登录", self._manual_login, primary=True)
        w_log.grid(row=0, column=1, sticky="ew", padx=(5, 0), pady=(0, 8))

        w_dae, self.btn_daemon = self._make_btn(frm_btn, "启动守护", self._toggle_daemon)
        w_dae.grid(row=1, column=0, sticky="ew", padx=(0, 5), pady=(0, 8))

        w_tst, self.btn_test = self._make_btn(frm_btn, "断网测试", self._offline_test)
        w_tst.grid(row=1, column=1, sticky="ew", padx=(5, 0), pady=(0, 8))

        w_open, _ = self._make_btn(frm_btn, "打开运行日志", self._open_log)
        w_open.grid(row=2, column=0, columnspan=2, sticky="ew")

        # 账号配置卡片
        card_acct = tk.Frame(outer, bg=C_CARD, highlightbackground=C_BORDER, highlightthickness=1, padx=16, pady=12)
        card_acct.pack(fill="x", pady=(0, 8))
        card_acct.columnconfigure(1, weight=1)

        tk.Label(card_acct, text="账号设置", font=("Microsoft YaHei UI", 9, "bold"),
                 bg=C_CARD, fg=C_TEXT).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))

        tk.Label(card_acct, text="学号", font=FONT_BODY, bg=C_CARD, fg=C_SUB).grid(
            row=1, column=0, padx=(0, 10), pady=4, sticky="w")
        self.ent_user = tk.Entry(
            card_acct, font=FONT_BODY, bg="#F8FAFC", fg=C_TEXT,
            relief="solid", bd=1, highlightthickness=0)
        self.ent_user.grid(row=1, column=1, columnspan=2, sticky="ew", pady=4, ipady=4)

        tk.Label(card_acct, text="密码", font=FONT_BODY, bg=C_CARD, fg=C_SUB).grid(
            row=2, column=0, padx=(0, 10), pady=4, sticky="w")
        self.ent_pwd = tk.Entry(
            card_acct, font=FONT_BODY, show="*", bg="#F8FAFC", fg=C_TEXT,
            relief="solid", bd=1, highlightthickness=0)
        self.ent_pwd.grid(row=2, column=1, sticky="ew", pady=4, ipady=4)

        self.btn_eye = tk.Button(
            card_acct, text="显示", font=FONT_SMALL, bg=C_BTN, fg=C_SUB,
            relief="solid", bd=1, padx=8, cursor="hand2", command=self._toggle_pwd_visible)
        self.btn_eye.grid(row=2, column=2, padx=(6, 0), pady=4, ipady=2)

        self.var_autostart = tk.BooleanVar(value=False)
        self.chk_autostart = tk.Checkbutton(
            card_acct, text="开机自动启动（登录 Windows 后静默驻留）",
            variable=self.var_autostart, font=FONT_BODY, bg=C_CARD, fg=C_TEXT,
            activebackground=C_CARD, selectcolor=C_CARD, cursor="hand2",
            command=self._toggle_autostart)
        self.chk_autostart.grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 0))

        # 底部状态栏
        self.lbl_daemon_state = tk.Label(
            outer, text="守护状态: 未运行", font=FONT_SMALL, bg=C_BG, fg=C_MUTED, anchor="w")
        self.lbl_daemon_state.pack(fill="x", pady=(2, 0))

    def _toggle_pwd_visible(self):
        self.pwd_visible = not self.pwd_visible
        self.ent_pwd.config(show="" if self.pwd_visible else "*")
        self.btn_eye.config(text="隐藏" if self.pwd_visible else "显示")

    # ---------- 数据 ----------
    def _load_cfg(self):
        try:
            cfg = core.load_config()
            self.check_interval = int(cfg.get("check_interval", 30))
            self.ent_user.insert(0, cfg.get("username", ""))
            self.ent_pwd.insert(0, cfg.get("password", ""))
        except Exception:
            cfg = {}
        try:
            self.var_autostart.set(core.is_autostart_enabled())
        except Exception:
            core.log.exception("[GUI] 读取自启动状态失败")
        return cfg

    def _toggle_autostart(self):
        want = self.var_autostart.get()
        ok, err = core.set_autostart(want)
        if not ok:
            self.var_autostart.set(not want)      # 回滚勾选状态
            messagebox.showerror("设置失败", "自启动设置失败:\n%s" % err)
            return
        self.lbl_detail.config(text="已%s开机自动启动" % ("开启" if want else "关闭"))

    def _save_cfg(self):
        try:
            cfg = core.load_config()
            cfg["username"] = self.ent_user.get().strip()
            cfg["password"] = self.ent_pwd.get()
            self.check_interval = int(cfg.get("check_interval", 30))
            core.save_config(cfg)
            return cfg
        except Exception as e:
            messagebox.showwarning("保存失败", "config.json 写入失败:\n%s" % e)
            return None

    def _open_log(self):
        log_path = core.LOG_PATH
        try:
            os.startfile(log_path)
        except Exception as e:
            messagebox.showerror("错误", "无法打开日志: %s" % e)

    # ---------- 状态检测 ----------
    def _auto_refresh(self):
        if not self.testing:
            self._refresh_status()
        self.root.after(15000, self._auto_refresh)

    def _refresh_status(self):
        if self.checking or self.testing:
            return
        self.checking = True
        self.lbl_status.config(text="◌ 检测中...", bg=C_WAIT_BG, fg=C_WAIT_FG)
        self._progress_start()
        self.btn_check.config(state="disabled")

        def worker():
            try:
                online, loc = core.is_online(core.load_config())
            except Exception:
                online, loc = False, "检测异常"
            self.root.after(0, lambda: self._apply_status(online, loc))

        threading.Thread(target=worker, daemon=True).start()

    def _apply_status(self, online, loc):
        if not self.testing:
            self._progress_stop()
        self.btn_check.config(state="normal")
        self.checking = False
        if online:
            self.lbl_status.config(text="● 已联网", bg=C_OK_BG, fg=C_OK_FG)
            if not self.testing:
                self.lbl_detail.config(text="校园网连接正常")
        else:
            self.lbl_status.config(text="○ 未联网 / 需认证", bg=C_ERR_BG, fg=C_ERR_FG)
            if not self.testing:
                rem = core.captcha_remaining()
                reason = core.last_fail_reason()
                if rem > 0:
                    self.lbl_detail.config(
                        text="门户要求验证码，手动登录一次后恢复 (%d 秒后重试)" % rem)
                elif reason:
                    self.lbl_detail.config(text=reason[:80])
                else:
                    self.lbl_detail.config(text="守护会自动提交认证，也可点「立即登录」")
        self._update_daemon_label()

    # ---------- 手动登录 ----------
    def _manual_login(self):
        cfg = self._save_cfg()
        if cfg is None:
            return
        self.btn_login.config(state="disabled")
        self.lbl_detail.config(text="正在提交认证表单...")
        self._progress_start()

        def worker():
            try:
                ok = core.try_reconnect(cfg, verbose=True)
            except Exception as e:
                ok = False
                core.log.error("手动登录异常: %s", e)
            self.root.after(0, lambda: self._apply_login(ok))

        threading.Thread(target=worker, daemon=True).start()

    def _apply_login(self, ok):
        self._progress_stop()
        self.btn_login.config(state="normal")
        if ok:
            self.lbl_detail.config(text="登录成功!")
            messagebox.showinfo("成功", "校园网认证成功!")
            self._refresh_status()
        else:
            reason = core.last_fail_reason() or "详情见日志"
            self.lbl_detail.config(text="登录失败: %s" % reason)
            messagebox.showerror("失败", "登录失败:\n%s" % reason)

    # ---------- 断网测试 ----------
    def _set_test_controls(self, enabled):
        state = "normal" if enabled else "disabled"
        self.btn_test.config(state=state)
        self.btn_login.config(state=state)
        self.btn_check.config(state=state)

    def _offline_test(self):
        cfg = self._save_cfg()
        if cfg is None:
            return
        if not cfg.get("username", "").strip() or not cfg.get("password"):
            messagebox.showwarning("断网测试", "请先填写学号和密码，再进行断网测试。")
            return

        self.testing = True
        self._set_test_controls(False)
        self.lbl_detail.config(text="正在检查当前网络状态...")
        self._progress_start()

        def probe_worker():
            try:
                real_online, _ = core.is_online(cfg)
            except Exception:
                real_online = False
            self.root.after(0, lambda: self._confirm_and_run_test(cfg, real_online))

        threading.Thread(target=probe_worker, daemon=True).start()

    def _confirm_and_run_test(self, cfg, real_online):
        allow_logout = False
        if real_online:
            choice = messagebox.askyesnocancel(
                "断网测试",
                "检测到当前网络已在线。\n\n"
                "• 点「是」：主动向门户申请下线并实测自动重连（需等待网关释放，约 5~70 秒；若密码有误会暂时断网）\n"
                "• 点「否」：仅做不断网自检（验证检测层与门户通信，不断开当前网络，但不校验密码）\n"
                "• 点「取消」：取消测试",
            )
            if choice is None:
                self.testing = False
                self._progress_stop()
                self._set_test_controls(True)
                self.lbl_detail.config(text="已取消断网测试")
                return
            allow_logout = bool(choice)

        def status_cb(msg):
            self.root.after(0, lambda m=msg: self.lbl_detail.config(text=m))

        def worker():
            try:
                ok, msg = core.offline_test(
                    cfg, verbose=True, allow_logout=allow_logout, status_cb=status_cb)
            except Exception as e:
                core.log.exception("[测试] 异常")
                ok, msg = False, "测试异常: %s" % e
            self.root.after(0, lambda: self._apply_test(ok, msg))

        threading.Thread(target=worker, daemon=True).start()

    def _apply_test(self, ok, msg):
        self.testing = False
        self._progress_stop()
        self._set_test_controls(True)
        self.lbl_detail.config(text=msg)
        if ok:
            messagebox.showinfo("断网测试", msg)
            self._refresh_status()
        else:
            messagebox.showwarning("断网测试", msg)

    # ---------- 守护 ----------
    def _toggle_daemon(self):
        if self.daemon_thread and self.daemon_thread.is_alive():
            self.daemon_stop.set()
            self.btn_daemon.config(state="disabled")
            self.root.after(1500, lambda: self.btn_daemon.config(state="normal"))
        else:
            self._save_cfg()
            self.daemon_stop.clear()
            self.daemon_thread = threading.Thread(target=self._daemon_loop, daemon=True)
            self.daemon_thread.start()

        self.root.after(2000, self._update_daemon_label)

    def _daemon_loop(self):
        try:
            cfg = core.load_config()
        except Exception:
            core.log.exception("[GUI守护] 读取配置失败, 守护无法启动")
            return
        core.log.info("GUI 守护启动, 每 %s 秒检测", cfg["check_interval"])
        fail = 0
        opened_portal = False
        while not self.daemon_stop.is_set():
            online = True
            try:
                cfg = core.load_config()
                online, loc = core.is_online(cfg)
                if online:
                    fail = 0
                    opened_portal = False
                else:
                    core.log.info("[GUI守护] 检测到断网, 开始自动认证...")
                    ok = core.try_reconnect(cfg, verbose=True)
                    if ok:
                        core.log.info("[GUI守护] 重连成功!")
                        fail = 0
                        opened_portal = False
                    else:
                        fail += 1
                        kind = core.last_fail_kind()
                        need_manual = core.captcha_remaining() > 0
                        core.log.warning(
                            "[GUI守护] 重连失败 (第 %d 次 | %s)%s",
                            fail, kind or "fail", " | 门户要求验证码" if need_manual else "")
                        # 需要人工验证码, 或非账号密码错误连续失败 3 次 => 自动打开验证页
                        if (need_manual or (fail >= 3 and kind != "auth_fail")) and not opened_portal:
                            opened_portal = True
                            portal, _qs = core.discover_portal_url(cfg)
                            portal = portal or "http://%s/" % cfg["portal_host"]
                            core.log.warning("[GUI守护] 自动打开验证页面: %s", portal)
                            try:
                                os.startfile(portal)
                            except Exception as e:
                                core.log.warning("打开浏览器失败: %s", e)
                self.root.after(0, lambda o=online: self._apply_status(o, ""))
            except Exception:
                core.log.exception("[GUI守护] 异常")
            # 断网时用更短间隔快速重试; 账号密码错时降频止损
            if online:
                interval = cfg["check_interval"]
            elif core.last_fail_kind() == "auth_fail":
                interval = max(cfg["check_interval"], 120)
            else:
                interval = cfg.get("retry_interval", 8)
            # 验证码冷却期间拉长等待, 别再频繁敲门户
            if core.captcha_remaining() > 0:
                interval = max(interval, 30)
            self.daemon_stop.wait(interval)
        core.log.info("GUI 守护已停止")

    def _update_daemon_label(self):
        if self.daemon_thread and self.daemon_thread.is_alive():
            self.lbl_daemon_state.config(
                text="守护状态: 运行中（每 %d 秒检测，断网自动重连）" % self.check_interval,
                fg=C_OK_FG)
            self.btn_daemon.config(text="停止守护")
        else:
            self.lbl_daemon_state.config(text="守护状态: 未运行", fg=C_MUTED)
            self.btn_daemon.config(text="启动守护")


def main():
    _enable_dpi_awareness()
    core.setup_logging()
    core.log.info("程序启动 | 目录=%s | 冻结=%s", core.BASE_DIR, getattr(sys, "frozen", False))
    try:
        root = tk.Tk()
        App(root)
        root.mainloop()
    except Exception:
        core.log.exception("GUI 异常退出")
        raise


if __name__ == "__main__":
    main()
