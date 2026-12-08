<div align="center">

<img src="assets/logo.png" width="84" alt="CampusLogin Logo" />

# DGUT CampusLogin

**东莞理工学院（DGUT）校园网自动重连工具 · 无浏览器 eportal RSA 加密直连**

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows)](https://github.com/wghsx/CampusLogin)
[![Release](https://img.shields.io/github/v/release/wghsx/CampusLogin?style=flat-square&color=2563EB)](https://github.com/wghsx/CampusLogin/releases/latest)
[![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Auth](https://img.shields.io/badge/Portal-eportal%20RSA-16A34A?style=flat-square)](https://github.com/wghsx/CampusLogin)
[![License](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](LICENSE)

[核心特性](#-核心特性) · [界面预览](#-界面预览) · [快速开始](#-快速开始) · [认证流程](#-认证流程) · [常见问题](#-常见问题)

</div>

---

断网后自动探测门户劫持、拉取公钥加密并提交认证，全程不依赖浏览器与第三方库（纯 Python 标准库实现）。

## ✨ 核心特性

| 特性 | 说明 |
|---|---|
| **无浏览器静默重连** | 在线时每 30 秒检测一次连通性；一旦断网切为 8 秒快速重试，直连绕过系统代理 |
| **双模式断网测试** | 在线时支持「不断网自检」或「向门户申请下线并实测重连」；离线时自动兼容网页端下线后约 1 分钟释放会话的冷却窗口 |
| **防验证码风控** | 账号或密码错误立即止损并降频，绝不连撞门户；触发图形验证码后自动重建 `JSESSIONID` 会话并按 `60s -> 120s -> ...` 指数退避 |
| **开机自动启动** | 窗口内一键勾选，写入当前用户注册表 `HKCU\...\Run`，无需管理员权限，随时可关闭 |
| **一键安装包** | 安装包默认装在 D 盘或 E 盘，可自选目录，自动创建桌面快捷方式；卸载时清理配置、日志与开机自启项 |
| **绿色便携免安装** | 单文件 `.exe` 开箱即用；配置与日志落盘同目录，无写权限时自动回退至 `%LOCALAPPDATA%\CampusLogin` |

## 🖼 界面预览

<div align="center">
  <img src="assets/gui-preview.png" width="400" alt="DGUT 校园网助手界面预览" />
</div>

## 🚀 快速开始

### 方式一：安装包（推荐）

1. 前往 [Releases 页面](https://github.com/wghsx/CampusLogin/releases/latest) 下载 [CampusLogin-Setup.exe](https://github.com/wghsx/CampusLogin/releases/latest/download/CampusLogin-Setup.exe)
2. 双击安装：默认选中第一个非系统盘的 `CampusLogin` 文件夹（优先 D 盘、E 盘），也可以点「浏览」自选；安装向导会提示不建议装在 C 盘
3. 保持「创建桌面快捷方式」勾选，安装完成后从桌面快捷方式启动
4. 在「账号设置」中填入学号与校园网密码，点「启动守护」后断网会自动重连；需要开机后台驻留时勾选「开机自动启动」

> 卸载时会一并删除安装目录里的 `config.json`、`campus_login.log` 以及开机自启注册表项，避免明文密码残留。

### 方式二：便携版（免安装）

1. 从 [Releases 页面](https://github.com/wghsx/CampusLogin/releases/latest) 下载 [CampusLogin.exe](https://github.com/wghsx/CampusLogin/releases/latest/download/CampusLogin.exe) 或便携压缩包
2. 将 `CampusLogin.exe` 放到固定、可写的目录（例如 `D:\Tools\CampusLogin\`，请勿放在 `C:\Program Files` 等只读目录）
3. 双击打开，在「账号设置」中填入学号与校园网密码，再点「启动守护」
4. 如需开机后台驻留，勾选「开机自动启动」即可

> [!TIP]
> 首次配置完成后，建议点击一次「断网测试」验证整条链路。当前处于在线状态时，可选择**仅做不断网自检**，或**主动向门户下线并实测真实重连**。

### 方式三：源码运行与命令行

```bash
# 启动图形界面
python campus_gui.py

# 无界面守护 / 诊断命令
python campus_login.py                 # 常驻后台守护
python campus_login.py --check         # 只检测一次当前网络状态
python campus_login.py --login         # 离线时登录一次（加 --force 强制提交）
python campus_login.py --test          # 断网测试（在线时做不断网自检，离线时实测重连）
python campus_login.py --test --real   # 在线时先申请门户下线，再等待并实测重连
python campus_login.py --diag          # 打印所有探测地址的真实 HTTP 回包
```

## ⚙ 配置说明

首次运行会自动在同目录生成 `config.json`（模板见 [config.example.json](config.example.json)）：

| 字段 | 默认值 | 说明 |
|---|---|---|
| `username` | `""` | 校园网学号 |
| `password` | `""` | 校园网密码（本地明文存储） |
| `service` | `""` | 运营商服务标识，默认留空 |
| `check_interval` | `30` | 在线时的检测周期（秒） |
| `retry_interval` | `8` | 断网后的快速重试间隔（秒） |
| `captcha_cooldown` | `600` | 连续命中验证码时指数退避的上限（秒） |
| `check_url` | `http://connect.rom.miui.com/generate_204` | 主连通性探测地址 |
| `fallback_check_url` | `http://www.msftconnecttest.com/connecttest.txt` | 备用连通性探测地址 |
| `portal_host` | `login.dgut.edu.cn` | 门户域名 |
| `user_index_hex` | `""` | 可选兜底会话十六进制串 |

## 🔄 认证流程

```mermaid
flowchart LR
    A["定时检测 generate_204"] -->|返回 204| A
    A -->|未返回 204| B["多点直连探测抓取 queryString"]
    B --> C["调用 pageInfo 获取 RSA 公钥"]
    C -->|validCodeUrl 非空| D["重建 Cookie 会话 + 退避冷却"]
    C -->|正常| E["password + mac 倒序 -> 裸 RSA 加密"]
    E --> F["双重 URL 编码提交 login"]
    F -->|success / 已在线| A
    F -->|密码错误| G["立即止损并降频提示"]
    F -->|触发验证码| D
```

## ❓ 常见问题

| 现象 | 原因与处理方式 |
|---|---|
| **在线点「断网测试」提示不能校验密码 / 抓不到参数** | 在线时网关不劫持请求，门户也会直接跳转到成功页。若想实测完整断网重连，在「断网测试」弹窗中选**「是」**（主动向门户下线并实测重连），或手动断网后再测。 |
| **网页端点击「下线」后不能立刻重连** | 部分情况下网关或 BRAS 清理会话及门户冷却需要约 **1 分钟**。新版「断网测试」与守护会自动等待网关释放参数后再认证，无需手动反复点击。 |
| **日志提示「用户不存在或者密码错误」** | 请核对 `config.json` 中的学号与密码（注意与旧版文件区分）。程序遇到此类错误会立即停止单轮重试并降频，避免连撞 3 次锁出验证码。 |
| **触发验证码提示** | 用浏览器打开弹窗/日志里的门户地址手动完成一次认证即可，或等待程序重建会话后自动恢复。 |

## 📦 本地打包

打包环境需自带 `tkinter` 与 `pyinstaller`（部分精简 Python 环境未编译 tkinter）：

```bash
pyinstaller CampusLogin.spec --noconfirm
```

产物位于 `dist/CampusLogin.exe`。再编译安装包（需安装 [Inno Setup 6](https://jrsoftware.org/isinfo.php)，语言文件已放在 `installer/` 下）：

```bash
"E:\Inno Setup 6\ISCC.exe" installer\CampusLogin.iss
```

产物位于 `dist/CampusLogin-Setup.exe`。

## 📄 开源协议

本项目基于 [MIT License](LICENSE) 开源。
