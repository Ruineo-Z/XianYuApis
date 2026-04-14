# 闲鱼消息事件类型观察记录

> 观察日期：2026-04-14
> 目的：摸清用户发起对话、发送各类消息时的 WebSocket payload 结构
> 数据来源：通过 debug_listener.py 监听 + 飞书自发自记对照

---

## objectType 枚举（已知值）

| objectType | 含义 | 是否系统消息 |
|---|---|---|
| 40000 | 新消息（最常见） | ❌ 用户/平台消息 |
| 40005 | **下单（创建订单，未付款）** | ✅ 系统推送 |
| 40006 | 会话建立/变更事件 | ❌ 状态事件 |
| 40007 | **交易状态变更**（等待发货/交易关闭/退款等） | ✅ 系统推送 |
| 40103 | 消息内容变更（旧消息被更新/替换） | ✅ 系统推送 |
| 40105 | 消息卡片按钮状态变更（如"去发货"→"已付款"） | ✅ 系统推送 |

---

## contentType 枚举（已知值）

| contentType | 含义 | 是否用户发送 | 关键字段 |
|---|---|---|---|
| 1 | 文字消息 | ✅ | `text` |
| 7 | 商品卡片 | ✅ | `itemCard.item.itemId`, `itemCard.item.title`, `itemCard.item.price` |
| 14 | 平台提示卡片（蚂蚁森林能量等） | ✅ 平台推送 | `tip.tip`, `tip.argInfo` |
| 26 | 动态卡片（dxCard）：合约申请/付款确认/退款卡片等 | ✅ | `dxCard.item.exContent.title`, `dxCard.item.exContent.button.text`, `bizTag.taskId` |
| 30 | 位置卡片 | ✅ | `locationCard.latitude`, `locationCard.longitude`, `locationCard.title` |
| 33 | 文件 | ✅ | `file.fileKey`, `file.displayName`, `file.fileSize` |

---

## senderUserType 枚举（已知值）

| senderUserType | 含义 | 备注 |
|---|---|---|
| 0 | 普通用户消息 | 目前实测到的所有用户消息都是 0 |
| 2 | 系统消息 | 代码中推测，未实测 |
| 3 | 平台消息/机器人 | 代码中推测，未实测 |

---

## bizTag.taskName 业务语义对照（核心）

`bizTag.taskName` 是判断消息业务类型的关键字段，`updateKey` 可作为状态机流转的 key：

| bizTag.taskName | 含义 | 触发时机 | updateKey 示例 |
|---|---|---|---|
| `交易-服务-个性化合约-买家申请卖家发起-卖家` | 合约申请 | 买家点"我想要" | - |
| `付款完成待发货_卖家-正向升级` | 买家付款 | 付款成功 | `TRADE_PAID_DONE_SELLER` |
| `已拍下_未付款_卖家` | 等待付款 | 下单未付 | `not_pay_seller` |
| `发起退款申请_卖家-新逆向url` | 买家退款 | 申请退款 | `BUYER_REFUND_WHEN_PAID_SELLER` |
| `退款成功_卖家` | 退款完成 | 卖家同意退款后 | - |
| `买卖合约｜申请创建合约` | 合约卡片 | 合约相关 | - |
| `神奇鱼塘-蚂蚁森林能量` | 平台提示 | 系统推送 | - |

> `updateKey` 字段格式：`{sid}:{orderId}:{state}:{bizTag}:{contentType}`

---

## 字段提取结论

### 1. item_id 获取

- **建立会话时**：建立会话的事件（40006）payload 中无 item_id
- **消息内**：几乎所有消息的 `reminderUrl` 都携带 `itemId` 参数
  ```
  reminderUrl: fleamarket://message_chat?itemId=1044480792277&...
  ```
- **商品卡片内**：`itemCard.item.itemId` 直接携带

### 2. 会话 ID（sid/cid）

- 字段 `2`（即 `message_block["2"]`）是 cid，格式如 `60583450343@goofish`
- 解码后是纯数字字符串

### 3. 用户 ID

- `senderUserId` 字段，如 `2222323614317`
- 系统消息（40007）**无** `senderUserId` 字段，仅有会话 ID

### 4. 用户昵称

- `reminderTitle` 字段，如 `x***5`（脱敏后的昵称）

### 5. 消息内容

- 文字：`reminderContent` 或 `text`
- 商品卡片：`itemCard.item.title` + `itemCard.item.price`
- 合约申请：`dxCard.item.exContent.title` + `dxCard.item.exContent.desc`
- 位置：`locationCard.title`
- 文件：`file.displayName`

---

## 待观察事件（尚未触发）

- [x] 买家撤销售后/交易关闭 → **已触发（40007）**
- [x] 下单（未付款） → **已触发（40005）**
- [x] 买家付款通知 → **已触发（40007 + 40000 contentType=26）**
- [x] 买家退款申请 → **已触发（40007 + 40000 contentType=26）**
- [x] 卖家同意退款 → **已触发（40000 contentType=14 tip + 40007）**
- [ ] 卖家发货通知（系统消息）
- [ ] 商品下架/售罄通知
- [ ] 撤回消息（objectType=3）
- [ ] 已读回执
- [ ] 用户发语音
- [ ] 用户发表情

---

## 初步结论

1. **item_id 可以获取**：几乎所有消息的 `reminderUrl` 都带，或从商品卡片直接解析
2. **商品上下文**：需要通过 item_id 调用 `get_item_info` 获取，价格、标题、描述都能拿到
3. **消息来源判断**：`senderUserId` 存在说明是买家发来的消息；40007 无该字段说明是系统通知
4. **业务类型判断**：看 `bizTag.taskName` 和 `updateKey`，这两个字段承载了完整的业务语义
5. **商品卡片聊天历史**：当前按 `sender_user_id` 查询，无法按 `item_id` 筛选
6. **推送控制**：`closePushReceiver: true` 的消息不推送，常见于退款成功等系统通知
7. **完整交易生命周期已验证**：下单 → 付款 → 退款申请 → 退款成功 → 交易关闭，全链路事件类型已知
