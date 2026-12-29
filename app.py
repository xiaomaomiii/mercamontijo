# -*- coding: utf-8 -*-
"""MERCAMONTIJO 会员中心（Render 云端服务）

- 顾客端：手机号 / 卡号 / 邮箱 + 密码登录；店员开号后首次登录完成注册（姓名 / 身份证 / 电话 / 邮箱）并设置新密码；查看储值余额 / 累计消费 / 储值流水（首页最近 5 条 + 全部记录页）/ 电子会员码。
- 门店端：pda_server 定时把凌扬会员快照推上来；本服务下发顾客注册资料（pending_profile）等待门店写回 t_vip_info。
- 存储：GitHub 私有仓库（Contents API）当硬盘，data/*.json 为唯一持久化数据。
- 只用 Python 标准库，Render 免费 Web Service 直接 `python app.py` 即可。
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

# ---------------- 配置（全部走 Render 环境变量） ----------------
PORT = int(os.environ.get('PORT', '10000') or 10000)
GITHUB_TOKEN = (os.environ.get('GITHUB_TOKEN') or '').strip()
GITHUB_REPO = (os.environ.get('GITHUB_REPO') or 'xiaomaomiii/mercamontijo-data').strip()
GITHUB_BRANCH = (os.environ.get('GITHUB_BRANCH') or 'main').strip()
SYNC_KEY = (os.environ.get('SYNC_KEY') or '').strip()
SESSION_SECRET = (os.environ.get('SESSION_SECRET') or '').strip()
if not SESSION_SECRET:
    SESSION_SECRET = secrets.token_hex(32)
    print('WARN: SESSION_SECRET 未设置，本次进程使用随机密钥（重启后顾客需重新登录）', flush=True)
TOKEN_TTL = int(os.environ.get('VIP_TOKEN_TTL', str(7 * 24 * 3600)))
REDEEM_RATE = float(os.environ.get('VIP_REDEEM_RATE', '100') or 100)   # 多少积分换 1 欧元
REDEEM_EUR = float(os.environ.get('VIP_REDEEM_EUR', '1.00') or 1.00)   # 每份兑换的欧元
STORE_NAME = (os.environ.get('VIP_STORE_NAME') or 'MERCAMONTIJO').strip()[:40]
if STORE_NAME.upper() in ('CJ', 'JD'):
    STORE_NAME = 'MERCAMONTIJO'      # 品牌固定 MERCAMONTIJO，绝不显示 CJ/JD
CANONICAL_HOST = (os.environ.get('VIP_CANONICAL_HOST') or '').strip().lower()
if CANONICAL_HOST.startswith('https://'):
    CANONICAL_HOST = CANONICAL_HOST[8:].strip('/')
elif CANONICAL_HOST.startswith('http://'):
    CANONICAL_HOST = CANONICAL_HOST[7:].strip('/')
GITHUB_API = 'https://api.github.com'
GH_TIMEOUT = 25
# 微信公众号（可选）：配置后网页分享到微信好友/朋友圈可自定义标题、描述、logo
WX_APPID = (os.environ.get('WX_APPID') or '').strip()
WX_APPSECRET = (os.environ.get('WX_APPSECRET') or '').strip()
WX_VERIFY_TEXT = (os.environ.get('WX_VERIFY_TEXT') or '').strip()
# v1.47: 会员注册链接（WhatsApp 发送；官方 Cloud API 未配置时门店面板用 wa.me 手动转发）
PUBLIC_URL = (os.environ.get('PUBLIC_URL') or 'https://mercamontijo.onrender.com').strip().rstrip('/')
try:
    INVITE_TTL = int(os.environ.get('VIP_INVITE_TTL', str(7 * 24 * 3600)) or (7 * 24 * 3600))
except Exception:
    INVITE_TTL = 7 * 24 * 3600
if INVITE_TTL < 300:
    INVITE_TTL = 300
WA_TOKEN = (os.environ.get('WA_TOKEN') or '').strip()
WA_PHONE_ID = (os.environ.get('WA_PHONE_NUMBER_ID') or '').strip()
WA_TEMPLATE = (os.environ.get('WA_TEMPLATE_NAME') or 'registro_cliente').strip()
WA_TEMPLATE_LANG = (os.environ.get('WA_TEMPLATE_LANG') or 'es').strip()
WA_GRAPH_VERSION = (os.environ.get('WA_GRAPH_VERSION') or 'v21.0').strip()
WA_DEFAULT_CC = re.sub(r'\D', '', os.environ.get('WA_DEFAULT_CC') or '34') or '34'

HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(HERE, 'web')

FILES = {
    'members': ('data/members.json',
                {'schema': 1, 'updated': 0, 'store': {'name': STORE_NAME}, 'members': {}}),
    'auth': ('data/auth.json', {'schema': 1, 'updated': 0, 'auth': {}}),
    'flows': ('data/flows.json', {'schema': 1, 'updated': 0, 'flows': {}}),
    'redeems': ('data/redeems.json', {'schema': 1, 'updated': 0, 'seq': 0, 'requests': []}),
    'invites': ('data/invites.json', {'schema': 1, 'updated': 0, 'invites': {}}),
}

CARD_RE = re.compile(r'^[0-9A-Za-z_-]{4,30}$')
_ID_LETTERS = 'TRWAGMYFPDXBNJZSQVHLCKE'


def valid_idcard(value):
    """v1.55: 西班牙 DNI（8 位数字+字母）或 NIE（X/Y/Z+7 位数字+字母），允许空格/点/连字符并校验控制字母。"""
    s = re.sub(r'[\s.\-]', '', str(value or '')).upper()
    if re.match(r'^\d{8}[A-Z]$', s):
        return s if _ID_LETTERS[int(s[:8]) % 23] == s[8] else ''
    if re.match(r'^[XYZ]\d{7}[A-Z]$', s):
        n = str('XYZ'.index(s[0])) + s[1:8]
        return s if _ID_LETTERS[int(n) % 23] == s[8] else ''
    return ''


def _now():
    return int(time.time())


# v1.63: 会员等级 6 档，前易后难（1% / 1.5% / 2.1% / 2.8% / 3.6% / 4.8%）
VIP_LEVELS = (
    ('base',     0.0,   1.0,  100.0,  'silver'),
    ('silver',   100.0, 1.5,  300.0,  'gold'),
    ('gold',     300.0, 2.1,  600.0,  'platinum'),
    ('platinum', 600.0, 2.8,  1200.0, 'black'),
    ('black',    1200.0, 3.6, 5000.0, 'diamond'),
    ('diamond',  5000.0, 4.8, None,   None),
)


def vip_level(spent):
    s = round(float(spent or 0), 2)
    code, minimum, rate, next_min, next_code = VIP_LEVELS[0]
    for item in VIP_LEVELS:
        if s >= item[1]:
            code, minimum, rate, next_min, next_code = item
    gap = round(next_min - s, 2) if next_min is not None else 0.0
    progress = 100.0 if next_min is None else max(0.0, min(100.0, (s - minimum) / (next_min - minimum) * 100.0))
    return {'code': code, 'rate': rate, 'min': minimum, 'spent': s,
            'next_code': next_code, 'next_min': next_min, 'gap': gap,
            'progress': round(progress, 1)}


def _ts():
    return time.strftime('%Y-%m-%d %H:%M:%S')


def _profile_done(m):
    if not isinstance(m, dict):
        return False
    return bool(str(m.get('name') or '').strip() and str(m.get('idcard') or '').strip()
                and str(m.get('phone') or '').strip() and str(m.get('email') or '').strip())


def _log(*a):
    try:
        print(time.strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)
    except Exception:
        pass


# ---------------- GitHub Contents API 存储 ----------------
class GitHubError(Exception):
    pass


def _gh_call(method, path, payload=None):
    url = GITHUB_API + path
    headers = {
        'Authorization': 'Bearer ' + GITHUB_TOKEN,
        'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent': 'Mercamontijo-VIP/1.0',
    }
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json; charset=utf-8'
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=GH_TIMEOUT) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        body = b''
        try:
            body = e.read()
        except Exception:
            pass
        if e.code == 404:
            return 404, body
        msg = ''
        try:
            msg = json.loads(body.decode('utf-8', 'replace')).get('message', '')
        except Exception:
            msg = body.decode('utf-8', 'replace')[:200]
        raise GitHubError('GitHub %s %s -> %s %s' % (method, path, e.code, msg))
    except Exception as e:
        raise GitHubError('GitHub 网络错误: %s' % str(e)[:200])


def _gh_get_file(path):
    if not GITHUB_TOKEN:
        raise GitHubError('GITHUB_TOKEN 未配置')
    p = '/repos/%s/contents/%s?ref=%s' % (GITHUB_REPO, path, GITHUB_BRANCH)
    code, body = _gh_call('GET', p)
    if code == 404:
        return None, None
    obj = json.loads(body.decode('utf-8'))
    content = base64.b64decode(obj.get('content') or '')
    return content.decode('utf-8'), obj.get('sha') or ''


def _gh_put_file(path, text, sha, message):
    payload = {
        'message': message[:200],
        'content': base64.b64encode(text.encode('utf-8')).decode('ascii'),
        'branch': GITHUB_BRANCH,
    }
    if sha:
        payload['sha'] = sha
    p = '/repos/%s/contents/%s' % (GITHUB_REPO, path)
    code, body = _gh_call('PUT', p, payload)
    try:
        r = json.loads(body.decode('utf-8'))
        new_sha = ((r.get('content') or {}).get('sha')) or ''
    except Exception:
        new_sha = ''
    return new_sha


class Store(object):
    """内存缓存 + GitHub 持久化。免费版只有一个实例，所有写操作在锁内完成。"""

    def __init__(self):
        self.lock = threading.RLock()
        self.loaded = False
        self.loading = False
        self.data = {}
        self.raws = {}
        self.shas = {}
        for k, (_p, d) in FILES.items():
            self.data[k] = json.loads(json.dumps(d))

    def ensure_loaded(self):
        if self.loaded:
            return
        with self.lock:
            if self.loaded:
                return
            last = None
            for _ in range(3):
                try:
                    new_data, new_raws, new_shas = {}, {}, {}
                    for name, (path, default) in FILES.items():
                        text, sha = _gh_get_file(path)
                        if text is None:
                            new_data[name] = json.loads(json.dumps(default))
                            new_raws[name] = ''
                            new_shas[name] = ''
                        else:
                            obj = json.loads(text)
                            if not isinstance(obj, dict):
                                raise GitHubError('数据文件格式错误: ' + path)
                            new_data[name] = obj
                            new_raws[name] = self._serialize(obj)
                            new_shas[name] = sha
                    self.data = new_data
                    self.raws = new_raws
                    self.shas = new_shas
                    self.loaded = True
                    _log('GitHub 数据已加载', GITHUB_REPO, {k: len(self.raws[k]) for k in self.raws})
                    return
                except Exception as e:
                    last = e
                    time.sleep(0.8)
            raise GitHubError('加载数据失败: %s' % last)

    @staticmethod
    def _serialize(obj):
        return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=1)

    def _save_data(self, name, new_data, message):
        """把 new_data 写到 GitHub 并更新缓存；内容没变则跳过（不产生 commit）。
        顶层 updated 只是时间戳，不参与“内容是否变化”的比较，避免空跑产生提交。"""
        old = self.data.get(name) or {}
        a = {k: v for k, v in (old or {}).items() if k != 'updated'}
        b = {k: v for k, v in (new_data or {}).items() if k != 'updated'}
        if json.dumps(a, ensure_ascii=False, sort_keys=True) == json.dumps(b, ensure_ascii=False, sort_keys=True):
            return False
        new_data = dict(new_data)
        new_data['updated'] = _now()
        text = self._serialize(new_data)
        if not GITHUB_TOKEN:
            raise GitHubError('GITHUB_TOKEN 未配置')
        path = FILES[name][0]
        sha = self.shas.get(name) or ''
        last_err = None
        for attempt in range(4):
            try:
                new_sha = _gh_put_file(path, text, sha, message)
                self.data[name] = new_data
                self.raws[name] = text
                if new_sha:
                    self.shas[name] = new_sha
                return True
            except GitHubError as e:
                last_err = e
                s = str(e)
                # sha 冲突（仓库被外部改动）→ 取最新 sha 重试
                if '409' in s or '422' in s or 'sha' in s.lower():
                    try:
                        _t, latest_sha = _gh_get_file(path)
                        sha = latest_sha or ''
                    except Exception:
                        pass
                    time.sleep(0.4 + attempt * 0.3)
                    continue
                time.sleep(0.6 + attempt * 0.5)
        raise last_err or GitHubError('保存数据失败: ' + path)

    def _get(self, name):
        return self.data.get(name) or {}

    # ---- 门店同步 ----
    def push(self, payload):
        if not isinstance(payload, dict):
            raise ValueError('payload')
        members_in = payload.get('members')
        auth_in = payload.get('auth')
        flows_in = payload.get('flows')
        store_in = payload.get('store') if isinstance(payload.get('store'), dict) else {}
        if not isinstance(members_in, list) or len(members_in) > 50000:
            raise ValueError('members')
        if not isinstance(auth_in, dict) or len(auth_in) > 50000:
            raise ValueError('auth')
        if not isinstance(flows_in, dict):
            raise ValueError('flows')
        cleaned_members = {}
        for m in members_in:
            if not isinstance(m, dict):
                continue
            card = str(m.get('card') or '').strip()
            if not CARD_RE.match(card):
                continue
            try:
                h = int(m.get('h') or 0)
            except Exception:
                h = 0
            def num(k, nd=2):
                try:
                    return round(float(m.get(k) or 0), nd)
                except Exception:
                    return 0.0
            cleaned_members[card] = {
                'h': h, 'card': card,
                'name': str(m.get('name') or '').strip()[:120],
                'phone': str(m.get('phone') or '').strip()[:100],
                'idcard': str(m.get('idcard') or '').strip()[:30],
                'email': str(m.get('email') or '').strip().lower()[:120],
                'kl': int(m.get('kl') or 0),
                'kl_name': str(m.get('kl_name') or '').strip()[:60],
                'points': num('points'), 'balance': num('balance'),
                'spent': num('spent'),
                'created': str(m.get('created') or '')[:19],
                'void': int(m.get('void') or 0),
            }
        cleaned_auth = {}
        for card, rec in auth_in.items():
            card = str(card or '').strip()
            if not CARD_RE.match(card) or not isinstance(rec, dict):
                continue
            salt = str(rec.get('salt') or '').strip()
            hsh = str(rec.get('hash') or '').strip()
            if not salt or not hsh or len(salt) > 80 or len(hsh) > 200:
                continue
            try:
                bytes.fromhex(salt)
            except Exception:
                continue
            cleaned_auth[card] = {'v': 1, 'salt': salt, 'hash': hsh,
                                  'must_change': 1 if int(rec.get('must_change') or 0) else 0,
                                  'updated': str(rec.get('updated') or '')[:19]}
        cleaned_flows = {}
        for card, f in flows_in.items():
            card = str(card or '').strip()
            if not CARD_RE.match(card) or not isinstance(f, dict):
                continue
            item = {}
            for key in ('points', 'czk'):
                arr = f.get(key)
                item[key] = list(arr)[:150] if isinstance(arr, list) else []
            cleaned_flows[card] = item

        with self.lock:
            self.ensure_loaded()
            old = self._get('members')
            old_members = old.get('members') if isinstance(old.get('members'), dict) else {}
            if not cleaned_members and old_members:
                raise ValueError('refuse_empty_members')
            # v1.46: 会员被删除后，云端同步清理其密码 / 流水 / 待处理项，避免残留
            cleaned_auth = {_c: _r for _c, _r in cleaned_auth.items() if _c in cleaned_members}
            cleaned_flows = {_c: _f for _c, _f in cleaned_flows.items() if _c in cleaned_members}
            pending_profile = {}
            for _c, _pp in (old.get('pending_profile') or {}).items():
                _c = str(_c or '').strip()
                if _c in cleaned_members and CARD_RE.match(_c) and isinstance(_pp, dict):
                    _pp = {'name': str(_pp.get('name') or '').strip()[:120],
                           'idcard': str(_pp.get('idcard') or '').strip().upper()[:30],
                           'phone': str(_pp.get('phone') or '').strip()[:100],
                           'email': str(_pp.get('email') or '').strip().lower()[:120],
                           'updated': str(_pp.get('updated') or '')[:19]}
                    pending_profile[_c] = _pp
                    if _c in cleaned_members:
                        for _k in ('name', 'idcard', 'phone', 'email'):
                            cleaned_members[_c][_k] = _pp[_k]
            old_auth_data = self._get('auth') or {}
            old_auth = old_auth_data.get('auth') or {}
            # 仅当现有会员的旧密码全部消失时才拒绝（全员无密码属于合法状态；删除会员不算异常）
            if not cleaned_auth and old_auth and any(_c in old_auth for _c in cleaned_members):
                raise ValueError('refuse_empty_auth')
            pending_auth = {}
            for _c, _prec in (old_auth_data.get('pending_auth') or {}).items():
                _c = str(_c or '').strip()
                if _c in cleaned_members and CARD_RE.match(_c) and isinstance(_prec, dict):
                    pending_auth[_c] = dict(_prec)
            # 顾客已在网站改密、门店还没确认前：门店推来的旧密码不能覆盖云端新密码
            for _c, _prec in pending_auth.items():
                if _c not in cleaned_auth or not self._same_pwd(cleaned_auth.get(_c), _prec):
                    cleaned_auth[_c] = dict(old_auth.get(_c) or _prec)
            t = _now()
            new_members = {
                'schema': 1, 'updated': t,
                'store': {'name': STORE_NAME},
                'members': cleaned_members,
                'pending_profile': pending_profile,
            }
            new_auth = {'schema': 1, 'updated': t, 'auth': cleaned_auth,
                        'pending_auth': pending_auth}
            new_flows = {'schema': 1, 'updated': t, 'flows': cleaned_flows}
            changed = []
            if self._save_data('members', new_members, 'vip: sync members'):
                changed.append('members')
            if self._save_data('auth', new_auth, 'vip: sync auth'):
                changed.append('auth')
            if self._save_data('flows', new_flows, 'vip: sync flows'):
                changed.append('flows')
            # v1.47: 删除会员 / 过期后同步清理其注册邀请链接
            old_inv_data = self._get('invites') or {}
            old_inv = old_inv_data.get('invites') if isinstance(old_inv_data.get('invites'), dict) else {}
            if old_inv:
                pruned_inv = self.clean_invites(old_inv, cleaned_members)
                if pruned_inv != old_inv:
                    new_inv = dict(old_inv_data)
                    new_inv['schema'] = 1
                    new_inv['updated'] = t
                    new_inv['invites'] = pruned_inv
                    if self._save_data('invites', new_inv, 'vip: prune invites'):
                        changed.append('invites')
            return {'changed': changed, 'members': len(cleaned_members),
                    'auth': len(cleaned_auth), 'ts': t}

    def pending_redeems(self):
        with self.lock:
            self.ensure_loaded()
            reqs = self._get('redeems').get('requests') or []
            return [dict(r) for r in reqs if isinstance(r, dict) and r.get('status') == 'pending']

    def ack_redeem(self, rid, ok, note=''):
        rid = str(rid or '').strip()
        with self.lock:
            self.ensure_loaded()
            old = self._get('redeems')
            reqs = [dict(r) for r in (old.get('requests') or []) if isinstance(r, dict)]
            hit = None
            for r in reqs:
                if str(r.get('id')) == rid:
                    hit = r
                    break
            if hit is None:
                raise ValueError('request_not_found')
            if hit.get('status') == 'pending':
                hit['status'] = 'done' if ok else 'failed'
                hit['processed_at'] = _ts()
                hit['note'] = str(note or '')[:200]
                new = dict(old)
                new['requests'] = reqs
                new['updated'] = _now()
                # 只保留最近 4000 条，避免文件无限增长（pending 的一定保留）
                pend = [r for r in reqs if r.get('status') == 'pending']
                done = [r for r in reqs if r.get('status') != 'pending']
                if len(done) > 4000:
                    done = done[-4000:]
                new['requests'] = pend + done
                self._save_data('redeems', new, 'vip: ack redeem ' + rid)
            return hit

    # ---- 顾客端 ----
    def member(self, card):
        m = self._get('members').get('members') or {}
        return m.get(card)

    def auth_of(self, card):
        a = self._get('auth').get('auth') or {}
        return a.get(card)

    @staticmethod
    def _same_pwd(a, b):
        if not isinstance(a, dict) or not isinstance(b, dict):
            return False
        return (str(a.get('salt') or '') == str(b.get('salt') or '')
                and str(a.get('hash') or '') == str(b.get('hash') or ''))

    def find_login_members(self, ident):
        """支持 卡号 / 手机号 / 邮箱 登录：返回候选 [(card, member), ...]（按匹配去重）。"""
        raw = str(ident or '').strip()
        if not raw:
            return []
        members = self._get('members').get('members') or {}
        out, seen = [], set()

        def add(card, m):
            if card and card not in seen and isinstance(m, dict):
                seen.add(card)
                out.append((card, m))

        key = _norm_card(raw)
        if key:
            add(key, members.get(key))
        low = raw.lower()
        if '@' in low:
            for c, m in members.items():
                if str(m.get('email') or '').strip().lower() == low:
                    add(c, m)
        dig = re.sub(r'\D', '', raw)
        if len(dig) >= 6:
            keys = {dig}
            if len(dig) >= 9:
                keys.add(dig[-9:])
            for c, m in members.items():
                pd = re.sub(r'\D', '', str(m.get('phone') or ''))
                if not pd:
                    continue
                pk = {pd}
                if len(pd) >= 9:
                    pk.add(pd[-9:])
                if keys & pk:
                    add(c, m)
        return out

    def pending_auth_list(self):
        with self.lock:
            self.ensure_loaded()
            pa = self._get('auth').get('pending_auth') or {}
            out = []
            for card, rec in pa.items():
                card = str(card or '').strip()
                if not CARD_RE.match(card) or not isinstance(rec, dict):
                    continue
                out.append({'card': card, 'v': 1,
                            'salt': str(rec.get('salt') or ''),
                            'hash': str(rec.get('hash') or ''),
                            'must_change': 1 if int(rec.get('must_change') or 0) else 0,
                            'updated': str(rec.get('updated') or '')[:19]})
            return out

    def ack_auth(self, cards):
        if not isinstance(cards, list):
            raise ValueError('bad_request')
        with self.lock:
            self.ensure_loaded()
            old = self._get('auth') or {}
            pa = dict(old.get('pending_auth') or {})
            removed = []
            for c in cards:
                c = str(c or '').strip()
                if c in pa:
                    pa.pop(c, None)
                    removed.append(c)
            if not removed:
                return []
            new = dict(old)
            new['pending_auth'] = pa
            new['updated'] = _now()
            self._save_data('auth', new, 'vip: ack auth ' + str(len(removed)))
            return removed

    def pending_profile_list(self):
        with self.lock:
            self.ensure_loaded()
            pp = self._get('members').get('pending_profile') or {}
            out = []
            for card, rec in pp.items():
                card = str(card or '').strip()
                if not CARD_RE.match(card) or not isinstance(rec, dict):
                    continue
                out.append({'card': card,
                            'name': str(rec.get('name') or '').strip()[:120],
                            'idcard': str(rec.get('idcard') or '').strip().upper()[:30],
                            'phone': str(rec.get('phone') or '').strip()[:100],
                            'email': str(rec.get('email') or '').strip().lower()[:120],
                            'updated': str(rec.get('updated') or '')[:19]})
            return out

    def ack_profile(self, cards):
        if not isinstance(cards, list):
            raise ValueError('bad_request')
        with self.lock:
            self.ensure_loaded()
            old = self._get('members') or {}
            pp = dict(old.get('pending_profile') or {})
            removed = []
            for c in cards:
                c = str(c or '').strip()
                if c in pp:
                    pp.pop(c, None)
                    removed.append(c)
            if not removed:
                return []
            new = dict(old)
            new['pending_profile'] = pp
            new['updated'] = _now()
            self._save_data('members', new, 'vip: ack profile ' + str(len(removed)))
            return removed

    def profile_conflict(self, card, phone, email):
        card = str(card or '').strip()
        digits = re.sub(r'\D', '', str(phone or ''))
        em = str(email or '').strip().lower()
        with self.lock:
            self.ensure_loaded()
            members = self._get('members').get('members') or {}
            for c, m in members.items():
                c = str(c or '').strip()
                if c == card or not isinstance(m, dict) or int(m.get('void') or 0) != 0:
                    continue
                od = re.sub(r'\D', '', str(m.get('phone') or ''))
                if digits and od:
                    if digits == od:
                        return 'phone_taken'
                    if len(digits) >= 9 and len(od) >= 9 and digits[-9:] == od[-9:]:
                        return 'phone_taken'
                if em and str(m.get('email') or '').strip().lower() == em:
                    return 'email_taken'
        return ''

    def set_profile(self, card, name, idcard, phone, email):
        card = str(card or '').strip()
        if not CARD_RE.match(card):
            raise ValueError('member_missing')
        rec = {'name': str(name or '').strip()[:120],
               'idcard': str(idcard or '').strip().upper()[:30],
               'phone': str(phone or '').strip()[:100],
               'email': str(email or '').strip().lower()[:120],
               'updated': _ts()}
        with self.lock:
            self.ensure_loaded()
            old = self._get('members') or {}
            members = dict(old.get('members') or {})
            if card not in members:
                raise ValueError('member_missing')
            m = dict(members[card] or {})
            m.update({'name': rec['name'], 'idcard': rec['idcard'],
                      'phone': rec['phone'], 'email': rec['email']})
            members[card] = m
            pp = dict(old.get('pending_profile') or {})
            pp[card] = dict(rec)
            new = dict(old)
            new['members'] = members
            new['pending_profile'] = pp
            new['updated'] = _now()
            self._save_data('members', new, 'vip: profile updated')
            return m

    def set_password(self, card, new_pwd):
        """顾客在会员网站改密：写新哈希、清 must_change，并排队让门店同步到 t_pda_vip_auth。"""
        card = str(card or '').strip()
        if not CARD_RE.match(card):
            raise ValueError('member_missing')
        salt = secrets.token_hex(16)
        hsh = hashlib.pbkdf2_hmac('sha256', new_pwd.encode('utf-8'),
                                  bytes.fromhex(salt), 200000).hex()
        rec = {'v': 1, 'salt': salt, 'hash': hsh, 'must_change': 0, 'updated': _ts()}
        with self.lock:
            self.ensure_loaded()
            old = self._get('auth') or {}
            auth = dict(old.get('auth') or {})
            if card not in auth:
                raise ValueError('member_missing')
            auth[card] = dict(rec)
            pa = dict(old.get('pending_auth') or {})
            pa[card] = dict(rec)
            new = dict(old)
            new['auth'] = auth
            new['pending_auth'] = pa
            new['updated'] = _now()
            self._save_data('auth', new, 'vip: password changed')
            return dict(rec)

    # ---- v1.47: 一次性注册邀请链接 ----
    @staticmethod
    def clean_invites(inv, members, now=None):
        now = _now() if now is None else now
        out = {}
        for tk, rec in (inv or {}).items():
            tk = str(tk or '').strip()
            if not tk or len(tk) > 80 or not isinstance(rec, dict):
                continue
            card = str(rec.get('card') or '').strip()
            if not CARD_RE.match(card) or (members is not None and card not in members):
                continue
            used = 1 if int(rec.get('used') or 0) else 0
            exp = int(rec.get('expires') or 0)
            used_ts = int(rec.get('used_ts') or 0)
            if used:
                if used_ts and now - used_ts > 86400:
                    continue      # 已使用的保留 24 小时，便于提示「链接已使用」
            elif exp and exp + 86400 < now:
                continue          # 过期超过 24 小时的清掉
            out[tk] = {'card': card, 'created': str(rec.get('created') or '')[:19],
                       'created_ts': int(rec.get('created_ts') or 0), 'expires': exp,
                       'used': used, 'used_at': str(rec.get('used_at') or '')[:19],
                       'used_ts': used_ts}
        return out

    def create_invite(self, card):
        """为待注册会员生成（或重发）一次性注册链接；同会员旧的未用链接自动作废。"""
        card = str(card or '').strip()
        with self.lock:
            self.ensure_loaded()
            m = self.member(card)
            if not m:
                raise ValueError('member_missing')
            if int(m.get('void') or 0) != 0:
                raise ValueError('member_void')
            if _profile_done(m):
                raise ValueError('already_registered')
            old = self._get('invites') or {}
            members = self._get('members').get('members') or {}
            inv = self.clean_invites(old.get('invites') or {}, members)
            inv = {t: r for t, r in inv.items() if r.get('card') != card}
            now = _now()
            token = secrets.token_urlsafe(24)
            rec = {'card': card, 'created': _ts(), 'created_ts': now,
                   'expires': now + INVITE_TTL, 'used': 0, 'used_at': '', 'used_ts': 0}
            inv[token] = rec
            new = dict(old)
            new['schema'] = 1
            new['updated'] = now
            new['invites'] = inv
            self._save_data('invites', new, 'vip: invite created')
            return dict(rec, token=token)

    def invite_info(self, token):
        token = str(token or '').strip()
        if not token or len(token) > 80:
            return {'ok': False, 'error': 'invite_invalid'}
        with self.lock:
            self.ensure_loaded()
            inv = self._get('invites').get('invites') or {}
            rec = inv.get(token)
            if not isinstance(rec, dict):
                return {'ok': False, 'error': 'invite_invalid'}
            if int(rec.get('used') or 0):
                return {'ok': False, 'error': 'invite_used'}
            if int(rec.get('expires') or 0) < _now():
                return {'ok': False, 'error': 'invite_expired'}
            card = str(rec.get('card') or '')
            m = (self._get('members').get('members') or {}).get(card)
            if not m:
                return {'ok': False, 'error': 'invite_invalid'}
            if int(m.get('void') or 0) != 0:
                return {'ok': False, 'error': 'banned'}
            if _profile_done(m):
                return {'ok': False, 'error': 'invite_used'}
            return {'ok': True, 'card': card,
                    'profile': {'name': m.get('name') or '', 'idcard': m.get('idcard') or '',
                                'phone': m.get('phone') or '', 'email': m.get('email') or ''},
                    'expires': int(rec.get('expires') or 0)}

    def invite_card(self, token):
        info = self.invite_info(token)
        if not info.get('ok'):
            raise ValueError(info.get('error') or 'invite_invalid')
        return info['card']

    def use_invite(self, token):
        token = str(token or '').strip()
        with self.lock:
            self.ensure_loaded()
            old = self._get('invites') or {}
            inv = dict(old.get('invites') or {})
            rec = inv.get(token)
            if not isinstance(rec, dict):
                raise ValueError('invite_invalid')
            if int(rec.get('used') or 0):
                raise ValueError('invite_used')
            if int(rec.get('expires') or 0) < _now():
                raise ValueError('invite_expired')
            now = _now()
            rec = dict(rec)
            rec['used'] = 1
            rec['used_at'] = _ts()
            rec['used_ts'] = now
            inv[token] = rec
            new = dict(old)
            new['schema'] = 1
            new['updated'] = now
            new['invites'] = inv
            self._save_data('invites', new, 'vip: invite used')
            return True

    def member_flows(self, card):
        f = self._get('flows').get('flows') or {}
        x = f.get(card) or {}
        return {'points': list(x.get('points') or [])[:150],
                'czk': list(x.get('czk') or [])[:150]}

    def redeems_of(self, card):
        reqs = self._get('redeems').get('requests') or []
        mine = [dict(r) for r in reqs if isinstance(r, dict) and str(r.get('card')) == card]
        mine.sort(key=lambda r: r.get('created_ts') or 0, reverse=True)
        return mine[:200]

    def add_redeem(self, card, blocks):
        try:
            blocks = int(blocks)
        except Exception:
            raise ValueError('bad_blocks')
        if blocks < 1 or blocks > 100:
            raise ValueError('bad_blocks')
        points = round(blocks * REDEEM_RATE, 2)
        amount = round(blocks * REDEEM_EUR, 2)
        with self.lock:
            self.ensure_loaded()
            m = self.member(card)
            if not m or int(m.get('void') or 0) != 0:
                raise ValueError('member_missing')
            cur_points = float(m.get('points') or 0)
            reqs = [dict(r) for r in (self._get('redeems').get('requests') or []) if isinstance(r, dict)]
            pending_pts = sum(float(r.get('points') or 0) for r in reqs
                              if r.get('card') == card and r.get('status') == 'pending')
            avail = round(cur_points - pending_pts, 2)
            if avail + 1e-9 < points:
                raise ValueError('insufficient')
            # 防连点：同一会员 8 秒内相同积分的待处理请求直接复用
            for r in reqs:
                if (r.get('card') == card and r.get('status') == 'pending'
                        and abs(float(r.get('points') or 0) - points) < 1e-9
                        and (_now() - int(r.get('created_ts') or 0)) <= 8):
                    return dict(r)
            rid = 'R' + time.strftime('%y%m%d%H%M%S') + secrets.token_hex(3).upper()
            req = {
                'id': rid, 'card': card, 'h': int(m.get('h') or 0),
                'points': points, 'amount': amount,
                'blocks': blocks, 'status': 'pending',
                'created': _ts(), 'created_ts': _now(), 'source': 'web',
            }
            reqs.append(req)
            new = dict(self._get('redeems'))
            new['seq'] = int(new.get('seq') or 0) + 1
            new['requests'] = reqs
            new['updated'] = _now()
            self._save_data('redeems', new, 'vip: redeem request ' + rid)
            return dict(req)


STORE = Store()


# ---------------- v1.47: WhatsApp Cloud API 发注册链接 ----------------
def _wa_configured():
    return bool(WA_TOKEN and WA_PHONE_ID and WA_TEMPLATE)


def wa_phone_e164(phone):
    raw = str(phone or '').strip()
    d = re.sub(r'\D', '', raw)
    if not d:
        return ''
    if not raw.startswith('+') and len(d) == 9 and WA_DEFAULT_CC:
        d = WA_DEFAULT_CC + d
    return d[:15]


def _wa_http_post(url, payload, token, timeout=15):
    req = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'), method='POST',
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode('utf-8', 'replace')


def wa_send_invite(phone, link):
    """发实用型模板消息（Meta 模板正文只含 1 个变量：注册链接）。"""
    if not _wa_configured():
        return {'sent': False, 'configured': False, 'error': 'wa_not_configured'}
    to = wa_phone_e164(phone)
    if not to:
        return {'sent': False, 'configured': True, 'error': 'bad_phone'}
    url = 'https://graph.facebook.com/%s/%s/messages' % (WA_GRAPH_VERSION, WA_PHONE_ID)
    payload = {
        'messaging_product': 'whatsapp', 'to': to, 'type': 'template',
        'template': {
            'name': WA_TEMPLATE, 'language': {'code': WA_TEMPLATE_LANG},
            'components': [{'type': 'body',
                            'parameters': [{'type': 'text', 'text': link}]}],
        },
    }
    try:
        _st, raw = _wa_http_post(url, payload, WA_TOKEN)
        mid = ''
        try:
            j = json.loads(raw or '{}')
            mid = str(((j.get('messages') or [{}])[0]).get('id') or '')
        except Exception:
            mid = ''
        _log('WA invite sent to ***' + to[-4:], 'id', mid[:40])
        return {'sent': True, 'configured': True, 'id': mid[:80]}
    except urllib.error.HTTPError as e:
        code = getattr(e, 'code', 0)
        detail = ''
        try:
            j = json.loads(e.read().decode('utf-8', 'replace') or '{}')
            detail = str(((j.get('error') or {}).get('message') or ''))[:160]
        except Exception:
            pass
        _log('WA invite HTTP error', code, detail[:120])
        return {'sent': False, 'configured': True, 'error': 'wa_http_%s' % code, 'detail': detail}
    except Exception as e:
        _log('WA invite error:', str(e)[:160])
        return {'sent': False, 'configured': True, 'error': 'wa_network'}


def current_store_name():
    return STORE_NAME


# ---------------- 登录令牌 / 密码校验 ----------------
def _b64u(b):
    return base64.urlsafe_b64encode(b).decode('ascii').rstrip('=')


def _unb64u(s):
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


def make_token(card):
    payload = json.dumps({'c': card, 'exp': _now() + TOKEN_TTL, 'n': secrets.token_hex(4)},
                         separators=(',', ':')).encode('utf-8')
    body = _b64u(payload)
    sig = hmac.new(SESSION_SECRET.encode('utf-8'), body.encode('ascii'), hashlib.sha256).digest()
    return body + '.' + _b64u(sig)


def read_token(tok):
    try:
        body, sig = (tok or '').split('.', 1)
        want = _b64u(hmac.new(SESSION_SECRET.encode('utf-8'), body.encode('ascii'),
                              hashlib.sha256).digest())
        if not hmac.compare_digest(sig, want):
            return ''
        payload = json.loads(_unb64u(body).decode('utf-8'))
        if int(payload.get('exp') or 0) < _now():
            return ''
        card = str(payload.get('c') or '')
        return card if CARD_RE.match(card) else ''
    except Exception:
        return ''


def verify_pwd(pwd, rec):
    try:
        salt = str(rec.get('salt') or '')
        hsh = str(rec.get('hash') or '')
        if not salt or not hsh:
            return False
        dk = hashlib.pbkdf2_hmac('sha256', (pwd or '').encode('utf-8'),
                                 bytes.fromhex(salt), 200000)
        return hmac.compare_digest(dk.hex(), hsh)
    except Exception:
        return False


class LoginLimiter(object):
    def __init__(self, limit=10, window=600):
        self.lock = threading.Lock()
        self.data = {}
        self.limit = limit
        self.window = window

    def blocked(self, key):
        now = time.time()
        with self.lock:
            arr = [t for t in self.data.get(key, []) if now - t < self.window]
            self.data[key] = arr
            return len(arr) >= self.limit

    def fail(self, key):
        now = time.time()
        with self.lock:
            arr = [t for t in self.data.get(key, []) if now - t < self.window]
            arr.append(now)
            self.data[key] = arr
            if len(self.data) > 5000:
                for k in list(self.data.keys())[:1000]:
                    if not self.data.get(k):
                        self.data.pop(k, None)

    def ok(self, key):
        with self.lock:
            self.data.pop(key, None)


LIMITER = LoginLimiter()


def _norm_card(v):
    s = str(v or '').strip()
    return re.sub(r'[\s\-]', '', s)


# ---------------- HTTP 服务 ----------------
_wx_lock = threading.Lock()
_wx_cache = {'token': '', 'token_exp': 0, 'ticket': '', 'ticket_exp': 0}


def _wx_api(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mercamontijo-VIP/1.0'})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode('utf-8', 'replace'))


def _wx_jsapi_ticket():
    now = time.time()
    with _wx_lock:
        if _wx_cache['ticket'] and now < _wx_cache['ticket_exp']:
            return _wx_cache['ticket'], None
        if not WX_APPID or not WX_APPSECRET:
            return None, 'wx_not_configured'
        try:
            if not (_wx_cache['token'] and now < _wx_cache['token_exp']):
                d = _wx_api('https://api.weixin.qq.com/cgi-bin/token?grant_type=client_credential&appid=%s&secret=%s' % (WX_APPID, WX_APPSECRET))
                if not d.get('access_token'):
                    return None, 'token:%s' % (d.get('errcode') or d.get('errmsg') or 'error')
                _wx_cache['token'] = d['access_token']
                _wx_cache['token_exp'] = now + int(d.get('expires_in') or 7200) - 300
            d = _wx_api('https://api.weixin.qq.com/cgi-bin/ticket/getticket?access_token=%s&type=jsapi' % _wx_cache['token'])
            if d.get('errcode') == 40001 or d.get('errcode') == 42001:
                _wx_cache['token'] = ''
            if not d.get('ticket'):
                return None, 'ticket:%s' % (d.get('errcode') or d.get('errmsg') or 'error')
            _wx_cache['ticket'] = d['ticket']
            _wx_cache['ticket_exp'] = now + int(d.get('expires_in') or 7200) - 300
            return _wx_cache['ticket'], None
        except Exception as e:
            return None, str(e)[:160]



class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'MMVIP/1.0'
    sys_version = ''
    timeout = 60

    def log_message(self, fmt, *args):
        # 不打查询串/请求头/请求体，避免任何凭据进日志
        try:
            _log('%s %s' % (self.command, self.path.split('?', 1)[0]))
        except Exception:
            pass

    def _send(self, status, body, ctype='application/json; charset=utf-8', extra=None):
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Frame-Options', 'DENY')
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, obj, status=200):
        self._send(status, json.dumps(obj, ensure_ascii=False))

    def _err(self, status, code, message=''):
        self._json({'ok': False, 'error': code, 'message': message or code}, status)

    def _body(self, maxlen=65536):
        raw = getattr(self, '_raw_body', b'') or b''
        if len(raw) > maxlen:
            raise ValueError('too_large')
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode('utf-8'))
        except Exception:
            raise ValueError('bad_json')
        if not isinstance(obj, dict):
            raise ValueError('bad_json')
        return obj

    def _auth_card(self):
        h = self.headers.get('Authorization') or ''
        if h.lower().startswith('bearer '):
            return read_token(h[7:].strip())
        return ''

    def _must_change(self, card):
        try:
            STORE.ensure_loaded()
            rec = STORE.auth_of(card) or {}
            return bool(int(rec.get('must_change') or 0))
        except Exception:
            return False

    def _sync_ok(self):
        if not SYNC_KEY:
            return False
        key = self.headers.get('X-Sync-Key') or ''
        return bool(key) and hmac.compare_digest(key, SYNC_KEY)

    def _client_ip(self):
        xff = (self.headers.get('X-Forwarded-For') or '').split(',')[0].strip()
        if xff:
            return xff[:60]
        try:
            return self.client_address[0]
        except Exception:
            return '-'

    def _static(self, rel, ctype):
        full = os.path.normpath(os.path.join(WEB_DIR, rel))
        if not full.startswith(os.path.normpath(WEB_DIR) + os.sep) or not os.path.isfile(full):
            return False
        with open(full, 'rb') as f:
            data = f.read()
        extra = None
        if ctype.startswith('text/html'):
            extra = {
                'Content-Security-Policy': ("default-src 'self'; img-src 'self' data:; "
                                            "style-src 'self' 'unsafe-inline'; "
                                            "script-src 'self' 'unsafe-inline'; "
                                            "connect-src 'self'; base-uri 'none'; form-action 'self'"),
                'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
            }
        self._send(200, data, ctype, extra)
        return True

    def _me_payload(self, card):
        STORE.ensure_loaded()
        m = STORE.member(card)
        if not m or int(m.get('void') or 0) != 0:
            return None
        spent = round(float(m.get('spent') or 0), 2)
        redeems = STORE.redeems_of(card)
        pending = [r for r in redeems if r.get('status') == 'pending']
        pending_pts = round(sum(float(r.get('points') or 0) for r in pending), 2)
        points = round(float(m.get('points') or 0), 2)
        data = {
            'ok': True,
            'member': {
                'card': card, 'name': m.get('name') or '',
                'kl': m.get('kl') or 0, 'kl_name': m.get('kl_name') or '',
                'created': m.get('created') or '',
                'points': points,
                'balance': round(float(m.get('balance') or 0), 2),
                'spent': spent,
            },
            'level': vip_level(spent),
            'pending_points': pending_pts,
            'available_points': max(0.0, round(points - pending_pts, 2)),
            'redeem': {'rate': REDEEM_RATE, 'eur': REDEEM_EUR},
            'flows': STORE.member_flows(card),
            'redeems': redeems,
            'store': {'name': current_store_name()},
            'updated': STORE._get('members').get('updated') or 0,
            'server_time': _now(),
        }
        return data

    def do_GET(self):
        try:
            path = self.path.split('?', 1)[0]
            host = (self.headers.get('Host') or '').split(':', 1)[0].strip().lower()
            if CANONICAL_HOST and host.endswith('.onrender.com') and host != CANONICAL_HOST:
                loc = 'https://' + CANONICAL_HOST + self.path
                return self._send(302, b'', 'text/plain; charset=utf-8', {'Location': loc})
            if path in ('/', '/index.html'):
                if self._static('index.html', 'text/html; charset=utf-8'):
                    return
                return self._err(404, 'not_found')
            if path == '/favicon.ico':
                if self._static(os.path.join('assets', 'favicon.svg'), 'image/svg+xml'):
                    return
                return self._send(204, b'', 'image/x-icon')
            if path.startswith('/assets/'):
                rel = path.lstrip('/')
                ext = os.path.splitext(rel)[1].lower()
                ctype = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
                         '.svg': 'image/svg+xml', '.webp': 'image/webp', '.ico': 'image/x-icon'}.get(ext)
                if ctype and self._static(rel, ctype):
                    return
                return self._err(404, 'not_found')
            if path == '/vendor/JsBarcode.all.min.js':
                if self._static(os.path.join('vendor', 'JsBarcode.all.min.js'),
                                'application/javascript; charset=utf-8'):
                    return
                return self._err(404, 'not_found')
            if path == '/manifest.webmanifest':
                if self._static('manifest.webmanifest', 'application/manifest+json; charset=utf-8'):
                    return
                return self._err(404, 'not_found')
            if path == '/sw.js':
                if self._static('sw.js', 'application/javascript; charset=utf-8'):
                    return
                return self._err(404, 'not_found')
            if path.startswith('/MP_verify_') and path.endswith('.txt'):
                if WX_VERIFY_TEXT:
                    return self._send(200, WX_VERIFY_TEXT.encode('utf-8'), 'text/plain; charset=utf-8')
                return self._err(404, 'not_found')
            if path == '/api/wx/jssdk':
                qs = parse_qs(self.path.split('?', 1)[1] if '?' in self.path else '')
                url = (qs.get('url') or [''])[0].strip()
                if not url.startswith('http'):
                    return self._json({'ok': False, 'error': 'bad_url'}, 400)
                ticket, err = _wx_jsapi_ticket()
                if err:
                    return self._json({'ok': False, 'error': err}, 503)
                nonce = secrets.token_hex(8)
                ts = str(int(time.time()))
                raw = 'jsapi_ticket=%s&noncestr=%s&timestamp=%s&url=%s' % (ticket, nonce, ts, url)
                sig = hashlib.sha1(raw.encode('utf-8')).hexdigest()
                return self._json({'ok': True, 'appId': WX_APPID, 'timestamp': ts,
                                   'nonceStr': nonce, 'signature': sig})
            if path == '/health':
                return self._json({'ok': True, 't': _now()})
            if path == '/api/ping':
                return self._json({'ok': True, 't': _now()})
            if path == '/api/config':
                try:
                    STORE.ensure_loaded()
                except Exception:
                    pass
                return self._json({'ok': True, 'store': {'name': current_store_name()},
                                   'brand': STORE_NAME,
                                   'wx': bool(WX_APPID and WX_APPSECRET),
                                   'redeem': {'rate': REDEEM_RATE, 'eur': REDEEM_EUR}})
            if path == '/api/register_info':
                return self._register_info()
            if path == '/api/invite_info':
                return self._invite_info()
            if path == '/api/me':
                card = self._auth_card()
                if not card:
                    return self._err(401, 'unauthorized')
                try:
                    STORE.ensure_loaded()
                except Exception:
                    return self._err(503, 'service_unavailable')
                m = STORE.member(card)
                if not m:
                    return self._err(401, 'unauthorized')
                if int(m.get('void') or 0) != 0:
                    return self._err(403, 'banned')
                if self._must_change(card):
                    return self._err(403, 'must_change_password')
                try:
                    payload = self._me_payload(card)
                except Exception as e:
                    _log('me error:', str(e)[:200])
                    return self._err(503, 'service_unavailable')
                if payload is None:
                    return self._err(401, 'unauthorized')
                return self._json(payload)
            if path in ('/api/apple-pay-pass', '/api/google-pay-pass'):
                card = self._auth_card()
                if not card:
                    return self._err(401, 'unauthorized')
                try:
                    STORE.ensure_loaded()
                except Exception:
                    return self._err(503, 'service_unavailable')
                m = STORE.member(card)
                if not m or int(m.get('void') or 0) != 0:
                    return self._err(401, 'unauthorized')
                if self._must_change(card):
                    return self._err(403, 'must_change_password')
                try:
                    return self._json(wallet_pass_payload(
                        'apple' if path == '/api/apple-pay-pass' else 'google', card, m))
                except Exception as e:
                    _log('wallet pass error:', str(e)[:200])
                    return self._err(503, 'service_unavailable')
            if path == '/api/sync/pull':
                if not self._sync_ok():
                    return self._err(403, 'forbidden')
                try:
                    pending = STORE.pending_redeems()
                    pending_auth = STORE.pending_auth_list()
                    pending_profile = STORE.pending_profile_list()
                except Exception as e:
                    _log('pull error:', str(e)[:200])
                    return self._err(503, 'service_unavailable', str(e)[:160])
                return self._json({'ok': True, 'pending': pending,
                                   'pending_auth': pending_auth,
                                   'pending_profile': pending_profile, 't': _now()})
            return self._err(404, 'not_found')
        except Exception as e:
            _log('GET error:', repr(e)[:200])
            try:
                self._err(500, 'server_error')
            except Exception:
                pass

    def do_POST(self):
        try:
            # v1.42: 先完整读取请求体再路由/鉴权，避免 403/401 提前返回时残留字节污染 keep-alive 连接
            try:
                n = int(self.headers.get('Content-Length') or 0)
            except Exception:
                n = 0
            if n < 0 or n > 8 * 1024 * 1024:
                self.close_connection = True
                return self._err(413, 'too_large')
            self._raw_body = self.rfile.read(n) if n else b''
            path = self.path.split('?', 1)[0]
            if path == '/api/login':
                return self._login()
            if path == '/api/redeem':
                return self._err(410, 'redeem_disabled')
            if path == '/api/register':
                return self._register()
            if path == '/api/change_password':
                return self._change_password()
            if path == '/api/sync/invite':
                return self._sync_invite()
            if path == '/api/sync/push':
                return self._sync_push()
            if path == '/api/sync/ack':
                return self._sync_ack()
            if path == '/api/logout':
                return self._json({'ok': True})
            return self._err(404, 'not_found')
        except ValueError as e:
            code = str(e) if str(e) in ('too_large', 'bad_json') else 'bad_request'
            try:
                self._err(400, code)
            except Exception:
                pass
        except Exception as e:
            _log('POST error:', repr(e)[:200])
            try:
                self._err(500, 'server_error')
            except Exception:
                pass

    def _login(self):
        body = self._body(8192)
        ident = str(body.get('login') or body.get('card') or body.get('identifier') or '').strip()
        pwd = str(body.get('password') or '')
        if not ident or not pwd or len(ident) > 100 or len(pwd) > 64:
            return self._err(400, 'bad_input')
        ip = self._client_ip()
        rkey = ip + '|' + ident.lower()
        if LIMITER.blocked(rkey):
            return self._err(429, 'too_many_tries')
        try:
            STORE.ensure_loaded()
        except Exception as e:
            _log('login store error:', str(e)[:200])
            return self._err(503, 'service_unavailable')
        card = ''
        banned = False
        for c, m in STORE.find_login_members(ident):
            if not CARD_RE.match(c):
                continue
            rec = STORE.auth_of(c)
            if rec and verify_pwd(pwd, rec):
                if int(m.get('void') or 0) != 0:
                    banned = True
                    continue
                card = c
                break
        if not card:
            if banned:
                return self._err(403, 'banned')
            LIMITER.fail(rkey)
            time.sleep(0.35)
            return self._err(401, 'bad_login')
        LIMITER.ok(rkey)
        rec = STORE.auth_of(card) or {}
        tok = make_token(card)
        if int(rec.get('must_change') or 0):
            return self._json({'ok': True, 'token': tok, 'must_change': True, 'card': card})
        data = None
        try:
            data = self._me_payload(card)
        except Exception:
            data = None
        return self._json({'ok': True, 'token': tok, 'must_change': False, 'me': data})

    def _invite_info(self):
        qs = parse_qs(self.path.split('?', 1)[1] if '?' in self.path else '')
        token = (qs.get('token') or [''])[0].strip()
        try:
            STORE.ensure_loaded()
        except Exception as e:
            _log('invite_info store error:', str(e)[:200])
            return self._err(503, 'service_unavailable')
        info = STORE.invite_info(token)
        if not info.get('ok'):
            code = info.get('error') or 'invite_invalid'
            st = 410 if code in ('invite_used', 'invite_expired') else (403 if code == 'banned' else 404)
            return self._err(st, code)
        return self._json(info)

    def _register_info(self):
        card = self._auth_card()
        if not card:
            return self._err(401, 'unauthorized')
        try:
            STORE.ensure_loaded()
        except Exception as e:
            _log('register_info store error:', str(e)[:200])
            return self._err(503, 'service_unavailable')
        m = STORE.member(card)
        if not m:
            return self._err(401, 'unauthorized')
        if int(m.get('void') or 0) != 0:
            return self._err(403, 'banned')
        return self._json({'ok': True, 'card': card,
                           'must_change': self._must_change(card),
                           'need_profile': not _profile_done(m),
                           'profile': {'name': m.get('name') or '',
                                       'idcard': m.get('idcard') or '',
                                       'phone': m.get('phone') or '',
                                       'email': m.get('email') or ''}})

    def _register(self):
        body = self._body(16384)
        invite_tok = str(body.get('invite') or '').strip()
        card = self._auth_card()
        invited = False
        if not card and invite_tok:
            try:
                STORE.ensure_loaded()
                card = STORE.invite_card(invite_tok)
            except ValueError as e:
                code = str(e)
                st = 410 if code in ('invite_used', 'invite_expired') else (403 if code == 'banned' else 404)
                return self._err(st, code)
            except Exception as e:
                _log('invite check error:', str(e)[:200])
                return self._err(503, 'service_unavailable')
            invited = True
        if not card:
            return self._err(401, 'unauthorized')
        name = ' '.join(str(body.get('name') or '').split())
        idcard = valid_idcard(body.get('idcard'))
        phone = str(body.get('phone') or '').strip()
        email = str(body.get('email') or '').strip().lower()
        newp = str(body.get('new_password') or body.get('password') or '').strip()
        if not name or len(name) > 40:
            return self._err(400, 'bad_name')
        if not idcard:
            return self._err(400, 'bad_idcard')
        digits = re.sub(r'\D', '', phone)
        if not phone or len(phone) > 30 or len(digits) < 6 or len(digits) > 15:
            return self._err(400, 'bad_phone')
        if len(email) > 100 or not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
            return self._err(400, 'bad_email')
        if len(newp) < 6 or len(newp) > 20:
            return self._err(400, 'weak_password')
        try:
            STORE.ensure_loaded()
        except Exception as e:
            _log('register store error:', str(e)[:200])
            return self._err(503, 'service_unavailable')
        m = STORE.member(card)
        if not m:
            return self._err(401 if not invited else 404, 'unauthorized' if not invited else 'invite_invalid')
        if int(m.get('void') or 0) != 0:
            return self._err(403, 'banned')
        cur = STORE.auth_of(card)
        if not cur:
            return self._err(401, 'unauthorized')
        if verify_pwd(newp, cur):
            return self._err(400, 'same_password')
        conflict = STORE.profile_conflict(card, phone, email)
        if conflict:
            return self._err(409, conflict)
        try:
            if invited:
                with STORE.lock:
                    STORE.use_invite(invite_tok)
                    STORE.set_profile(card, name, idcard, phone, email)
                    STORE.set_password(card, newp)
            else:
                STORE.set_profile(card, name, idcard, phone, email)
                STORE.set_password(card, newp)
        except ValueError as e:
            code = str(e)
            if code == 'member_missing':
                return self._err(401, 'unauthorized')
            if code in ('invite_used', 'invite_expired', 'invite_invalid'):
                return self._err(410 if code != 'invite_invalid' else 404, code)
            return self._err(400, code)
        except Exception as e:
            _log('register save error:', str(e)[:200])
            return self._err(503, 'service_unavailable')
        data = None
        try:
            data = self._me_payload(card)
        except Exception:
            data = None
        return self._json({'ok': True, 'me': data, 'token': make_token(card)})

    def _change_password(self):
        card = self._auth_card()
        if not card:
            return self._err(401, 'unauthorized')
        body = self._body(4096)
        newp = str(body.get('new_password') or body.get('password') or '').strip()
        if len(newp) < 6 or len(newp) > 20:
            return self._err(400, 'weak_password')
        try:
            STORE.ensure_loaded()
        except Exception as e:
            _log('chpwd store error:', str(e)[:200])
            return self._err(503, 'service_unavailable')
        m = STORE.member(card)
        if not m:
            return self._err(401, 'unauthorized')
        if int(m.get('void') or 0) != 0:
            return self._err(403, 'banned')
        cur = STORE.auth_of(card)
        if not cur:
            return self._err(401, 'unauthorized')
        if verify_pwd(newp, cur):
            return self._err(400, 'same_password')
        try:
            STORE.set_password(card, newp)
        except ValueError as e:
            return self._err(400, str(e))
        except Exception as e:
            _log('chpwd save error:', str(e)[:200])
            return self._err(503, 'service_unavailable')
        data = None
        try:
            data = self._me_payload(card)
        except Exception:
            data = None
        return self._json({'ok': True, 'me': data})

    def _redeem(self):
        card = self._auth_card()
        if not card:
            return self._err(401, 'unauthorized')
        if self._must_change(card):
            return self._err(403, 'must_change_password')
        body = self._body(4096)
        try:
            STORE.ensure_loaded()
            req = STORE.add_redeem(card, body.get('blocks'))
        except ValueError as e:
            code = str(e)
            if code in ('bad_blocks', 'insufficient', 'member_missing'):
                return self._err(400, code)
            raise
        except Exception as e:
            _log('redeem error:', str(e)[:200])
            return self._err(503, 'service_unavailable')
        try:
            data = self._me_payload(card)
        except Exception:
            data = None
        return self._json({'ok': True, 'request': req, 'me': data})

    def _sync_invite(self):
        if not self._sync_ok():
            return self._err(403, 'forbidden')
        body = self._body(4096)
        card = _norm_card(str(body.get('card') or ''))
        if not card or not CARD_RE.match(card):
            return self._err(400, 'bad_card')
        want_send = body.get('send', True) not in (False, 0, '0', 'false', 'False')
        try:
            STORE.ensure_loaded()
            rec = STORE.create_invite(card)
        except ValueError as e:
            code = str(e)
            if code == 'member_missing':
                return self._err(404, 'member_missing')
            if code == 'member_void':
                return self._err(409, 'banned')
            if code == 'already_registered':
                return self._err(409, 'already_registered')
            return self._err(400, code)
        except Exception as e:
            _log('invite create error:', str(e)[:200])
            return self._err(503, 'service_unavailable')
        token = rec['token']
        link = '%s/?invite=%s' % (PUBLIC_URL, token)
        m = STORE.member(card) or {}
        phone = str(m.get('phone') or '')
        wa = {'sent': False, 'configured': _wa_configured()}
        if want_send and _wa_configured():
            try:
                wa = wa_send_invite(phone, link)
            except Exception as e:
                _log('WA send unexpected:', str(e)[:160])
                wa = {'sent': False, 'configured': True, 'error': 'wa_network'}
        return self._json({'ok': True, 'card': card, 'phone': phone, 'link': link,
                           'expires': rec['expires'], 'ttl': INVITE_TTL, 'wa': wa})

    def _sync_push(self):
        if not self._sync_ok():
            return self._err(403, 'forbidden')
        body = self._body(8 * 1024 * 1024)
        try:
            res = STORE.push(body)
        except ValueError as e:
            return self._err(400, str(e))
        except Exception as e:
            _log('push error:', str(e)[:240])
            return self._err(503, 'service_unavailable', str(e)[:160])
        return self._json({'ok': True, **res})

    def _sync_ack(self):
        if not self._sync_ok():
            return self._err(403, 'forbidden')
        body = self._body(16384)
        try:
            hit = None
            handled = False
            if body.get('id'):
                hit = STORE.ack_redeem(body.get('id'), bool(body.get('ok')), body.get('note') or '')
                handled = True
            if isinstance(body.get('auth'), list):
                STORE.ack_auth(body.get('auth'))
                handled = True
            if isinstance(body.get('profile'), list):
                STORE.ack_profile(body.get('profile'))
                handled = True
            if not handled:
                return self._err(400, 'bad_request')
        except ValueError as e:
            return self._err(404 if str(e) == 'request_not_found' else 400, str(e))
        except Exception as e:
            _log('ack error:', str(e)[:200])
            return self._err(503, 'service_unavailable')
        return self._json({'ok': True, 'request': hit})


def wallet_pass_payload(kind, card, m):
    """构造 Apple Wallet / Google Pay 会员卡 pass 数据（仅本人可用）。
    ready=True 需配置对应签名/发行凭据；未配置时仅返回标准 pass 结构。
    """
    name = str(m.get('name') or 'MERCAMONTIJO')
    idcard = str(m.get('idcard') or '')[:20]
    try:
        balance = float(m.get('balance') or 0)
    except (TypeError, ValueError):
        balance = 0.0
    if kind == 'apple':
        ready = bool(os.environ.get('APPLE_WALLET_CERT') and os.environ.get('APPLE_WALLET_KEY'))
        obj = {
            'formatVersion': 1,
            'passTypeIdentifier': os.environ.get('APPLE_PASS_TYPE_ID', 'pass.com.mercamontijo.member'),
            'serialNumber': card,
            'teamIdentifier': os.environ.get('APPLE_TEAM_ID', ''),
            'organizationName': STORE_NAME,
            'description': 'Club de Clientes MERCAMONTIJO',
            'backgroundColor': 'rgb(18,40,10)',
            'foregroundColor': 'rgb(250,252,239)',
            'labelColor': 'rgb(154,212,0)',
            'barcode': {'format': 'PKBarcodeFormatCode128', 'message': card,
                        'messageEncoding': 'iso-8859-1'},
            'generic': {
                'primaryFields': [{'key': 'balance', 'label': 'Saldo',
                                   'value': '%.2f EUR' % balance}],
                'secondaryFields': [{'key': 'name', 'label': 'Titular', 'value': name},
                                    {'key': 'card', 'label': 'Tarjeta', 'value': card}],
                'backFields': [{'key': 'idcard', 'label': 'DNI / NIE', 'value': idcard}],
            },
        }
    else:
        ready = bool(os.environ.get('GOOGLE_PAY_ISSUER_ID'))
        issuer = os.environ.get('GOOGLE_PAY_ISSUER_ID', 'mercamontijo')
        obj = {
            'apiVersion': 1,
            'issuerId': issuer,
            'genericObject': {
                'id': '%s.%s' % (issuer, card),
                'classId': '%s.club' % issuer,
                'state': 'ACTIVE',
                'title': STORE_NAME,
                'header': {'title': 'Club de Clientes'},
                'subheader': {'content': name},
                'textModulesData': [
                    {'header': 'Tarjeta', 'body': card},
                    {'header': 'Saldo', 'body': '%.2f EUR' % balance},
                ],
                'barcode': {'type': 'BARCODE_TYPE_CODE128', 'value': card,
                            'text': card, 'alternateText': card},
                'hexBackgroundColor': '#12280a',
            },
        }
    return {'ok': True, 'kind': kind, 'ready': ready, 'serialNumber': card,
            'pass': base64.b64encode(json.dumps(obj, ensure_ascii=False).encode('utf-8')).decode('ascii')}


def main():
    print('MERCAMONTIJO VIP cloud starting on 0.0.0.0:%d | repo=%s | brand=%s | sync_key=%s' % (
        PORT, GITHUB_REPO, STORE_NAME, 'on' if SYNC_KEY else 'OFF'), flush=True)
    try:
        STORE.ensure_loaded()
    except Exception as e:
        print('WARN: 启动时加载 GitHub 数据失败，将在首个请求重试: %s' % str(e)[:200], flush=True)
    srv = ThreadingHTTPServer(('0.0.0.0', PORT), Handler)
    srv.daemon_threads = True
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == '__main__':
    main()
