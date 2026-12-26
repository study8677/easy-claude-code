# Claude Code 教程 FAQ

[English](./faq.en.md) | 中文

## 1. 我不懂 TypeScript，能读这个仓库吗？

可以。先跑 `examples/` 建立直觉，再看 `docs/layers/`，然后用 `docs/source-map.md` 和 `docs/source-navigation.md` 把直觉接到源码上。目标不是一上来读懂所有语法，而是先知道每个模块在解决什么问题。

## 2. 我没有 API Key，哪些内容还能学？

10 个示例都可以离线运行，只需 Python 3.10 及以上版本的标准库，无需 API Key 或第三方依赖。在仓库根目录运行以下命令。

```bash
python examples/l2_agent_loop.py --mock --non-interactive
python examples/l8_streaming.py --mock --non-interactive
```

L2 和 L8 在没有密钥时会自动模拟运行（dry run）。即使已有密钥，`--mock` 也会强制离线，跳过 `.env` 和 `openai` 的加载。去掉 `--non-interactive` 即可自行输入提示词。

如需在线运行，先执行 `pip install -e ".[live]"`，在环境变量或可选的 `.env`（由 `python-dotenv` 加载）中设置 `DEEPSEEK_API_KEY` 或 `OPENAI_API_KEY`，然后去掉 `--mock`。可用 `OPENAI_BASE_URL` 指定兼容服务地址。

## 3. 为什么不直接把源码按文件顺序讲完？

因为 Claude Code 不是按目录结构设计给读者看的。更有效的方式是按“问题 -> 调用链 -> 设计决策”来读。

## 4. 先看 QueryEngine，还是先看 query.ts？

初学者先看 `query.ts`，先理解 loop。进阶读者再去 `QueryEngine.ts`，理解系统 Prompt、skills、plugins、slash commands 如何在进入 loop 前被组装。最稳的顺序仍然是：example -> layer -> source map -> 源码导航。

## 5. 10 个示例和 15 层文档怎样对应？

示例 `l1` 到 `l9` 与同编号的文档对应。L10–L15 按源码专题组织。第 10 个示例 [`l10_mcp.py`](../examples/l10_mcp.py) 对应 [L13 扩展机制](./layers/l13-mcp-hooks-plugins.md)，L10 文档讲的是 QueryEngine。

## 6. 这个仓库的最佳阅读方式是什么？

优先从 [学习路径页](./paths/README.md) 开始，按 `P1 -> P2 -> P3 -> P4` 走。每到一个阶段，再去跑 example、读对应 layer 文档、看 [源码导图](./source-map.md)、搜索关键符号。不要先把源码从头翻到尾。如果你容易在源码里迷路，直接配合 [源码导航手册](./source-navigation.md) 一起看。

## 7. 想把“看懂”变成“真的会分析”，应该做什么？

去做 [学习练习册](./exercises.md)。它要求你写出搜索过的符号、看过的文件和自己的结论，这比只看文档更能暴露理解漏洞。
