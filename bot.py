#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
账号自动派发 Telegram Bot
=====================================
功能：
  · 用户发 /start → 领取一个账号（每人限一个）
  · /myaccount  → 查看自己已领的账号
  · 管理命令（仅管理员）：
      /stats           查看库存统计
      /add 账号 密码    手动加一条
      /import          批量导入（回车分隔，格式：账号 密码）
      /export          导出已领记录
      /reset 用户ID    重置某人的领取记录
      /broadcast 内容  群发消息
依赖：仅 Python 标准库
运行：python3 bot.py
"""

import os
import sys
import json
import time
import sqlite3
import secrets
import string
import threading
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime

# ============ 配置 ============
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, 'config.json')
# 支持 Railway / 云平台挂载 Volume（环境变量 DATA_DIR）
DATA_DIR = os.environ.get("DATA_DIR") or BASE_DIR
os.makedirs(DATA_DIR, exist_ok=True)
DB_FILE = os.path.join(DATA_DIR, 'accounts.db')

DEFAULT_CONFIG = {
    "bot_token": os.environ.get("BOT_TOKEN", ""),
    "admin_ids": [int(x) for x in os.environ.get("ADMIN_IDS", "").split(",") if x.strip()],
    "poll_timeout": 30,          # 长轮询等待秒数
    "allow_reclaim": False,      # 是否允许重复领取
    "welcome_text": (
        "🎁 欢迎！\n\n"
        "点击下面的按钮，即可领取一个账号。\n"
        "每人限领 1 个，领完不补。"
    ),
    "claim_button": "领取账号",
    "no_stock_text": "😢 账号已经发完了。\n请稍后再来，或者联系管理员。",
    "already_text": "你已经领过了 ✅\n\n账号：{account}\n密码：{password}\n\n如需重置请联系管理员。",
    "success_text": (
        "🎉 领取成功！\n\n"
        "账号：{account}\n密码：{password}\n\n"
        "⚠️ 请立即保存，消息删除后无法找回。"
    ),
    "stock_warning": 10,          # 库存低于这个数提示管理员
    # 领取成功时附在账号密码下方的使用说明（{site} {account} {password} 会被替换）
    "usage_text": (
        "📌 使用方法\n\n"
        "1. 打开登录地址：{site}\n"
        "2. 用户名：{account}\n"
        "3. 密码：{password}\n\n"
        "⚠️ 请勿修改密码，多人共用同一套规则。\n"
        "⚠️ 仅限本人使用，请勿转发。"
    ),
    # 默认站点（导入时没有写地址就用这个）
    "default_site": "",
}


def load_config():
    """优先读环境变量（Railway 等云平台），本地模式读 config.json"""
    # ---- 云平台模式 ----
    if os.environ.get("BOT_TOKEN"):
        cfg = dict(DEFAULT_CONFIG)
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                    local = json.load(f)
                for k, v in local.items():
                    if k not in ('bot_token', 'admin_ids'):
                        cfg[k] = v
            except Exception:
                pass
        return cfg

    # ---- 本地模式 ----
    if not os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(DEFAULT_CONFIG, f, ensure_ascii=False, indent=2)
        print('首次运行，已生成 config.json，请填入 bot_token 和 admin_ids')
        sys.exit(0)

    with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
        cfg = json.load(f)
    for k, v in DEFAULT_CONFIG.items():
        cfg.setdefault(k, v)
    return cfg


CFG = load_config()
TOKEN = CFG['bot_token']
API = 'https://api.telegram.org/bot%s/' % TOKEN


# ============ 数据库 ============
def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account TEXT NOT NULL,
        password TEXT NOT NULL,
        site TEXT DEFAULT '',
        note TEXT DEFAULT '',
        claimed_by INTEGER DEFAULT NULL,
        claimed_at TEXT DEFAULT NULL,
        claimed_name TEXT DEFAULT NULL
    )''')
    # 老库迁移：补 site / note 列
    cols = [r[1] for r in c.execute('PRAGMA table_info(accounts)').fetchall()]
    if 'site' not in cols:
        c.execute("ALTER TABLE accounts ADD COLUMN site TEXT DEFAULT ''")
    if 'note' not in cols:
        c.execute("ALTER TABLE accounts ADD COLUMN note TEXT DEFAULT ''")
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        first_seen TEXT,
        last_seen TEXT
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS state (
        key TEXT PRIMARY KEY,
        value TEXT
    )''')
    conn.commit()
    conn.close()


def db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn


# ============ Telegram API ============
def api_call(method, params=None, timeout=60):
    url = API + method
    data = None
    if params:
        data = json.dumps(params).encode('utf-8')
    req = urllib.request.Request(url, data=data,
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode('utf-8'))
        except Exception:
            return {'ok': False, 'description': str(e)}
    except Exception as e:
        return {'ok': False, 'description': str(e)}


def send(chat_id, text, reply_markup=None, parse_mode=None):
    p = {'chat_id': chat_id, 'text': text,
         'disable_web_page_preview': True}
    if reply_markup:
        p['reply_markup'] = reply_markup
    if parse_mode:
        p['parse_mode'] = parse_mode
    return api_call('sendMessage', p)


def edit(chat_id, message_id, text, reply_markup=None):
    p = {'chat_id': chat_id, 'message_id': message_id, 'text': text,
         'disable_web_page_preview': True}
    if reply_markup:
        p['reply_markup'] = reply_markup
    return api_call('editMessageText', p)


def answer_cb(cb_id, text=''):
    api_call('answerCallbackQuery', {'callback_query_id': cb_id, 'text': text})


# ============ 业务逻辑 ============
def is_admin(uid):
    return uid in CFG['admin_ids']


def touch_user(msg):
    uid = msg['from']['id']
    now = datetime.now().isoformat(timespec='seconds')
    conn = db()
    c = conn.cursor()
    c.execute('SELECT user_id FROM users WHERE user_id=?', (uid,))
    if c.fetchone():
        c.execute('UPDATE users SET last_seen=?, username=?, first_name=? WHERE user_id=?',
                  (now, msg['from'].get('username'), msg['from'].get('first_name'), uid))
    else:
        c.execute('INSERT INTO users (user_id,username,first_name,first_seen,last_seen) VALUES (?,?,?,?,?)',
                  (uid, msg['from'].get('username'), msg['from'].get('first_name'), now, now))
    conn.commit()
    conn.close()


def stock_count():
    conn = db()
    n = conn.execute('SELECT COUNT(*) FROM accounts WHERE claimed_by IS NULL').fetchone()[0]
    conn.close()
    return n


def total_count():
    conn = db()
    n = conn.execute('SELECT COUNT(*) FROM accounts').fetchone()[0]
    conn.close()
    return n


def get_user_account(uid):
    conn = db()
    row = conn.execute('SELECT account,password,site,claimed_at FROM accounts WHERE claimed_by=?',
                       (uid,)).fetchone()
    conn.close()
    return row


def claim_account(uid, name):
    """原子领取：用事务保证不会两个人拿到同一个账号"""
    now = datetime.now().isoformat(timespec='seconds')
    conn = db()
    try:
        c = conn.cursor()
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT id,account,password,site FROM accounts WHERE claimed_by IS NULL '
                        'ORDER BY id LIMIT 1').fetchone()
        if not row:
            conn.rollback()
            conn.close()
            return None
        c.execute('UPDATE accounts SET claimed_by=?, claimed_at=?, claimed_name=? WHERE id=?',
                  (uid, now, name, row['id']))
        conn.commit()
        acc = (row['account'], row['password'], row['site'] or '')
    except Exception:
        conn.rollback()
        conn.close()
        raise
    conn.close()

    left = stock_count()
    if left <= CFG['stock_warning'] and left > 0:
        for admin in CFG['admin_ids']:
            send(admin, '⚠️ 库存预警：只剩 %d 个账号' % left)
    elif left == 0:
        for admin in CFG['admin_ids']:
            send(admin, '🚨 库存已空！请及时补充。')
    return acc


def claim_kb():
    return {'inline_keyboard': [[
        {'text': CFG['claim_button'], 'callback_data': 'claim'}
    ]]}


# ============ 命令处理 ============
def handle_start(msg):
    uid = msg['from']['id']
    touch_user(msg)

    existing = get_user_account(uid)
    if existing and not CFG['allow_reclaim']:
        send(msg['chat']['id'],
             CFG['already_text'].format(account=existing['account'], password=existing['password']))
        return

    if stock_count() <= 0:
        send(msg['chat']['id'], CFG['no_stock_text'])
        return

    send(msg['chat']['id'], CFG['welcome_text'], reply_markup=claim_kb())


def handle_claim(uid, name, chat_id, message_id):
    existing = get_user_account(uid)
    if existing and not CFG['allow_reclaim']:
        answer_cb(uid, '你已经领过了')
        edit(chat_id, message_id,
             CFG['already_text'].format(account=existing['account'],
                                        password=existing['password'])
             + '\n\n' + build_usage(existing),
             reply_markup={'inline_keyboard': []})
        return

    acc = claim_account(uid, name)
    if not acc:
        answer_cb(uid, '账号已发完')
        edit(chat_id, message_id, CFG['no_stock_text'],
             reply_markup={'inline_keyboard': []})
        return

    answer_cb(uid, '领取成功')
    edit(chat_id, message_id,
         build_delivery_text(acc),
         reply_markup={'inline_keyboard': []})


def build_usage(row):
    """生成使用说明（含登录地址）"""
    tpl = CFG.get('usage_text') or ''
    if not tpl:
        return ''
    site = (row['site'] if 'site' in row.keys() else '') or CFG.get('default_site', '') or '（未设置）'
    try:
        return tpl.format(site=site, account=row['account'], password=row['password'])
    except (KeyError, IndexError):
        return ''


def build_delivery_text(acc):
    """领取成功时的完整消息：成功文案 + 使用说明"""
    row = {'account': acc[0], 'password': acc[1],
           'site': acc[2] if len(acc) > 2 else ''}
    head = CFG['success_text'].format(account=row['account'], password=row['password'])
    tail = build_usage(row)
    return head + ('\n\n' + tail if tail else '')


def handle_myaccount(msg):
    touch_user(msg)
    uid = msg['from']['id']
    row = get_user_account(uid)
    if not row:
        send(msg['chat']['id'], '你还没有领取过账号。\n发送 /start 领取。')
        return
    txt = ('📋 你领取的账号\n\n账号：%s\n密码：%s\n领取时间：%s'
           % (row['account'], row['password'], row['claimed_at']))
    extra = build_usage(row)
    if extra:
        txt += '\n\n' + extra
    send(msg['chat']['id'], txt)


# ============ 管理命令 ============
ADMIN_HELP = """🛠 管理员命令

