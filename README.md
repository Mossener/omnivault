# OmniVault

面向 **人类与 AI Agent** 的本地知识与每日搜索整合引擎（零第三方依赖，内置原生 **MCP Server**）。

## 核心理念

我们越来越多地用 AI Agent 替代传统搜索引擎，但 Agent 查到的高价值结论往往散落在对话记录里。`OmniVault` 把：
1. 你本地的 Markdown / 代码 / 笔记
2. 每天随手记录的搜索摘录
3. **AI Agent 联网/本地调研后回写沉淀的结论**

统一收进本地 SQLite FTS5 知识库，**人类通过极简 Web 面板秒搜，Agent 通过原生 MCP 工具直接检索与回写**。

## 快速开始

### 启动本地 Web 面板
双击 `start.bat`，或运行：
```bash
PYTHONPATH=src python -m omnivault
```

### 接入任意 AI Agent（MCP Server）
在你的 MCP 客户端配置中添加：
```json
{
  "mcpServers": {
    "omnivault": {
      "command": "python",
      "args": ["-m", "omnivault", "mcp"],
      "env": { "PYTHONPATH": "E:/星辰虽小/omnivault/src" }
    }
  }
}
```
暴露的 MCP 工具：
- `search_vault`：检索本地文档与过往 Agent 沉淀
- `save_agent_finding`：将 Agent 搜到的高价值结论回写到本地知识库
- `get_daily_digest`：读取今日人类与 Agent 的检索与知识摘要

## License

MIT
