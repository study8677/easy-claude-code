# Agent Handoff Document — easy-claude-code

## 项目定位

这是一个 **Claude Code 源码学习仓库**。目标是帮助开发者通过可运行的 Python 示例 + 设计哲学文档，系统性地读懂 Claude Code 的 TypeScript 源码。

GitHub 地址：https://github.com/study8677/easy-claude-code

---

## 仓库结构（当前状态）

```
easy_claude_code/
├── README.MD                  # 中文主 README（学习路线入口）
├── README_EN.MD               # 英文 README
├── PHILOSOPHY.MD              # Claude Code 设计哲学（10节深度解析）
├── PHILOSOPHY_EN.MD           # 英文版设计哲学
├── .gitignore                 # claudecode_src/ 已排除，不上传
│
├── examples/                  # 10 个可运行的 Python 示例
│   ├── l1_startup.py          # Layer 1：启动与入口（main.tsx + setup.ts）
│   ├── l2_agent_loop.py       # Layer 2：Agent 核心循环（query.ts，可用 --mock）
│   ├── l3_tool_system.py      # Layer 3：工具系统（Tool.ts + tools/）
│   ├── l4_ui_ink.py           # Layer 4：UI 层 Ink/React（含 spinner 动画）
│   ├── l5_state_commands.py   # Layer 5：状态管理 & 斜杠命令
│   ├── l6_advanced.py         # Layer 6：技能 / 多Agent / 费用追踪
│   ├── l7_permissions.py      # Layer 7：三层权限系统（bashPermissions.ts）
│   ├── l8_streaming.py        # Layer 8：Async Generator 流式架构（可用 --mock）
│   ├── l9_context_mgmt.py     # Layer 9：Context Window 管理 & Prompt Cache
│   └── l10_mcp.py             # MCP 工具发现与调用（对应 L13 文档）
│
├── docs/
│   ├── source-map.md          # 中文源码导图（调用链入口）
│   ├── source-map.en.md       # 英文源码导图
│   ├── layers/                # 15 层双语深挖文档
│   └── articles/              # 双语文章选题路线
│
└── claudecode_src/            # Claude Code TypeScript 源码（本地，已 gitignore）
    ├── src/                   # 主源码目录
    └── vendor/                # Native 模块（音频、图像等）
```

---

## 各示例对应的源码文件

| 示例文件 | 对应源码 | 核心内容 | 需要 API Key |
|---------|---------|---------|------------|
| `l1_startup.py` | `src/main.tsx`, `src/setup.ts`, `src/entrypoints/` | CLI 启动 + 模式分流 | 否 |
| `l2_agent_loop.py` | `src/query.ts` line 307 `while(true)` | Agent Loop 核心循环 | 仅在线模式 |
| `l3_tool_system.py` | `src/Tool.ts`, `src/tools.ts`, `src/tools/BashTool/` | 工具注册表 + 分发 | 否 |
| `l4_ui_ink.py` | `src/components/App.tsx`, `src/ink.ts` | 状态驱动终端渲染 | 否 |
| `l5_state_commands.py` | `src/state/AppStateStore.ts`, `src/commands/` | 不可变状态 + 斜杠命令 | 否 |
| `l6_advanced.py` | `src/skills/`, `src/coordinator/`, `src/cost-tracker.ts` | 技能/多Agent/费用 | 否 |
| `l7_permissions.py` | `src/tools/BashTool/bashPermissions.ts`, `bashSecurity.ts` | 三层权限（语义→规则→询问）| 否 |
| `l8_streaming.py` | `src/query.ts`（async generator + yield* 委托）| 流式事件架构 | 仅在线模式 |
| `l9_context_mgmt.py` | `src/utils/context.ts`, `src/constants/prompts.ts` | Context 监控 + Prompt Cache | 否 |
| `l10_mcp.py` | `src/tools/MCPTool/`, `src/services/mcp/` | MCP 工具发现、注册和调用 | 否 |

---

## 已验证的源码事实（可直接引用）

以下内容均已在源码中核实：