/stats            库存统计
/list             查看未领取账号
/add 账号 密码 [站点]  添加一个
/import           批量导入（下一条消息，每行一条）
                  支持三种写法：
                    账号 密码
                    账号 密码 https://站点
                    账号 | 密码 | https://站点 | 说明
/export           导出已领记录
/reset 用户ID      重置某人领取记录
/broadcast 文本    群发
/users            用户列表"""


def handle_admin(msg, text):
    uid = msg['from']['id']
    chat = msg['chat']['id']

    if not is_admin(uid):
        send(chat, '⛔ 你没有管理员权限。')
        return

    parts = text.split(maxsplit=1)
    cmd = parts[0].lower()

    if cmd == '/admin':
        send(chat, ADMIN_HELP)
        return

    if cmd == '/stats':
        total = total_count()
        left = stock_count()
        conn = db()
        users = conn.execute('SELECT COUNT(*) FROM users').fetchone()[0]
        conn.close()
        claimed = total - left
        send(chat,
             '📊 库存统计\n\n'
             '总账号：%d\n'
             '已领取：%d\n'
             '剩余：%d\n'
             '用户数：%d' % (total, claimed, left, users))
        return

    if cmd == '/list':
        conn = db()
        rows = conn.execute('SELECT account,password,site FROM accounts WHERE claimed_by IS NULL '
                            'ORDER BY id LIMIT 30').fetchall()
        conn.close()
        if not rows:
            send(chat, '没有未领取的账号。')
            return
        lines = ['📦 未领取账号（前 30 个，共 %d 个）\n' % stock_count()]
        for r in rows:
            site = ('  ' + r['site']) if r['site'] else ''
            lines.append('%s  %s%s' % (r['account'], r['password'], site))
        send(chat, '\n'.join(lines))
        return

    if cmd == '/add':
        if len(parts) < 2 or len(parts[1].split()) < 2:
            send(chat, '用法：/add 账号 密码 [站点链接]')
            return
        parsed = parse_import_line(parts[1])
        if not parsed:
            send(chat, '格式不对。用法：/add 账号 密码 [站点链接]')
            return
        a, p, site, note = parsed
        conn = db()
        conn.execute('INSERT INTO accounts (account,password,site,note) VALUES (?,?,?,?)',
                     (a, p, site, note))
        conn.commit()
        conn.close()
        send(chat, '✅ 已添加%s，当前库存 %d'
             % (('（站点：%s）' % site) if site else '', stock_count()))
        return

    if cmd == '/import':
        set_state(uid, 'importing')
        send(chat, '请把账号列表发过来，每行一条，格式：\n\n账号 密码\n账号 密码\n\n发送 /cancel 取消')
        return

    if cmd == '/cancel':
        set_state(uid, None)
        send(chat, '已取消。')
        return

    if cmd == '/export':
        conn = db()
        rows = conn.execute('SELECT account,password,site,claimed_by,claimed_name,claimed_at '
                            'FROM accounts WHERE claimed_by IS NOT NULL ORDER BY claimed_at').fetchall()
        conn.close()
        if not rows:
            send(chat, '还没有人领取。')
            return
        lines = ['账号 | 密码 | 站点 | 用户ID | 姓名 | 时间']
        for r in rows:
            lines.append('%s | %s | %s | %s | %s | %s' % (
                r['account'], r['password'], r['site'] or '-', r['claimed_by'],
                r['claimed_name'] or '', r['claimed_at']))
        # 文件太大就分段发
        text = '\n'.join(lines)
        if len(text) > 3800:
            for i in range(0, len(text), 3800):
                send(chat, text[i:i + 3800])
        else:
            send(chat, text)
        return

    if cmd == '/reset':
        if len(parts) < 2:
            send(chat, '用法：/reset 用户ID')
            return
        try:
            target = int(parts[1].strip())
        except ValueError:
            send(chat, '用户ID必须是数字')
            return
        conn = db()
        n = conn.execute('SELECT COUNT(*) FROM accounts WHERE claimed_by=?', (target,)).fetchone()[0]
        conn.execute('UPDATE accounts SET claimed_by=NULL, claimed_at=NULL, claimed_name=NULL '
                     'WHERE claimed_by=?', (target,))
        conn.commit()
        conn.close()
        send(chat, '✅ 已重置用户 %d 的 %d 条记录，账号回到库存。' % (target, n))
        return

    if cmd == '/users':
        conn = db()
        rows = conn.execute('SELECT user_id,username,first_name,last_seen FROM users '
                            'ORDER BY last_seen DESC LIMIT 50').fetchall()
        conn.close()
        if not rows:
            send(chat, '还没有用户。')
            return
        lines = ['👥 用户列表（最近 50）']
        for r in rows:
            lines.append('%s | @%s | %s' % (r['user_id'], r['username'] or '-', r['first_name'] or '-'))
        send(chat, '\n'.join(lines))
        return

    if cmd == '/broadcast':
        if len(parts) < 2:
            send(chat, '用法：/broadcast 消息内容')
            return
        content = parts[1]
        conn = db()
        uids = [r['user_id'] for r in conn.execute('SELECT user_id FROM users').fetchall()]
        conn.close()
        ok = fail = 0
        for u in uids:
            r = send(u, content)
            if r.get('ok'):
                ok += 1
            else:
                fail += 1
            time.sleep(0.05)
        send(chat, '📢 群发完成：成功 %d，失败 %d' % (ok, fail))
        return

    send(chat, '未知命令。发送 /admin 查看帮助。')


def set_state(uid, val):
    conn = db()
    conn.execute('INSERT OR REPLACE INTO state (key,value) VALUES (?,?)', (str(uid), val))
    conn.commit()
    conn.close()


def get_state(uid):
    conn = db()
    row = conn.execute('SELECT value FROM state WHERE key=?', (str(uid),)).fetchone()
    conn.close()
    return row['value'] if row else None



def parse_import_line(line):
    """解析一行导入数据，支持多种格式：
       用户 密码
       用户 密码 说明...
       用户 密码 | 网站链接
       用户 | 密码 | 网站链接
       用户 | 密码 | 网站链接 | 说明
       登录地址：URL 用户名：USER 密码：PASS     ← 贴中文标签也能认
    返回 (account, password, site, note) 或 None
    """
    line = line.strip()
    if not line:
        return None

    # 格式 A：中文标签 "登录地址：xxx 用户名：xxx 密码：xxx"
    if '用户名' in line and '密码' in line:
        def grab(label, nxt=None):
            i = line.find(label + '：')
            if i < 0:
                i = line.find(label + ':')
            if i < 0:
                return ''
            start = i + len(label) + 1
            end = len(line)
            if nxt:
                for l2 in nxt:
                    j1 = line.find(l2 + '：', start)
                    j2 = line.find(l2 + ':', start)
                    cand = [x for x in (j1, j2) if x >= 0]
                    if cand:
                        end = min(end, min(cand))
            return line[start:end].strip().strip('，,').strip()
        site = grab('登录地址', ['用户名', '账号', '密码'])
        user = grab('用户名', ['密码']) or grab('账号', ['密码'])
        pwd = grab('密码')
        if user and pwd:
            site = url_from_text(site) or url_from_text(line) or ''
            return (user, pwd, site, '')
        return None

    # 格式 B：竖线分隔
    if '|' in line:
        cuts = [x.strip() for x in line.split('|')]
        if len(cuts) >= 3:
            # 判断哪一格是 URL
            url_i = None
            for i, c in enumerate(cuts):
                if c.startswith('http://') or c.startswith('https://'):
                    url_i = i
                    break
            if url_i is not None:
                rest = [c for i, c in enumerate(cuts) if i != url_i and c]
                if len(rest) >= 2:
                    return (rest[0], rest[1], cuts[url_i], ' '.join(rest[2:]))
            if len(cuts) >= 2:
                return (cuts[0], cuts[1], '', ' '.join(cuts[2:]))
        elif len(cuts) == 2:
            return (cuts[0], cuts[1], '', '')
        return None

    # 格式 C：空格分隔；若含 URL 则扒出来
    sp = line.split()
    if len(sp) < 2:
        return None
    site = ''
    rest = []
    for tok in sp:
        if tok.startswith('http://') or tok.startswith('https://'):
            site = tok
        else:
            rest.append(tok)
    if len(rest) < 2:
        return None
    return (rest[0], rest[1], site, ' '.join(rest[2:]))


def url_from_text(t):
    """从任意文本里抓第一个 http(s) 链接"""
    import re as _re
    m = _re.search(r'https?://[^\s，,、）)\]】]+', t or '')
    return m.group(0) if m else ''

def handle_import(msg):
    uid = msg['from']['id']
    chat = msg['chat']['id']
    text = msg.get('text', '').strip()
    if not text:
        send(chat, '没有收到内容，请重新发送或 /cancel。')
        return
    lines = [l.strip() for l in text.split('\n') if l.strip()]
    added = skipped = 0
    skipped_lines = []
    conn = db()
    for line in lines:
        parsed = parse_import_line(line)
        if not parsed:
            skipped += 1
            skipped_lines.append(line[:40])
            continue
        a, p, site, note = parsed
        exists = conn.execute('SELECT id FROM accounts WHERE account=?', (a,)).fetchone()
        if exists:
            skipped += 1
            continue
        conn.execute('INSERT INTO accounts (account,password,site,note) VALUES (?,?,?,?)',
                     (a, p, site, note))
        added += 1
    conn.commit()
    conn.close()
    set_state(uid, None)

    msg = ('✅ 导入完成\n新增：%d\n跳过（重复或格式错）：%d\n当前库存：%d'
           % (added, skipped, stock_count()))
    if skipped_lines:
        msg += '\n\n⚠️ 以下格式无法识别：\n' + '\n'.join('· ' + l for l in skipped_lines[:10])
        if len(skipped_lines) > 10:
            msg += '\n… 共 %d 行' % len(skipped_lines)
    send(chat, msg)


# ============ 消息入口 ============
def handle_update(upd):
    # 回调按钮
    if 'callback_query' in upd:
        cb = upd['callback_query']
        uid = cb['from']['id']
        name = cb['from'].get('first_name', '') or cb['from'].get('username', '')
        if cb.get('data') == 'claim':
            handle_claim(uid, name, cb['message']['chat']['id'], cb['message']['message_id'])
        return

    msg = upd.get('message')
    if not msg:
        return

    text = (msg.get('text') or '').strip()
    if not text:
        return

    # 导入状态拦截
    if text.startswith('/'):
        if text in ('/cancel', '/import'):
            handle_admin(msg, text)
            return
    else:
        st = get_state(msg['from']['id'])
        if st == 'importing' and is_admin(msg['from']['id']):
            apply_import(msg)
            return

    low = text.split()[0].lower() if text else ''

    if low in ('/start', '/claim'):
        handle_start(msg)
    elif low in ('/myaccount', '/me'):
        handle_myaccount(msg)
    elif low == '/help':
        send(msg['chat']['id'],
             '📖 使用说明\n\n'
             '/start      领取账号\n'
             '/myaccount  查看我的账号\n'
             '/help       显示帮助')
    elif low in ('/stats', '/list', '/add', '/import', '/export', '/reset',
                 '/broadcast', '/users', '/admin', '/cancel'):
        handle_admin(msg, text)
    else:
        send(msg['chat']['id'], '发送 /start 领取账号，或 /help 查看说明。')


def apply_import(msg):
    handle_import(msg)


# ============ 主循环 ============
def poll_loop():
    offset = 0
    print('🤖 Bot 已启动，等待消息...')
    while True:
        try:
            r = api_call('getUpdates',
                         {'offset': offset + 1, 'timeout': CFG['poll_timeout'],
                          'allowed_updates': ['message', 'callback_query']},
                         timeout=CFG['poll_timeout'] + 10)
            if r.get('ok'):
                for upd in r.get('result', []):
                    offset = max(offset, upd['update_id'])
                    threading.Thread(target=handle_update, args=(upd,), daemon=True).start()
            else:
                err = r.get('description', '')
                if 'Conflict' in err:
                    print('⚠️ 有另一个实例在运行，等待...')
                elif 'Unauthorized' in err:
                    print('❌ Token 无效，请检查 config.json')
                    sys.exit(1)
                time.sleep(3)
        except KeyboardInterrupt:
            print('\n👋 已停止')
            break
        except Exception as e:
            print('轮询异常：', e)
            time.sleep(3)


def main():
    if not TOKEN or TOKEN == '':
        print('❌ 请先在 config.json 里填入 bot_token')
        sys.exit(1)
    if not CFG['admin_ids']:
        print('⚠️ 没有配置 admin_ids，管理命令不可用')

    init_db()

    me = api_call('getMe')
    if not me.get('ok'):
        print('❌ 无法连接 Telegram：', me.get('description'))
        sys.exit(1)
    print('✅ 已连接：@%s' % me['result']['username'])
    print('   库存：%d 个账号' % stock_count())

    poll_loop()


if __name__ == '__main__':
    main()
