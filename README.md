# Discord Role AI Private Channel Bot

这是基于 `ZRnown/dc_trial` 改造的 Discord 机器人，支持：

- 点击按钮自动领取对应身份组
- 身份组可设置有效天数，也可以设置为不限时
- 私密频道申请按钮
- 管理员或服务器主审核同意后自动创建仅申请人可见的频道
- 私聊机器人、@机器人、或使用 `/ask` 与 DeepSeek API 聊天

## 复用的开源库

- `Rapptz/discord.py`：Discord Bot SDK。当前 16,099 star，未归档，最近更新 2026-07-06。
- `openai/openai-python`：OpenAI 兼容 API 客户端，用于接入 DeepSeek。当前 31,103 star，未归档，最近更新 2026-07-06。

## 安装

```bash
pip install -r requirements.txt
copy env.example .env
python bot.py
```

## Discord 权限

邀请机器人时至少勾选：

- `bot`
- `applications.commands`
- Manage Roles
- Manage Channels
- View Channels
- Send Messages
- Read Message History
- Use Slash Commands

如果要支持 @机器人聊天，需要在 Discord Developer Portal 的 Bot 页面开启：

- Message Content Intent
- Server Members Intent

机器人身份组必须排在它要发放的身份组上方，否则 Discord 会拒绝发放身份组。

## 环境变量

见 `env.example`。

关键配置：

- `DISCORD_TOKEN`：Discord 机器人 Token
- `GUILD_ID`：服务器 ID
- `REVIEW_CHANNEL_ID`：审核消息发送频道；不填时尝试使用服务器系统频道
- `PRIVATE_CATEGORY_ID`：同意后创建私密频道的分类；可不填
- `ADMIN_ROLE_ID`：可审核的管理员身份组；服务器主和 Administrator 权限用户始终可审核
- `DEEPSEEK_API_KEY`：DeepSeek API Key
- `DEEPSEEK_MODEL`：默认 `deepseek-chat`

## 使用流程

1. 管理员添加可领取身份组：

```text
/addrole role:@会员 duration_days:0
```

`duration_days` 不填或填 `0` 表示不限时；填正整数表示多少天后自动移除身份组。

2. 管理员发送身份组领取面板：

```text
/setup_roles
```

3. 管理员发送私密频道申请面板：

```text
/setup_private
```

4. 用户点击“申请私密频道”后，机器人会把审核卡片发到 `REVIEW_CHANNEL_ID`。管理员或服务器主点击“同意”后，机器人创建私密频道；点击“拒绝”则不创建。

5. AI 聊天：

```text
/ask question:你好
```

也可以私聊机器人，或在服务器频道里 @机器人。

## 数据

机器人使用 SQLite，默认文件为 `discord_bot.db`。

保存内容包括：

- 身份组按钮配置
- 用户领取身份组记录和到期时间
- 私密频道申请、审核状态和创建出的频道 ID
