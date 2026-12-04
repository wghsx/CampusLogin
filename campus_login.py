# -*- coding: utf-8 -*-
"""
DGUT 校园网断网自动重连脚本 v3
核心策略:
  1. 在线判定: 只有生成 204 的检测地址返回 204 才算在线, 其余一律按离线处理
  2. 断网后主动探测: 依次请求多个会触发门户劫持的地址, 拿回带会话参数的门户 URL
     (302 的 Location / 200 响应体里的 JS·meta 跳转 两种形态都解析)
  3. 绕过系统代理: 门户劫持只对直连请求生效, 走代理永远看不到重定向
  4. 拿到门户 URL 后, 把整段 query 作为 queryString POST 到 eportal 登录接口
用法:
  python campus_login.py            # 常驻循环
  python campus_login.py --check    # 只检测一次并退出
  python campus_login.py --login    # 断网时登录一次并退出
  python campus_login.py --login --force   # 无视在线状态强制走一遍登录流程
  python campus_login.py --test     # 断网测试 (在线时做无损自检, 离线时实测重连)
  python campus_login.py --test --real     # 在线时先主动下线, 再实测等待并重连
  python campus_login.py --diag     # 断网诊断: 打印每个探测地址的真实回包
"""
import json
import logging
import os
import re
import ssl
import sys
import threading
import time
import http.cookiejar
from urllib import request as urlrequest
from urllib import parse as urlparse
from urllib.error import HTTPError, URLError

try:
    import winreg
except ImportError:      # 非 Windows 平台只跑核心逻辑时允许缺省
    winreg = None

# 打包成 exe 后 __file__ 指向临时解压目录, 必须用 exe 自身所在目录,
# 这样配置和日志才会落在 exe 旁边, 换台电脑也能正常读写
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
LOG_PATH = os.path.join(BASE_DIR, "campus_login.log")
QS_CACHE_PATH = os.path.join(BASE_DIR, "last_query_string.txt")

# 绕过系统代理 (Clash 等): 否则断网时请求会被代理吞掉, 看不到门户重定向
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(_k, None)

log = logging.getLogger("campus")

# 门户要求验证码后的冷却截止时间戳 (0 表示无冷却)
_captcha_until = 0.0
# 连续命中验证码的次数, 用来做冷却时间的指数退避
_captcha_hits = 0

# 最近一次自动登录失败的原因与分类, 供 GUI/守护判断与展示
_last_fail_reason = ""
_last_fail_kind = ""

# 登录过程串行化: 守护线程、手动登录、断网测试共用同一把锁,
# 避免并发提交把门户的失败计数顶到出验证码
_login_lock = threading.Lock()

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE
# 门户 https 要求旧式套件 (实测默认配置握手失败, SECLEVEL=1 才通)
try:
    _SSL_CTX.set_ciphers("DEFAULT@SECLEVEL=1")
except ssl.SSLError:
    pass


