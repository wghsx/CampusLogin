# 莞工校园网自动连接

东莞理工学院（DGUT）校园网 eportal 认证的自动重连工具。断网后自动发现门户、加密提交认证，不用再手动点网页。

## 为什么需要它

DGUT 的门户 `login.dgut.edu.cn` 不是普通的表单登录。直接拿脚本 POST 明文密码，永远登不上：

1. 密码要用门户下发的 RSA 公钥加密，且是**无填充**的裸 RSA，不是标准 PKCS#1
2. 加密前先把明文密码和 `>`、设备 MAC 拼起来，再整体字符倒序
3. 表单每个值要做两次 `encodeURIComponent`

明文提交时门户统一返回「用户不存在或者密码错误」，很容易让人以为是密码输错了。实际上密码没错，只是没加密。

## 功能

- **自动重连**：每 30 秒检测一次，断网后 8 秒一轮重试
- **开机自启动**：窗口里勾一下，写进 `HKCU\...\Run`，随时可取消
- **断网演练**：不用真拔网线，分别验证「能不能发现断网」和「发现了能不能连回去」
- **失败原因直显**：密码错、验证码、抓不到参数，窗口上直接写清楚

## 用法

### 打包版

1. 把 `CampusLogin.exe` 放到一个长期保留的目录，别放 `C:\Program Files`（没写权限）
2. 双击打开，填学号和密码
3. 想让它开机就驻留，勾上「开机自动启动」
4. 之后不用管

配置和日志都写在 exe 同目录。目录不可写时会退到 `%LOCALAPPDATA%\CampusLogin`。

### 源码运行

```bash
python campus_gui.py
```

只跑核心逻辑（无界面）：

```bash
python campus_login.py            # 常驻
python campus_login.py --check    # 只检测一次
python campus_login.py --login    # 断网时登录一次
python campus_login.py --diag     # 打印每个探测点的真实回包
```

## 配置

首次运行会在同目录生成 `config.json`，格式见 `config.example.json`。

| 字段 | 说明 |
|---|---|
| `username` | 学号 |
| `password` | 校园网密码 |
| `check_interval` | 在线时的检测间隔（秒），默认 30 |
| `retry_interval` | 断网后的重试间隔（秒），默认 8 |
| `captcha_cooldown` | 触发验证码后的本地冷却时间（秒） |
| `portal_host` | 门户域名，DGUT 是 `login.dgut.edu.cn` |

## 几个实现上的坑

这些是实际踩出来的，改代码时别踩回去。

**必须绕过系统代理。** 门户劫持只对直连请求生效。本机开着 Clash 之类的代理时，请求被代理吞掉，永远看不到重定向，也就抓不到会话参数。代码里用 `ProxyHandler({})` 并清掉所有 `*_PROXY` 环境变量。

**https 要旧加密套件。** 门户的 TLS 配置很老，Python 默认握手会失败，必须 `set_ciphers("DEFAULT@SECLEVEL=1")`。

**queryString 必须是现抓的。** 缓存参数会报「WEB认证设备未注册」。断网后要依次探测多个会触发劫持的地址，从 302 的 Location、响应体里的 meta refresh、JS 跳转、JS 变量里把整段 query 挖出来。

**在线判定要从严。** 只有 `generate_204` 类地址真的返回 204 才算在线，其余一律按离线处理。反过来判会导致断网了还以为连着。

## 安全提醒

`config.json` 里的密码是明文存的，这是为了方便免输入。公用电脑上用完记得删掉这个文件，或者至少别把它提交到任何仓库（`.gitignore` 里已经排除了）。

## 已知限制

- 只适用于东莞理工学院，换学校要改 `portal_host` 和加密参数
- 门户改版可能让加密逻辑失效，届时同步改 `rsa_encrypt_password()`
- Windows 专用（自启动走注册表）

## 打包

```bash
pyinstaller CampusLogin.spec --noconfirm
```

注意：打包用的 Python 必须带 tkinter。部分精简环境（包括某些 venv）没编 tkinter，打出来的 exe 一启动就报 `No module named 'tkinter'`。

## 协议

MIT
