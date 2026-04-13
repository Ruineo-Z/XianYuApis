# 闲鱼 Supabase + LangChain 客服设计

**目标：** 让单账号闲鱼客服先跑通“收消息 -> 查历史 -> 生成回复 -> 发回闲鱼”的闭环。

**范围：** 只做通用客服，不做垂类知识库、用户画像、向量检索或多账号调度。长期记忆先等同于对话历史入库。

**架构：** `goofish_live.py` 继续负责闲鱼 WebSocket 收发；Supabase 只负责保存和读取对话历史；LangChain 只负责把历史消息和当前消息组装成 LLM 输入并生成回复。第一版不引入额外中间层。

**技术栈：** Python 3.12、uv、websockets、requests、Supabase、LangChain、OpenAI-compatible Chat Model。

---

## 数据模型

只保留一张 `messages` 表：

- `id`: UUID 主键
- `cid`: 闲鱼会话 id
- `sender_user_id`: 对方用户 id
- `role`: `user` 或 `assistant`
- `content`: 消息正文
- `item_id`: 商品 id，可空
- `created_at`: 创建时间

查询历史时，以 `sender_user_id` 为主键维度，`cid` 和 `item_id` 只作为上下文和过滤信息。这样可以跨会话保留长期对话历史，但不会先引入更复杂的分层记忆。

## 消息流

1. 闲鱼推送消息进入 `handle_message()`。
2. 解析出 `cid`、`sender_user_id`、`item_id` 和文本内容。
3. 先把用户消息写入 Supabase。
4. 从 Supabase 取该用户最近 N 条消息作为历史。
5. LangChain 组装 system prompt + 历史消息 + 当前消息。
6. LLM 生成回复文本。
7. 把回复写回 Supabase。
8. 通过现有 WebSocket 发送回闲鱼。

## 回复规则

- 语气尽量像真实客服，简洁、自然、礼貌。
- 没有把握的信息不要编造。
- 缺少关键信息时直接追问。
- 用户只是打招呼时，回复简短引导即可。

## 失败策略

- Supabase 不可用时，降级为“只用当前消息”生成回复，保证客服不中断。
- LLM 不可用时，返回安全兜底文案，不阻塞主循环。
- 任意单条消息解析失败时，只记录日志，不影响后续消息。

## 非目标

- 不做向量库。
- 不做商品知识库。
- 不做自动分类和多策略路由。
- 不做多账号或多店铺抽象。