- `query.ts` 第 219 行：`export async function* query()`
- `query.ts` 第 241 行：`async function* queryLoop()`
- `query.ts` 第 307 行：`while (true)` — Agent Loop 所在
- `bashSecurity.ts`：恰好 **23 个**安全检查器（唯一 ID 枚举，已全部列出）
- `bootstrap/state.ts` 第 31 行：`// DO NOT ADD MORE STATE HERE - BE JUDICIOUS WITH GLOBAL STATE`
- `bootstrap/state.ts` 第 226-233 行：Sticky-on latch（AFK_MODE / FAST_MODE），注释原文提到 `~50-70K token prompt cache`
- `constants/prompts.ts` 第 114-115 行：`SYSTEM_PROMPT_DYNAMIC_BOUNDARY`
- `constants/prompts.ts` 第 258 行："reversibility and blast radius"（原文引用）
- `query.ts` 第 175 行：`isWithheldMaxOutputTokens()` — 错误扣押机制
- `memdir/memdir.ts` 第 189 行：四类型记忆（user / feedback / project / reference）
- `memdir/memdir.ts` 第 34-37 行：MEMORY.md 200 行 + 字节限制
- `coordinator/coordinatorMode.ts` 第 2、13、88-97 行：ASYNC_AGENT_ALLOWED_TOOLS + SyntheticOutputTool

---

## PHILOSOPHY.MD 的 10 个主题

1. **可逆性优先**（reversibility and blast radius）— 源自 `constants/prompts.ts`
2. **Generator 作为核心抽象** — `async function*` + `yield*` 委托
3. **三层权限模型** — 语义拒绝 → 规则匹配 → 询问用户
4. **错误不一定立刻暴露** — `isWithheldMaxOutputTokens` 机制
5. **缓存稳定性是一等公民** — 静态/动态边界 + sticky latch
6. **记忆是索引，不是内容** — MEMORY.md 分离设计
7. **协调者不窥视** — coordinator 只读 SyntheticOutput，不看中间状态
8. **全局状态要克制** — `bootstrap/state.ts` 里那行注释
9. **工具是 Schema + 函数的二元组** — 模型看 schema，运行时执行函数
10. **数字 ID 优于字符串名称** — 23 个安全检查器的数字 ID 设计

---

## 约束与规则

- `claudecode_src/` 已在 `.gitignore` 中，**绝对不能提交到 GitHub**
- README 中**不能出现"泄漏/leaked"等字眼**，用"源码研究"替代
- 免责声明保留在 README 底部
- L2 和 L8 共用 `examples/_model.py`，离线验证时显式传入 `--mock`
- 语言风格：面向初学者，每个示例文件顶部有详细 docstring 说明对应源码位置

---

## 已完成的教学材料

- [MCP 示例](./examples/l10_mcp.py) 配套 [L13 扩展机制](./docs/layers/l13-mcp-hooks-plugins.md)。
- [源码导图](./docs/source-map.md) 和 [P2](./docs/paths/p2-core-loop.md) 分别用 Mermaid 展示请求生命周期和单轮时序。
- [FAQ](./docs/faq.md) 和 [15 层双语文档](./docs/layers/README.md) 覆盖入门问题及源码专题。

## 运行环境

10 个示例都可以离线运行，只需 Python 3.10 及以上版本的标准库，无需 API Key 或第三方依赖。在仓库根目录运行以下命令。

```bash
python examples/l2_agent_loop.py --mock --non-interactive
python examples/l8_streaming.py --mock --non-interactive
```

L2 和 L8 在没有密钥时会自动模拟运行（dry run）。即使已有密钥，`--mock` 也会强制离线，跳过 `.env` 和 `openai` 的加载。去掉 `--non-interactive` 即可自行输入提示词。

如需调用真实模型，运行 `pip install -e ".[live]"` 或 `pip install openai python-dotenv`。在环境变量或本地 `.env` 文件中设置 `DEEPSEEK_API_KEY` 或 `OPENAI_API_KEY`（后者优先）。`python-dotenv` 可选，用于加载 `.env`。仅在需要覆盖所选服务的默认地址时设置 `OPENAI_BASE_URL`，可用 `OPENAI_MODEL` 指定模型。运行时去掉 `--mock`。

## 测试与验证

```bash
python3 -m unittest discover -s tests -v
python3 scripts/smoke_examples.py
python3 scripts/check_docs.py
```
