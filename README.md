# 账号自动派发 Telegram Bot

一个轻量、稳定的账号发放机器人。用户点一下按钮就领到一个账号，每人限一个，领完即止。

仅依赖 Python 标准库，不需要装任何第三方包。

---

## 一、准备工作

### 1. 创建 Bot

1. Telegram 搜索 **@BotFather**
2. 发 `/newbot`
3. 起个名字（比如 `账号派发`）和用户名（必须以 `bot` 结尾，比如 `myaccount_bot`）
4. BotFather 会给你一串 Token，长这样：
   ```
   1234567890:AAHxxxxxxxxxxxxxxxxxxxxxxxxxx
   ```

### 2. 获取你的用户 ID

1. Telegram 搜索 **@userinfobot**
2. 发任意消息
3. 它会回复你的 ID，一个数字，比如 `8324966483`

---

## 二、配置

打开 `config.json`，填入：

```json
{
  "bot_token": "1234567890:AAHxxxxxxxxxxxxxxxxxxxxxxxxxx",
  "admin_ids": [8324966483]
}
```

其他字段可以保持默认，也可以按需调整：

| 字段 | 说明 | 默认 |
|---|---|---|
| `allow_reclaim` | 是否允许重复领取 | `false` |
| `welcome_text` | 欢迎语 | 见文件 |
| `claim_button` | 按钮文字 | `领取账号` |
| `no_stock_text` | 库存空的提示 | 见文件 |
| `already_text` | 已领过的提示（支持 `{account}` `{password}`） | 见文件 |
| `success_text` | 领取成功的提示（支持 `{account}` `{password}`） | 见文件 |
| `stock_warning` | 库存剩几个时提醒管理员 | `10` |
| `poll_timeout` | 长轮询等待秒数 | `30` |

---

## 三、导入账号

### 方式一：批量导入（推荐）

1. 给 Bot 发 `/import`
2. 它会让你发账号列表
3. 直接粘贴，每行一个，格式 `账号 密码`：

```
user001  Pass@1234
user002  Pass@5678
user003  Pass@9012
```

4. 发送后它会告诉你新增了几个

### 方式二：单个添加

```
/add user001 Pass@1234
```

### 重复账号

导入时会自动跳过已存在的账号名，不会重复入库。

---

## 四、启动

```bash
cd account-bot
python3 bot.py
```

看到这样的输出就是成功了：

```
✅ 已连接：@myaccount_bot
   库存：100 个账号
🤖 Bot 已启动，等待消息...
```

---

## 五、用户怎么用

| 操作 | 说明 |
|---|---|
| 发 `/start` | 看到欢迎语和「领取账号」按钮 |
| 点按钮 | 立即领到一个账号，显示账号和密码 |
| 发 `/myaccount` | 随时查看自己领过的账号 |
| 发 `/help` | 查看帮助 |

**每人限领一个。** 领过之后再发 `/start`，会直接告诉你已领的账号，不会重复发。

---

## 六、管理员命令

| 命令 | 说明 |
|---|---|
| `/admin` | 显示管理帮助 |
| `/stats` | 库存统计（总数、已领、剩余、用户数） |
| `/list` | 查看未领取的账号（前 30 个） |
| `/add 账号 密码` | 添加一个账号 |
| `/import` | 批量导入 |
| `/export` | 导出已领记录（账号、密码、用户ID、姓名、时间） |
| `/reset 用户ID` | 重置某人的领取记录，账号回到库存 |
| `/users` | 用户列表（最近 50 个） |
| `/broadcast 内容` | 给所有用户群发消息 |
| `/cancel` | 取消当前操作（比如导入中途放弃） |

---

## 七、库存预警

库存低于 `stock_warning`（默认 10 个）时，会自动给所有管理员发提醒。

库存为 0 时，用户点按钮会看到「账号已经发完了」。

---

## 八、数据存哪

所有数据都在 `accounts.db`（SQLite），包括：
- 账号库存
- 领取记录（谁、什么时候、领了哪个）
- 用户列表

**备份直接复制这个文件就行。**

想导出 Excel 的话，用 `/export` 命令把记录发出来，复制粘贴到表格里。

---

## 九、常见问题

**Q：提示 `Conflict: terminated by other getUpdates request`？**

有另一个实例在跑。检查一下是不是开了两个 `bot.py`，关掉多余的那个。

**Q：提示 `Unauthorized`？**

Token 填错了。回 BotFather 重新复制一次。

**Q：管理命令没反应？**

`admin_ids` 里没填你的用户 ID，或者填错了。用 @userinfobot 查一下。

**Q：想让人可以重复领？**

`config.json` 里把 `allow_reclaim` 改成 `true`。

**Q：账号发完了怎么办？**

用 `/import` 继续导入，或者 `/add` 单个加。导入后用户点按钮就能领到。

**Q：怎么知道谁领了什么？**

`/export` 命令，会输出完整记录。

---

## 十、文件结构

```
account-bot/
├── bot.py          主程序
├── config.json     配置（token、管理员、文案）
├── accounts.db     数据库（自动生成）
└── README.md       本说明
```

---

## 十一、安全提醒

- `config.json` 里有 Token，不要发给别人，也不要传到公开仓库
- Token 泄漏了就回 BotFather 发 `/revoke` 重置
- 账号密码通过 Telegram 私聊发送，不要在群里发

---

需要常驻运行的话，可以用服务器上的 `systemd`、`supervisor` 或 `tmux` 保持后台。我这里只负责把机器人做好给你，长期在线部署需要你自己的服务器。
