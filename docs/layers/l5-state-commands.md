# Layer 5：状态管理与斜杠命令

[English](./l5-state-commands.en.md) | 中文

## 核心问题

Claude Code 的多轮消息、用户设置、命令行为是如何组织和更新的？

## 先运行

```bash
python examples/l5_state_commands.py
```

## 先看源码

- `state/`
- `commands/`
- `history.ts`
- `context.ts`

## 关键搜索词

- `AppStateStore`
- `setState`
- `compact`
- `history`

## 这一层要观察什么

- 哪些状态需要不可变更新
- slash command 为什么像“命令注册表”而不是特殊语法
- 历史记录、UI 状态、QueryEngine 局部变量之间怎么分层

## 示例和真实源码的差异

示例保留了 store 和 command 的结构。真实实现字段更多，生命周期更长，也更强调持久化与副作用边界。

### 离线 `/compact` 演示的行为

离线示例中的 `/compact` **不会调用模型，也不保留真实对话语义**：它只把 `messages` 替换成一条计数占位消息 `{"role": "system", "content": "[已压缩 N 条历史消息]"}`。重复执行 `/compact` 时若没有新消息，第二次命令会直接返回 `历史已压缩为摘要`，保留该占位消息且不再调用 `store.set()`，因此不会新增撤销记录。

可复现的离线序列：

```text
1. 追加两条普通消息（例如两次调用 add_message(store, "user", ...)）
2. 执行 /compact        → 返回 "已将 2 条消息压缩为摘要"，历史变为 1 条计数占位消息，撤销栈增加 1 条
3. 再次执行 /compact    → 返回 "历史已压缩为摘要"，保留 "[已压缩 2 条历史消息]"，撤销栈长度不变
```

## 看完后请回答

1. 为什么消息历史不应该直接挂进全局单例？
2. `/compact` 这类命令更像工具、UI 事件，还是状态变换？
3. 什么类型的状态适合持久化，什么类型不适合？
