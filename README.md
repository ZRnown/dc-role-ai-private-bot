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

机器人上线前只必须配置 `DISCORD_TOKEN`。上线后，审核频道、私密频道分类、管理员角色、DeepSeek API Key、AI 模型和系统提示词都可以直接在 Discord 里用控制面板命令配置，不需要反复改配置文件。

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

## Discord 控制面板配置

管理员在服务器里使用：

```text
/config_panel
```

查看当前配置。

配置审核频道和私密频道分类：

```text
/config_channels review_channel:#审核频道 private_category:私密分类
```

配置可审核的管理员身份组：

```text
/config_admin role:@管理员
```

配置 DeepSeek：

```text
/config_ai api_key:你的Key model:deepseek-chat base_url:https://api.deepseek.com
```

配置 AI 系统提示词：

```text
/config_prompt prompt:你是一个简洁友好的中文助手
```

服务器主和拥有 Administrator 权限的成员始终可以审核私密频道申请；`/config_admin` 配置的是额外允许审核的身份组。

## 环境变量

见 `env.example`。

关键配置：

- `DISCORD_TOKEN`：必填，机器人上线前必须知道
- `GUILD_ID`：可选，只用于让单个服务器更快同步斜杠命令
- `DB_PATH`：可选，SQLite 数据库路径
- `REVIEW_CHANNEL_ID`、`PRIVATE_CATEGORY_ID`、`ADMIN_ROLE_ID`、`DEEPSEEK_API_KEY`：可选 fallback，推荐用 Discord 控制面板配置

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

- Discord 控制面板配置
- 身份组按钮配置
- 用户领取身份组记录和到期时间
- 私密频道申请、审核状态和创建出的频道 ID
