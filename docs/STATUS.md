# LiMo 项目状态

> 快照，不是规则。数据采集于 2026-12-11。
> 版本: 0.5.43
> 设计决策见 [CLAUDE.md](../CLAUDE.md)，分层见 [architecture.md](architecture.md)，
> 进度见 [roadmap.md](roadmap.md)。本文件只放可数的数字与目录，不抄设计说明。

## 规模

| 指标 | 数量 | 口径 |
|---|---:|---|
| 后端 Python 文件 | 174 | `backend/app/**/*.py`，不含 `__pycache__`；adapters 10 / agent 8 / core 39 / engines 23 / generation 22 / llm 4 / routers 22 / services 34 / storage 5 / utils 6 / downloaders 1 |
| 后端测试文件 | 155 | `backend/tests/test_*.py`，另有共享 `conftest.py` |
| 前端 TS/TSX 文件 | 328 | 业务 198 / 测试 129 / `setup.ts` 1；CSS 另计 7 |
| 文档 | 27 | `docs/*.md` |
| 后端 app 行数 | 52,712 | `wc -l` 累加 |
| 后端测试行数 | 43,622 | 同上 |
| 前端业务行数 | 39,484 | `src/**/*.ts(x)`，排除测试与 `setup.ts` |
| 前端测试行数 | 23,092 | `src/**/*.test.*` |
| 前端 CSS 行数 | 3,122 | `src/**/*.css` |

## 能力面

| 项 | 数量 | 说明 |
|---|---:|---|
| API 端点 | 127 | 122 个 router 端点 + 5 个 app 级 HTTP 端点；口径是 `@router.*` 与 `@app.get/post/...` 的装饰器计数，不含中间件与启动/关闭钩子 |
| 适配器 | 6 | Video / Arxiv / Document / Image / Webpage / Text；注册顺序即优先级，清单见 [adapters/__init__.py](../backend/app/adapters/__init__.py) |
| 引擎类别 | 5 | ASR / OCR / Doc / Embedding / Rerank；内置与插件清单见 [engines.md](engines.md) |
| 插件族 | 3 | EnginePlugin / EmbeddingPlugin / RerankPlugin；契约见 [plugins.md](plugins.md) |
| Agent 工具 | 5 | search_docs / lookup_doc / list_docs / search_web / fetch_url |

## 测试

- 后端测试文件 155，前端测试文件 129。
- 用例数与耗时随代码变化，不写死在这里；跑 `bash scripts/check-all` 看当次输出。
- 分层命令与各层覆盖范围见 [CLAUDE.md](../CLAUDE.md) 的「常用命令」。

## 数据目录

默认 `~/.limo`，可在 `config.yaml` 里改。凭据不在这个目录，走 DPAPI 密钥库
`%LOCALAPPDATA%\LiMo\secrets.bin`。

```text
{data_dir}/
├── index.json                  # v3 索引，缓存不是真相源
├── config.yaml / config.yaml.bak
├── search.db                   # SQLite FTS5 全文索引
├── jobs.db                     # 后台任务队列
├── files/{hash12}/{filename}   # 原始文件按内容哈希存
├── conversations/{prefix}/{id}.json
├── plugins/                    # 进程外插件
└── {title}-{6位hex}/           # 一文档一目录
    ├── transcript.md
    ├── notes/v{N}.md
    ├── polished/{mode}/v{N}.md
    ├── process/{mode}.md
    └── assets/
```
