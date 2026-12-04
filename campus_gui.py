# -*- coding: utf-8 -*-
"""
DGUT 校园网连接助手 (GUI)
- 双击打开: 显示网络状态, 可启动/停止后台守护, 可手动立即登录
- 守护逻辑复用 campus_login.py
"""
import json
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
from urllib import parse as urlparse

# 配置与日志目录由核心模块统一决定: 源码运行用脚本目录, exe 运行用 exe 所在目录
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import campus_login as core  # noqa: E402

BASE_DIR = core.BASE_DIR

APP_TITLE = "校园网连接助手 - DGUT"

STATUS_FONT = ("Microsoft YaHei UI", 11)
BIG_FONT = ("Microsoft YaHei UI", 16, "bold")
BTN_FONT = ("Microsoft YaHei UI", 10)


class App:
    def __init__(self, root):
        self.root = root
        root.title(APP_TITLE)
        root.geometry("420x442")
        root.resizable(False, False)

        self.daemon_thread = None
        self.daemon_stop = threading.Event()
        self.checking = False
        # windowed 模式下 Tk 回调异常默认被吞掉, 必须接到日志里
        root.report_callback_exception = self._tk_error

        self._build_ui()
        self._load_cfg()
        self._refresh_status()
        # 打开即自动开启守护, 双击应用就进入保护状态
        self.root.after(800, self._auto_start_daemon)
        # 每 15 秒自动刷新状态
        self.root.after(15000, self._auto_refresh)

    def _tk_error(self, exc, val, tb):
        core.log.error("Tk 回调异常: %s", val, exc_info=(exc, val, tb))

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
                self.lbl_detail.config(text="请先在下方填写学号和密码")
                self.lbl_daemon_state.config(text="守护: 未启动 (等待填账号)")
                messagebox.showinfo(
                    "首次使用",
                    "请先在下方填写你的校园网学号和密码，\n"
                    "然后点「启动守护」，之后断网会自动重连。")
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
        pad = {"padx": 14, "pady": 6}

        self.lbl_title = tk.Label(self.root, text="DGUT 校园网", font=BIG_FONT)
        self.lbl_title.pack(pady=(16, 4))

        self.lbl_status = tk.Label(self.root, text="检测中...", font=STATUS_FONT, fg="#666666")
        self.lbl_status.pack(pady=4)

        self.lbl_detail = tk.Label(self.root, text="", font=("Microsoft YaHei UI", 9), fg="#999999")
        self.lbl_detail.pack(pady=(0, 8))

        self.progress = ttk.Progressbar(self.root, mode="indeterminate", length=280)
        self.progress.pack(pady=2)
        self._progress_stop()

        frm_btn = tk.Frame(self.root)
        frm_btn.pack(pady=10)

        self.btn_check = tk.Button(frm_btn, text="刷新状态", font=BTN_FONT,
                                   width=12, command=self._refresh_status)
        self.btn_check.grid(row=0, column=0, padx=6)

        self.btn_login = tk.Button(frm_btn, text="立即登录", font=BTN_FONT,
                                   width=12, command=self._manual_login)
        self.btn_login.grid(row=0, column=1, padx=6)

        self.btn_daemon = tk.Button(frm_btn, text="启动守护", font=BTN_FONT,
                                    width=12, command=self._toggle_daemon)
        self.btn_daemon.grid(row=1, column=0, padx=6, pady=10)

        self.btn_test = tk.Button(frm_btn, text="断网演练", font=BTN_FONT,
                                  width=12, command=self._offline_test)
        self.btn_test.grid(row=1, column=1, padx=6, pady=10)

        btn_open_log = tk.Button(frm_btn, text="打开日志", font=BTN_FONT,
                                 width=28, command=self._open_log)
        btn_open_log.grid(row=2, column=0, columnspan=2, pady=(0, 4))

        # 账号区
        frm_acct = tk.LabelFrame(self.root, text="账号", font=("Microsoft YaHei UI", 9))
        frm_acct.pack(fill="x", padx=14, pady=(2, 6))

        tk.Label(frm_acct, text="学号:", font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, padx=6, pady=4, sticky="e")
        self.ent_user = tk.Entry(frm_acct, width=22)
        self.ent_user.grid(row=0, column=1, pady=4)

        tk.Label(frm_acct, text="密码:", font=("Microsoft YaHei UI", 9)).grid(row=1, column=0, padx=6, pady=4, sticky="e")
        self.ent_pwd = tk.Entry(frm_acct, width=22, show="*")
        self.ent_pwd.grid(row=1, column=1, pady=4)

        self.var_autostart = tk.BooleanVar(value=False)
        self.chk_autostart = tk.Checkbutton(
            frm_acct, text="开机自动启动（登录 Windows 后静默驻留）",
            variable=self.var_autostart, font=("Microsoft YaHei UI", 9),
            command=self._toggle_autostart)
        self.chk_autostart.grid(row=2, column=0, columnspan=2, sticky="w", padx=6, pady=(2, 6))

        self.lbl_daemon_state = tk.Label(self.root, text="守护: 未运行", font=("Microsoft YaHei UI", 9), fg="#888888")
        self.lbl_daemon_state.pack(side="bottom", pady=6)

    # ---------- 数据 ----------
    def _load_cfg(self):
        try:
            cfg = core.load_config()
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
            core.save_config(cfg)
        except Exception as e:
            messagebox.showwarning("保存失败", "config.json 写入失败:\n%s" % e)

    def _open_log(self):
        log_path = os.path.join(BASE_DIR, "campus_login.log")
        try:
            os.startfile(log_path)
        except Exception as e:
            messagebox.showerror("错误", "无法打开日志: %s" % e)

    # ---------- 状态检测 ----------
    def _auto_refresh(self):
        self._refresh_status()
        self.root.after(15000, self._auto_refresh)

    def _refresh_status(self):
        if self.checking:
            return
        self.checking = True
        self.lbl_status.config(text="检测中...", fg="#666666")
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
        self._progress_stop()
        self.btn_check.config(state="normal")
        self.checking = False
        if online:
            self.lbl_status.config(text="● 已联网", fg="#1a9c48")
            self.lbl_detail.config(text="校园网连接正常")
        else:
            self.lbl_status.config(text="○ 未联网 / 需要认证", fg="#d9534f")
            rem = core.captcha_remaining()
            reason = core.last_fail_reason()
            if rem > 0:
                self.lbl_detail.config(
                    text="门户要求验证码, 手动登录一次后自动恢复 (%d 秒后重试)" % rem)
            elif reason:
                self.lbl_detail.config(text=reason[:60])
            else:
                self.lbl_detail.config(text="守护会自动提交认证, 也可点「立即登录」")
        self._update_daemon_label()

    # ---------- 手动登录 ----------
    def _manual_login(self):
        self._save_cfg()
        self.btn_login.config(state="disabled")
        self.lbl_detail.config(text="正在提交认证表单...")
        self._progress_start()

        def worker():
            try:
                cfg = core.load_config()
                ok = core.try_reconnect(cfg)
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

    # ---------- 断网演练 ----------
    def _offline_test(self):
        self.btn_test.config(state="disabled")
        self.btn_login.config(state="disabled")
        self.lbl_detail.config(text="正在演练: 检测层 -> 认证层...")
        self._progress_start()

        def worker():
            try:
                ok, msg = core.offline_test(core.load_config(), verbose=True)
            except Exception as e:
                core.log.exception("[演练] 异常")
                ok, msg = False, "演练异常: %s" % e
            self.root.after(0, lambda: self._apply_test(ok, msg))

        threading.Thread(target=worker, daemon=True).start()

    def _apply_test(self, ok, msg):
        self._progress_stop()
        self.btn_test.config(state="normal")
        self.btn_login.config(state="normal")
        self.lbl_detail.config(text=msg)
        if ok:
            messagebox.showinfo("断网演练", msg)
        else:
            messagebox.showwarning("断网演练", msg)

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
                        need_manual = core.captcha_remaining() > 0
                        core.log.warning("[GUI守护] 重连失败 (第 %d 次)%s",
                                         fail, " | 门户要求验证码" if need_manual else "")
                        # 需要人工验证码, 或连续失败 3 次 => 自动打开验证页
                        if (need_manual or fail >= 3) and not opened_portal:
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
            # 断网时用更短间隔快速重试, 在线时按正常周期
            interval = cfg["check_interval"] if online else cfg.get("retry_interval", 8)
            # 验证码冷却期间拉长等待, 别再频繁敲门户
            if core.captcha_remaining() > 0:
                interval = max(interval, 30)
            self.daemon_stop.wait(interval)
        core.log.info("GUI 守护已停止")

    def _update_daemon_label(self):
        if self.daemon_thread and self.daemon_thread.is_alive():
            self.lbl_daemon_state.config(text="守护: 运行中 (每 30 秒自动重连)", fg="#1a9c48")
            self.btn_daemon.config(text="停止守护")
        else:
            self.lbl_daemon_state.config(text="守护: 未运行", fg="#888888")
            self.btn_daemon.config(text="启动守护")


def main():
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