class _NoRedirect(urlrequest.HTTPRedirectHandler):
    """禁止 urllib 自动跟随 302, 这样才拿得到 Location 里的 queryString"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_jar = http.cookiejar.CookieJar()
_cookie_handler = urlrequest.HTTPCookieProcessor(_jar)
_PASS = (urlrequest.ProxyHandler({}), _cookie_handler,
         urlrequest.HTTPSHandler(context=_SSL_CTX))
_opener_noredirect = urlrequest.build_opener(_NoRedirect, *_PASS)
_opener_follow = urlrequest.build_opener(*_PASS)


def reset_session():
    """重建 cookie 会话

    门户的验证码标记是挂在 JSESSIONID 上的 (实测: 同一个会话连续失败 3 次后
    pageInfo.validCodeUrl 非空, 且等了 12 分钟以上仍不放行; 换新会话立刻恢复为空)。
    与其干等它过期, 不如直接换一个干净会话。
    失败次数本身是按 IP 记的, 换会话不能洗掉这个, 但至少不会被验证码堵死。
    """
    global _jar, _cookie_handler, _PASS, _opener_noredirect, _opener_follow
    _jar = http.cookiejar.CookieJar()
    _cookie_handler = urlrequest.HTTPCookieProcessor(_jar)
    _PASS = (urlrequest.ProxyHandler({}), _cookie_handler,
             urlrequest.HTTPSHandler(context=_SSL_CTX))
    _opener_noredirect = urlrequest.build_opener(_NoRedirect, *_PASS)
    _opener_follow = urlrequest.build_opener(*_PASS)
    log.info("已重建门户会话, 清掉会话级验证码标记")

# 会触发门户劫持的探测地址 (覆盖 Windows NCSI / Apple / Firefox / Google / 纯 IP)
PROBE_URLS = [
    "http://connect.rom.miui.com/generate_204",
    "http://www.msftconnecttest.com/connecttest.txt",
    "http://www.msftconnecttest.com/redirect",
    "http://captive.apple.com/hotspot-detect.html",
    "http://detectportal.firefox.com/success.txt",
    "http://connectivitycheck.gstatic.com/generate_204",
    "http://www.gstatic.com/generate_204",
    "http://1.1.1.1/",
    "http://223.5.5.5/",
]

# 判定"在线"用的额外检测点 (任一返回预期内容即认为在线)
ONLINE_PROBES = [
    "http://connectivitycheck.gstatic.com/generate_204",
    "http://captive.apple.com/hotspot-detect.html",
    "http://223.5.5.5/generate_204",
]

# 门户返回"已经在线"的提示词
ALREADY_ONLINE_KEYS = ("已存在在线用户", "已在线", "已经在线", "存在在线用户")
# 门户返回"账号/密码错误"的提示词 (遇到后不应换协议连撞, 免得把门户顶出验证码)
AUTH_FAIL_KEYS = ("密码错误", "用户不存在", "账号不存在", "用户名或密码", "密码不正确", "认证失败")
# 门户要求验证码的提示词
CAPTCHA_KEYS = ("验证码", "validcode")

# 从响应体里挖门户地址: 直接 URL / meta refresh / JS 跳转
_URL_RE = re.compile(r'https?://[^\s"\'<>\\]+', re.I)
_META_RE = re.compile(r'url\s*=\s*["\']?(https?://[^\s"\'<>]+)', re.I)
_JS_RE = re.compile(r'(?:location\.(?:href|replace)\s*[=(]\s*|window\.open\()["\']'
                    r'(https?://[^\s"\'<>]+)', re.I)
# 内嵌在 JS 变量里的 queryString
_QS_IN_JS_RE = re.compile(r'queryString["\']?\s*[:=]\s*["\']([^"\']{10,})["\']', re.I)
# 直接内嵌的整段参数
_RAW_QS_RE = re.compile(r'((?:wlanuserip|wlanacname)=[^\s"\'<>]{10,})', re.I)


def _ensure_writable_dir():
    """确保配置/日志目录可写; 不可写时退到 %LOCALAPPDATA%\\CampusLogin"""
    global BASE_DIR, CONFIG_PATH, LOG_PATH, QS_CACHE_PATH
    try:
        os.makedirs(BASE_DIR, exist_ok=True)
        _probe = os.path.join(BASE_DIR, ".write_test")
        with open(_probe, "w", encoding="utf-8") as f:
            f.write("1")
        os.remove(_probe)
        return
    except OSError:
        pass
    fallback = os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "CampusLogin")
    os.makedirs(fallback, exist_ok=True)
    BASE_DIR = fallback
    CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
    LOG_PATH = os.path.join(BASE_DIR, "campus_login.log")
    QS_CACHE_PATH = os.path.join(BASE_DIR, "last_query_string.txt")


_ensure_writable_dir()


def setup_logging():
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    if not log.handlers:
        try:
            fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
            fh.setFormatter(fmt)
            log.addHandler(fh)
        except OSError:
            pass
        # windowed 打包后 sys.stdout 为 None, 此时不要加控制台 handler
        if sys.stdout is not None:
            sh = logging.StreamHandler(sys.stdout)
            sh.setFormatter(fmt)
            log.addHandler(sh)


# 首次运行(或配置文件丢失)时生成的基础模板, 账号密码留空由用户自己填
DEFAULT_CONFIG = {
    "username": "",
    "password": "",
    "service": "",
    "check_interval": 30,
    "retry_interval": 8,
    "captcha_cooldown": 600,
    "check_url": "http://connect.rom.miui.com/generate_204",
    "fallback_check_url": "http://www.msftconnecttest.com/connecttest.txt",
    "portal_host": "login.dgut.edu.cn",
    "user_index_hex": "",
}


def load_config():
    if not os.path.isfile(CONFIG_PATH):
        save_config(DEFAULT_CONFIG)
        return dict(DEFAULT_CONFIG)
    with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
        cfg = json.load(f)
    # 兼容旧配置文件: 缺字段用默认值补齐, 不多写文件
    for k, v in DEFAULT_CONFIG.items():
        cfg.setdefault(k, v)
    return cfg


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


# ---------- 开机自启动 (HKCU\Software\Microsoft\Windows\CurrentVersion\Run) ----------

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "CampusLogin"


def autostart_command():
    """自启动要写进注册表的命令行

    exe 运行 => 指向 exe 自身; 源码运行 => 用 pythonw.exe 拉起 GUI,
    走 pythonw 是为了不弹黑色控制台窗口
    """
    if getattr(sys, "frozen", False):
        return '"{}"'.format(os.path.abspath(sys.executable))
    script = os.path.abspath(os.path.join(BASE_DIR, "campus_gui.py"))
    py = os.path.abspath(sys.executable)
    pyw = os.path.join(os.path.dirname(py), "pythonw.exe")
    if os.path.isfile(pyw):
        py = pyw
    return '"{}" "{}"'.format(py, script)


def is_autostart_enabled():
    """读注册表判断当前是否已开启自启动"""
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, AUTOSTART_NAME)
    except OSError:
        return False
    return bool(value)


def set_autostart(enabled):
    """写入或删除自启动项, 返回 (成功与否, 错误信息)"""
    if winreg is None:
        return False, "当前平台不支持注册表自启动"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, AUTOSTART_NAME, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
    except OSError as e:
        return False, str(e)
    log.info("开机自启动已%s | %s", "开启" if enabled else "关闭", autostart_command())
    return True, ""


def http_get(url, timeout=8, follow_redirects=False):
    """GET 请求, 返回 (status, final_url, body_text, location)"""
    req = urlrequest.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        "Connection": "close",
    })
    opener = _opener_follow if follow_redirects else _opener_noredirect
    try:
        with opener.open(req, timeout=timeout) as resp:
            return (resp.status, resp.geturl(),
                    resp.read(8192).decode("utf-8", "ignore"), "")
    except HTTPError as e:
        loc = e.headers.get("Location") or ""
        try:
            body = e.read(8192).decode("utf-8", "ignore")
        except Exception:
            body = ""
        return e.code, e.url or url, body, loc
    except (URLError, OSError) as e:
        return -1, url, "", str(e)


def is_portal_url(u):
    return bool(u) and ("eportal" in u or "login.dgut" in u) and "?" in u


def clean_url(u):
    if not u:
        return ""
    u = u.strip().strip('"\'').replace("&amp;", "&")
    return u.rstrip(".,;)")


def rsa_encrypt_password(password, mac, exp_hex, mod_hex):
    """复现门户 security.js 的 RSAUtils.encryptedString

    前端原始逻辑 (login_bch.js / AuthInterFace.js):
        passwordMac = password + ">" + mac
        passwordEncode = passwordMac.split("").reverse().join("")   # 整体倒序
        encryptedString(key, passwordEncode)                        # 无填充裸 RSA

    security.js 的 encryptedString 不是标准 PKCS#1 填充:
      - 字符按 charCode 逐字节塞进数组, 末尾补 0 到 chunkSize 的整数倍
      - 每两个字节以小端合成一个 16bit digit, 整块当作大整数
      - 直接 pow(block, e, n), 无 padding
    明文只有几十字节, 远小于 128 字节的块长, 所以恒为单块
    """
    exp_hex = (exp_hex or "").strip()
    mod_hex = (mod_hex or "").strip()
    if not exp_hex or not mod_hex:
        raise ValueError("缺少 RSA 公钥")
    n = int(mod_hex, 16)
    e = int(exp_hex, 16)
    # 与门户 BigInt 的 16bit digit 对齐: 1024 位模数即 128 字节一块
    chunk = (n.bit_length() + 7) // 8
    if chunk % 2:
        chunk += 1
    raw = (password + ">" + (mac or "111111111"))[::-1]
    data = [ord(c) for c in raw]
    while len(data) % chunk:
        data.append(0)
    out = []
    for i in range(0, len(data), chunk):
        block = data[i:i + chunk]
        v = 0
        for j in range(chunk // 2):
            v |= (block[2 * j] + (block[2 * j + 1] << 8)) << (16 * j)
        out.append(format(pow(v, e, n), "x"))
    return " ".join(out)


def get_mac_from_query_string(query_string):
    """门户前端用 queryString 里的 mac 参与密码加密, 取不到时用 111111111"""
    if not query_string:
        return "111111111"
    try:
        params = urlparse.parse_qs(query_string, keep_blank_values=True)
        mac = (params.get("mac") or [""])[0].strip()
    except ValueError:
        mac = ""
    return mac or "111111111"


def fetch_page_info(cfg, query_string, scheme="https"):
    """取门户页面配置, 关键字段: passwordEncrypt / publicKeyExponent / publicKeyModulus"""
    if not query_string:
        return {}
    url = "{}://{}/eportal/InterFace.do?method=pageInfo".format(scheme, cfg["portal_host"])
    data = urlparse.urlencode({"queryString": query_string}).encode()
    req = urlrequest.Request(url, data=data, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Referer": "{}://{}/eportal/index.jsp".format(scheme, cfg["portal_host"]),
    })
    try:
        with _opener_follow.open(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8", "ignore"))
    except (HTTPError, URLError, OSError, ValueError) as e:
        log.warning("读取门户页面配置失败: %s", e)
        return {}


def captcha_active(cfg, query_string=None, scheme="https"):
    """门户当前是否还在要验证码

    pageInfo 返回的 validCodeUrl 非空, 说明这个会话已经被要求输验证码。
    pageInfo 是只读查询, 不消耗失败次数, 拿来当探针不会把状态拖得更糟。
    """
    qs = query_string or load_cached_qs() or fallback_query_string(cfg)
    if not qs:
        return False
    info = fetch_page_info(cfg, qs, scheme)
    return bool((info or {}).get("validCodeUrl"))


def find_portal_url(text, portal_host):
    """从响应体里找出门户地址"""
    if not text:
        return ""
    for rx in (_URL_RE, _META_RE, _JS_RE):
        for m in rx.finditer(text):
            cand = clean_url(m.group(m.lastindex or 0))
            if is_portal_url(cand) or (portal_host in cand and "?" in cand):
                return cand
    return ""


def find_query_string_in_body(text):
    """从响应体里挖内嵌的 queryString (JS 变量或裸参数串)"""
    if not text:
        return ""
    for rx in (_QS_IN_JS_RE, _RAW_QS_RE):
        m = rx.search(text)
        if m:
            qs = urlparse.unquote(m.group(1).strip())
            if "wlanuserip" in qs or "wlanacname" in qs:
                return qs
    return ""


def http_get_retry(url, timeout=6, tries=2, follow=False):
    """门户刚起来时偶尔会超时, 重试一次更稳"""
    last = (-1, url, "", "")
    for _ in range(tries):
        last = http_get(url, timeout=timeout, follow_redirects=follow)
        if last[0] != -1:
            return last
        time.sleep(1)
    return last


def is_online(cfg, urls=None):
    """返回 (是否在线, 断网时的门户重定向URL)
    多路投票: 任何一个检测点明确"在线"就算在线;
    全部拿不到在线证据才判离线 (避免单个域名 DNS 抽风就误判断网)
    urls 可显式指定检测点, 断网测试用它隔离真实网络结果"""
    portal_hint = ""
    if not urls:
        urls = [cfg["check_url"]] + ONLINE_PROBES + [cfg["fallback_check_url"]]
    seen = set()
    for url in urls:
        if url in seen:
            continue
        seen.add(url)
        status, final_url, body, loc = http_get(url, timeout=6)
        if status == 204:
            return True, ""
        if status == 200:
            # 内容型检测点: 拿到预期内容才算在线
            if "Microsoft Connect Test" in body or "<TITLE>Success</TITLE>" in body:
                return True, ""
            if cfg["portal_host"] not in (final_url or ""):
                cand = find_portal_url(body, cfg["portal_host"])
                if not cand and "eportal" not in (final_url or ""):
                    # 200 且内容正常但与检测点预期不符, 不表态
                    continue
        cand = (clean_url(loc) or
                (clean_url(final_url) if is_portal_url(final_url) else "") or
                find_portal_url(body, cfg["portal_host"]))
        if is_portal_url(cand) or cfg["portal_host"] in (final_url or ""):
            portal_hint = cand or portal_hint
    # 没有任何检测点给出"在线"证据 => 离线
    return False, portal_hint


def extract_query_string(location):
    """从门户 URL 提取 queryString (index.jsp 的整段 query)"""
    if not location:
        return ""
    q = urlparse.urlsplit(location)
    params = urlparse.parse_qs(q.query, keep_blank_values=True)
    for key in ("queryString", "userIndex"):
        if key in params:
            return params[key][0]
    return q.query


def fallback_query_string(cfg):
    """config 里缓存的 user_index_hex (旧会话, 仅兜底)"""
    hex_str = cfg.get("user_index_hex", "")
    try:
        return bytes.fromhex(hex_str).decode("utf-8", "ignore")
    except ValueError:
        return hex_str


def load_cached_qs():
    try:
        with open(QS_CACHE_PATH, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def save_cached_qs(qs):
    try:
        with open(QS_CACHE_PATH, "w", encoding="utf-8") as f:
            f.write(qs)
    except OSError:
        pass


def _is_online_response(status, final_url, body, loc, portal_host):
    """单次探测回包是否明确表明当前已在线"""
    if status == 204:
        return True
    if status == 200 and ("Microsoft Connect Test" in body or "<TITLE>Success</TITLE>" in body):
        return True
    for u in (loc or "", final_url or ""):
        if "redirectortosuccess" in u or "success.jsp" in u:
            return True
    return False


def discover_portal_detail(cfg, verbose=False):
    """断网时探测门户 URL 与本次会话参数
    返回 (portal_url, query_string, seen_online)"""
    host = cfg["portal_host"]
    probes = [cfg["check_url"]] + [u for u in PROBE_URLS if u != cfg["check_url"]]
    direct = ["http://%s/" % host,
              "http://%s/eportal/index.jsp" % host,
              "https://%s/eportal/index.jsp" % host]

    seen_online = False
    for url in probes + direct:
        # 纯 IP 探测在部分校园网出口会丢包超时, 单次短超时即可, 避免拖慢整轮探测
        is_ip_probe = url.startswith(("http://1.1.1.1", "http://223.5.5.5"))
        status, final_url, body, loc = http_get_retry(
            url, timeout=3 if is_ip_probe else 5, tries=1 if is_ip_probe else 2)
        if _is_online_response(status, final_url, body, loc, host):
            seen_online = True
        cands = [clean_url(loc),
                 clean_url(final_url) if is_portal_url(final_url) else "",
                 find_portal_url(body, host)]
        body_qs = find_query_string_in_body(body)
        if verbose:
            log.info("  探测 %s -> status=%s loc=%s body=%d字 内嵌参数=%s",
                     url, status, (loc or "-")[:70], len(body), "有" if body_qs else "无")
        for c in cands:
            if is_portal_url(c):
                return c, extract_query_string(c), seen_online
        if body_qs:
            return "", body_qs, seen_online
    return "", "", seen_online


def discover_portal_url(cfg, verbose=False):
    """断网时找到门户 URL / 本次会话参数
    返回 (portal_url, query_string), 都可能为空串"""
    portal_url, qs, _ = discover_portal_detail(cfg, verbose=verbose)
    return portal_url, qs


def do_login(cfg, query_string, scheme):
    """提交认证表单

    门户要求密码 RSA 加密 (pageInfo.passwordEncrypt=true), 明文提交会被
    服务端判为"用户不存在或者密码错误"。这里按前端逻辑先加密再提交。
    """
    login_url = "{}://{}/eportal/InterFace.do?method=login".format(scheme, cfg["portal_host"])

    password = cfg["password"]
    encrypt_flag = "false"
    info = fetch_page_info(cfg, query_string, scheme)
    if (info or {}).get("validCodeUrl"):
        # 当前会话已被标记要验证码, 再提交只会白送一次失败计数
        return {"result": "captcha_required", "msg": "门户要求验证码"}
    if str(info.get("passwordEncrypt", "")).strip().lower() == "true":
        mod_hex = info.get("publicKeyModulus") or ""
        exp_hex = info.get("publicKeyExponent") or ""
        if mod_hex and exp_hex:
            try:
                mac = get_mac_from_query_string(query_string)
                password = rsa_encrypt_password(cfg["password"], mac, exp_hex, mod_hex)
                encrypt_flag = "true"
                log.info("密码已按门户公钥加密后提交 (mac=%s)", mac)
            except (ValueError, TypeError) as e:
                log.warning("密码加密失败, 回退明文提交: %s", e)
        else:
            log.warning("门户要求密码加密但未取到公钥, 本次只能明文提交")

    # 门户前端对每个值做了两次 encodeURIComponent, 服务端同样解码两次
    def _q(v):
        return urlparse.quote(urlparse.quote(str(v), safe=""), safe="")

    body = "&".join([
        "userId=" + _q(cfg["username"]),
        "password=" + _q(password),
        "service=" + _q(cfg.get("service", "")),
        "queryString=" + _q(query_string),
        "operatorPwd=" + _q(""),
        "operatorUserId=" + _q(""),
        "validcode=" + _q(""),
        "passwordEncrypt=" + _q(encrypt_flag),
    ])
    req = urlrequest.Request(login_url, data=body.encode(), headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Referer": "{}://{}/eportal/index.jsp".format(scheme, cfg["portal_host"]),
    })
    try:
        with _opener_follow.open(req, timeout=10) as resp:
            text = resp.read().decode("utf-8", "ignore")
    except (HTTPError, URLError, OSError) as e:
        return {"result": "error", "msg": str(e)}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"result": "unknown", "msg": text[:200]}


def classify_result(result):
    """把门户返回分类: success / already / captcha / badparam / auth_fail / transport / fail"""
    res = str(result.get("result", "")).lower()
    msg = str(result.get("message") or result.get("msg") or "").strip()
    if res == "success":
        return "success", msg
    if res == "captcha_required":
        return "captcha", msg
    low = msg.lower()
    if any(k in msg for k in ALREADY_ONLINE_KEYS):
        return "already", msg
    if any(k in low for k in CAPTCHA_KEYS):
        return "captcha", msg
    if "设备未注册" in msg:
        return "badparam", msg
    if any(k in msg for k in AUTH_FAIL_KEYS):
        return "auth_fail", msg
    if res in ("error", "unknown"):
        return "transport", msg
    return "fail", msg


def try_reconnect(cfg, verbose=False):
    """自动认证入口, 串行执行, 同一时刻只允许一个登录流程在跑"""
    with _login_lock:
        return _try_reconnect_impl(cfg, verbose)


def _fail(reason, kind="fail"):
    """记录失败原因与分类并返回 False, 让 GUI/守护可精准处理"""
    global _last_fail_reason, _last_fail_kind
    _last_fail_reason = reason or "未知原因"
    _last_fail_kind = kind or "fail"
    return False


def _succeed():
    """清理失败与验证码命中状态"""
    global _last_fail_reason, _last_fail_kind, _captcha_hits
    _last_fail_reason = ""
    _last_fail_kind = ""
    _captcha_hits = 0
    return True


def last_fail_reason():
    """最近一次自动登录失败的原因 (空串表示没有失败记录)"""
    return _last_fail_reason


def last_fail_kind():
    """最近一次自动登录失败的类型 (auth_fail / captcha / online / no_param / transport / fail)"""
    return _last_fail_kind


def _enter_captcha_cooldown(cfg, why):
    """进入验证码冷却: 先换会话, 再按退避排下一次重试"""
    global _captcha_until
    reset_session()
    delay = _captcha_backoff(cfg)
    _captcha_until = time.time() + delay
    log.error("%s, 已重建会话, %d 秒后重试", why, delay)
    return _fail("%s, %d 秒后自动重试" % (why, delay), kind="captcha")


def _try_reconnect_impl(cfg, verbose=False):
    """断网后的完整自动认证流程
    设计原则: 每次最多尝试 2 次登录, 账号密码错误立即止损, 避免把门户打到出验证码"""
    global _captcha_until

    if not (cfg.get("username") or "").strip() or not cfg.get("password"):
        return _fail("请先填写学号和密码", kind="auth_fail")

    remain = int(_captcha_until - time.time())
    if remain > 0:
        # 验证码标记挂在会话上, 先换一个新会话试试, 换完就放行说明只是会话级限制
        if captcha_active(cfg):
            reset_session()
            if captcha_active(cfg):
                log.warning("换会话后门户仍要求验证码, 继续等待 %d 秒", remain)
                return _fail("门户要求验证码, 请手动登录一次 (%d 秒后重试)" % remain, kind="captcha")
        log.info("验证码限制已解除, 提前恢复自动重连")
        _captcha_until = 0.0

    portal_url, fresh_qs, seen_online = discover_portal_detail(cfg, verbose=verbose)
    if fresh_qs:
        log.info("已获取本次会话参数 (%d 字符)%s",
                 len(fresh_qs), " 含门户URL" if portal_url else " (来自响应体内嵌)")
    else:
        log.warning("未能抓取到门户参数%s", " (当前网络在线)" if seen_online else ", 只能尝试缓存参数")

    # 先访问门户页, 让服务端下发会话 Cookie (pageInfo / login 都依赖 JSESSIONID)
    warm_url = portal_url
    if not warm_url:
        src_qs = fresh_qs or load_cached_qs()
        if src_qs:
            warm_url = "https://{}/eportal/index.jsp?{}".format(cfg["portal_host"], src_qs)
    if warm_url:
        http_get(warm_url, timeout=8, follow_redirects=True)

    cached = load_cached_qs()
    candidates = []
    for q, tag in ((fresh_qs, "实时"), (cached, "上次成功"),
                   (fallback_query_string(cfg), "config缓存")):
        if q and all(q != c for c, _ in candidates):
            candidates.append((q, tag))
    if not candidates:
        if seen_online:
            log.info("当前网络已在线, 门户未返回登录参数")
            return _fail("当前已处于在线状态，门户未下发登录参数", kind="online")
        log.error("没有任何可用参数, 无法登录")
        return _fail("抓不到门户会话参数，若刚在网页端主动下线请等待约 1 分钟再试，或打开浏览器访问任意网页", kind="no_param")

    scheme = "https" if (portal_url or "").startswith("https") else "http"
    alt_scheme = "http" if scheme == "https" else "https"

    attempts = 0
    last_kind, last_msg = "fail", ""
    for qs, tag in candidates:
        if attempts >= 2:
            break
        attempts += 1
        result = do_login(cfg, qs, scheme)
        kind, msg = classify_result(result)
        last_kind, last_msg = kind, msg
        log.info("[%s/%s] 登录接口返回: %s", scheme, tag, msg or kind)

        if kind == "success":
            save_cached_qs(qs)
            return _succeed()
        if kind == "already":
            # 门户说已经在线了, 说明其实没断, 直接算成功
            log.info("门户提示已存在在线用户, 视为在线")
            return _succeed()
        if kind == "captcha":
            return _enter_captcha_cooldown(cfg, "门户要求验证码")
        if kind == "auth_fail":
            return _fail("账号或密码错误: %s" % (msg or "请核对学号与密码"), kind="auth_fail")
        if kind == "badparam":
            continue  # 参数过期, 换下一个候选
        if kind != "transport":
            break  # 门户已返回明确业务拒绝, 不再换协议盲撞
        # 传输/握手类失败: 换协议再试一次
        if attempts < 2:
            attempts += 1
            result = do_login(cfg, qs, alt_scheme)
            kind, msg = classify_result(result)
            last_kind, last_msg = kind, msg
            log.info("[%s/%s] 登录接口返回: %s", alt_scheme, tag, msg or kind)
            if kind in ("success", "already"):
                if kind == "success":
                    save_cached_qs(qs)
                return _succeed()
            if kind == "captcha":
                return _enter_captcha_cooldown(cfg, "门户要求验证码")
            if kind == "auth_fail":
                return _fail("账号或密码错误: %s" % (msg or "请核对学号与密码"), kind="auth_fail")
    # 本轮都以普通失败收场, 但服务端的失败计数可能已经顶到阈值,
    # 用 pageInfo 复查一次, 免得下一轮白白多撞一次把状态拖得更死
    if captcha_active(cfg):
        return _enter_captcha_cooldown(cfg, "连续失败触发了门户验证码")
    return _fail(last_msg or "门户拒绝了本次登录 (%s)" % last_kind, kind=last_kind)


def captcha_remaining():
    """距离验证码状态解除还剩多少秒 (0 表示正常)"""
    return max(0, int(_captcha_until - time.time()))


def _captcha_backoff(cfg):
    """验证码冷却时长: 按连续命中次数指数退避

    第一次只等 60 秒 —— 验证码标记挂在会话上, 换会话通常立刻就能过;
    真遇上按 IP 记的硬限制才会一次次撞上, 这时退避逐步拉到 captcha_cooldown。
    """
    global _captcha_hits
    _captcha_hits += 1
    cap = max(60, int(cfg.get("captcha_cooldown", 600)))
    return min(cap, 60 * (2 ** (_captcha_hits - 1)))


# 测试专用的不可达地址 (127.0.0.1:9 是 discard 端口, 本机没有服务监听)
DEAD_CHECK_URL = "http://127.0.0.1:9/generate_204"
_USER_INDEX_RE = re.compile(r"userIndex=([A-Za-z0-9_.-]+)")


def fetch_user_index(cfg):
    """在线状态下从 redirectortosuccess.jsp 提取当前会话的 userIndex"""
    host = cfg["portal_host"]
    for scheme in ("https", "http"):
        url = "%s://%s/eportal/redirectortosuccess.jsp" % (scheme, host)
        status, final_url, body, loc = http_get(url, timeout=6, follow_redirects=True)
        for text in (final_url, loc, body):
            m = _USER_INDEX_RE.search(text or "")
            if m:
                return m.group(1)
    return ""


def portal_logout(cfg, user_index):
    """向门户提交主动下线请求, 返回 (是否返回成功, 提示信息)"""
    if not user_index:
        return False, "缺少 userIndex"
    host = cfg["portal_host"]
    body = urlparse.urlencode({"userIndex": user_index}).encode()
    last_err = ""
    for scheme in ("https", "http"):
        url = "%s://%s/eportal/InterFace.do?method=logout" % (scheme, host)
        req = urlrequest.Request(url, data=body, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Referer": "%s://%s/eportal/success.jsp" % (scheme, host),
        })
        try:
            with _opener_follow.open(req, timeout=8) as resp:
                raw = resp.read().decode("utf-8", "ignore")
            data = json.loads(raw)
            ok = str(data.get("result", "")).lower() == "success"
            msg = str(data.get("message") or data.get("msg") or data.get("result") or "").strip()
            log.info("[下线] %s -> result=%s msg=%s", scheme, data.get("result"), msg)
            return ok, msg
        except (HTTPError, URLError, OSError, ValueError) as e:
            last_err = str(e)
    return False, last_err or "下线请求失败"


def check_portal_reachable(cfg):
    """检查直连门户的 HTTP/HTTPS(SECLEVEL=1) 与基本连通性"""
    host = cfg["portal_host"]
    for scheme in ("https", "http"):
        url = "%s://%s/eportal/redirectortosuccess.jsp" % (scheme, host)
        status, _final, _body, _loc = http_get(url, timeout=6, follow_redirects=True)
        if status in (200, 302):
            return True, "%s 连通正常 (%s)" % (scheme.upper(), status)
    return False, "无法直连门户 %s (请检查校园网连接或代理设置)" % host


def _wait_and_reconnect(cfg, started, detect_ms, verbose=True, wait_seconds=75, status_cb=None):
    """离线状态下的实测重连流程, 兼容网页端主动下线后约 1 分钟释放会话的冷却窗口"""
    def _emit(msg):
        if status_cb:
            status_cb(msg)

    deadline = time.time() + max(10, wait_seconds)
    login_attempts = 0
    tried_without_fresh = False

    while True:
        # 1) 先看是否已恢复在线
        if is_online(cfg)[0]:
            cost = time.time() - started
            log.info("[测试] 网络已恢复在线, 总耗时 %.1f 秒", cost)
            return True, "测试通过: 检测 %.0f ms + 重连成功 (总耗时 %.1f 秒)" % (detect_ms, cost)

        portal_url, fresh_qs, _ = discover_portal_detail(cfg, verbose=verbose)
        should_try = bool(fresh_qs) or not tried_without_fresh
        if should_try:
            if not fresh_qs:
                tried_without_fresh = True
            _emit("正在抓取门户参数并加密提交认证...")
            ok = try_reconnect(cfg, verbose=verbose)
            kind = last_fail_kind()
            if ok:
                # 部分网关认证通过后需 1 秒放行流量
                if not is_online(cfg)[0]:
                    time.sleep(1.5)
                cost = time.time() - started
                log.info("[测试] 认证层通过, 总耗时 %.1f 秒", cost)
                return True, "测试通过: 检测 %.0f ms + 真实重连成功 (总耗时 %.1f 秒)" % (detect_ms, cost)

            if kind in ("auth_fail", "captcha"):
                log.warning("[测试] 停止重试 (%s): %s", kind, _last_fail_reason)
                return False, "测试失败: %s" % _last_fail_reason

            if kind not in ("no_param", "online"):
                login_attempts += 1
                if login_attempts >= 2:
                    return False, "测试失败: %s（已停止重试以免触发验证码；若刚主动下线请满 1 分钟后再试）" % _last_fail_reason

        rem = int(deadline - time.time())
        if rem <= 0:
            break

        step = 15 if login_attempts > 0 else 4
        wait_step = min(step, rem)
        for left in range(wait_step, 0, -1):
            total_left = int(deadline - time.time())
            if login_attempts > 0:
                _emit("门户暂未放行 (%s), 等待冷却后重试 (%d 秒)..." % (_last_fail_reason[:24], total_left))
            else:
                _emit("当前离线，等待网关释放并下发门户参数 (剩余等待 %d 秒)..." % total_left)
            time.sleep(1)

    cost = time.time() - started
    reason = _last_fail_reason or "等待 %d 秒仍未抓到门户会话参数" % wait_seconds
    log.warning("[测试] 认证层超时失败: %s (总耗时 %.1f 秒)", reason, cost)
    return False, "测试失败: %s" % reason


def offline_test(cfg, verbose=True, allow_logout=False, status_cb=None, wait_seconds=75):
    """断网测试

    第一段 检测层 —— 用不可达地址喂给 is_online, 确认"网断了程序能发现"
    第二段 认证层 ——
      - 若当前本就离线 (含刚在网页端主动下线): 等待门户释放并实测完整重连 (兼容 ~1 分钟冷却)
      - 若当前在线且 allow_logout=True: 先向门户申请下线, 再等待并实测自动重连
      - 若当前在线且 allow_logout=False: 做不断网自检 (检测层 + 门户连通 + 公钥加密), 如实告知在线不校验密码

    返回 (是否通过, 给用户看的摘要)
    """
    def _emit(msg):
        log.info("[测试] %s", msg)
        if status_cb:
            status_cb(msg)

    started = time.time()
    _emit("开始断网测试")

    if not (cfg.get("username") or "").strip() or not cfg.get("password"):
        return False, "请先填写学号和密码，再进行断网测试"

    rem = captcha_remaining()
    if rem > 0 and captcha_active(cfg):
        return False, "门户处于验证码冷却中 (剩余 %d 秒)，请先手动登录一次解除" % rem

    _emit("第 1/2 步: 验证断网检测层...")
    t0 = time.time()
    online, _ = is_online(cfg, urls=[DEAD_CHECK_URL])
    detect_ms = (time.time() - t0) * 1000
    if online:
        log.error("[测试] 检测层异常: 不可达地址仍被判为在线")
        return False, "检测层异常: 不可达地址被误判为在线"
    log.info("[测试] 检测层正常: 不可达地址判为离线 (%.0f ms)", detect_ms)

    _emit("第 2/2 步: 检查当前真实网络状态...")
    real_online, _ = is_online(cfg)
    if real_online and not allow_logout:
        _emit("当前已在线，正在验证门户连通与本地加密 (不断网)...")
        ok_reach, reach_msg = check_portal_reachable(cfg)
        if not ok_reach:
            return False, "检测层正常 (%.0f ms)，但%s" % (detect_ms, reach_msg)

        # 若有缓存参数, 顺带只读拉取一次公钥并验证本地 RSA 加密流程, 不发 login 请求
        qs_cached = load_cached_qs()
        crypto_note = ""
        if qs_cached:
            info = fetch_page_info(cfg, qs_cached, "https")
            mod_hex = info.get("publicKeyModulus") or ""
            exp_hex = info.get("publicKeyExponent") or ""
            if mod_hex and exp_hex:
                rsa_encrypt_password(cfg["password"], get_mac_from_query_string(qs_cached), exp_hex, mod_hex)
                crypto_note = " + RSA公钥加密自检通过"
        return True, (
            "不断网自检通过: 检测层 %.0f ms (%s%s)。"
            "当前处于在线状态，门户在线时不校验密码；如需验证真实断网重连，请重新点「断网测试」并选择主动下线实测"
        ) % (detect_ms, reach_msg, crypto_note)

    if real_online and allow_logout:
        _emit("正在获取在线会话并向门户申请下线...")
        ui = fetch_user_index(cfg)
        if not ui:
            return False, "未获取到当前会话 userIndex，请先在网页端点击下线后再试"
        ok_out, out_msg = portal_logout(cfg, ui)
        if not ok_out:
            log.warning("[测试] 下线接口返回非 success: %s (继续轮询确认是否已断开)", out_msg)

        # 等待网关真实踢线 (最多 18 秒; 若仍在线说明网关未断开)
        dropped = False
        for i in range(9):
            _emit("已提交下线请求，等待网关断开连接 (%d 秒)..." % (i * 2))
            time.sleep(2)
            if not is_online(cfg)[0]:
                dropped = True
                break
        if not dropped:
            return False, (
                "已提交下线请求 (%s)，但 18 秒内网络仍保持在线；"
                "可在网页端手动点击「下线」后，再点「断网测试」验证自动重连"
            ) % (out_msg or "无返回信息")

    return _wait_and_reconnect(
        cfg, started, detect_ms, verbose=verbose, wait_seconds=wait_seconds, status_cb=status_cb)


def diagnose(cfg):
    """打印每个探测地址的真实回包, 便于断网时定位"""
    log.info("=== 断网诊断开始 ===")
    online, loc = is_online(cfg)
    log.info("在线判定: %s  提示URL: %s", "在线" if online else "离线", (loc or "-")[:100])
    host = cfg["portal_host"]
    for url in [cfg["check_url"]] + [u for u in PROBE_URLS if u != cfg["check_url"]]:
        status, final_url, body, location = http_get_retry(url, timeout=6)
        log.info("--- %s", url)
        log.info("    status=%s", status)
        log.info("    location=%s", (location or "-")[:160])
        log.info("    final=%s", (final_url or "-")[:160])
        snippet = re.sub(r"\s+", " ", body[:200]) if body else "-"
        log.info("    body=%s", snippet)
        found = find_portal_url(body, host)
        log.info("    解析出门户URL=%s", found or "-")
    log.info("=== 诊断结束 ===")


def main():
    setup_logging()
    cfg = load_config()

    if not cfg.get("password"):
        log.warning("config.json 里还没填密码, 只能检测不能登录!")

    if "--diag" in sys.argv:
        diagnose(cfg)
        return

    if "--check" in sys.argv:
        online, loc = is_online(cfg)
        log.info("网络状态: %s", "在线" if online else "离线")
        if not online and loc:
            log.info("门户地址: %s", loc[:150])
        return

    if "--test" in sys.argv:
        real = "--real" in sys.argv
        ok, msg = offline_test(cfg, verbose=True, allow_logout=real)
        log.info("断网测试结果: %s | %s", "通过" if ok else "失败", msg)
        sys.exit(0 if ok else 1)

    if "--login" in sys.argv:
        online, loc = is_online(cfg)
        log.info("当前网络状态: %s", "在线" if online else "离线")
        if online and "--force" not in sys.argv:
            log.info("已在线, 无需登录")
            return
        ok = try_reconnect(cfg, verbose=True)
        log.info("登录结果: %s", "成功" if ok else "失败")
        return

    log.info("校园网守护启动, 每 %s 秒检测一次 (Ctrl+C 退出)", cfg["check_interval"])
    last_online = None
    fail_count = 0
    while True:
        try:
            online, loc = is_online(cfg)
            if online:
                if last_online is False:
                    log.info("网络已恢复在线")
                elif last_online is None:
                    log.info("在线")
                fail_count = 0
            else:
                log.info("检测到断网! 开始自动认证...")
                ok = try_reconnect(cfg)
                if ok:
                    log.info("重连成功!")
                    online = True
                    fail_count = 0
                else:
                    fail_count += 1
                    log.warning("重连失败 (第 %d 次) | %s", fail_count, _last_fail_reason)
            last_online = online
        except Exception as e:
            log.exception("发生异常: %s", e)
        # 断网时用更短的间隔快速重试; 账号密码错误时降频防反复撞门户
        if last_online:
            sleep_sec = cfg["check_interval"]
        elif last_fail_kind() == "auth_fail":
            sleep_sec = max(cfg["check_interval"], 120)
        else:
            sleep_sec = cfg.get("retry_interval", 8)
        time.sleep(sleep_sec)


if __name__ == "__main__":
    main()
