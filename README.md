# SIMPACK AI Toolkit (`simpack-skill` + `simpack-mcp` v2.1.0)

一套**纯本地、严格只读、零第三方运行时依赖**的 SIMPACK 多体动力学 AI 技能与 MCP 服务包，适用于 **Codex、Claude Code、Antigravity、Gemini CLI、Grok 与 Orca**。

> **隐私与合规边界**：本仓库及发行压缩包仅包含开源代码、结构化工程诊断卡片与配置模板，**不包含任何 SIMPACK 商业帮助文档、模型原件、课程材料或个人数据**。使用者仅在自己合法授权的本机环境挂载本地帮助或文档目录。

---

## 包含内容

| 模块 | 路径 | 作用 |
|---|---|---|
| **SIMPACK Skill（专家工作流与记忆卡）** | `packages/simpack-skill/SKILL.md` 及 `references/01`–`09` | 9 张结构化多体动力学排障/建模/跨版迁移参考卡（拓扑、力元、FBI、求解排障、SJS/Node.js、CSE/FMU/UR、轮轨与传动、2021x→2027 迁移清单、报错诊断树），**无需安装 SIMPACK 即可直接给 AI 使用** |
| **SIMPACK MCP v2.1.0（10 个只读工具）** | `packages/simpack-mcp/` | 纯 Python 3.12+ 标准库实现的 stdio MCP 服务，支持查官方 QCH/FTS5 帮助、按编号查元件、三版对比（`2021x.6` / `2026.5` / `2027`）、帮助页大纲提取、静态解析 `.spck` / `.sjs` 及可选的本机个人笔记/模型索引 |
| **多客户端一键安装器** | `scripts/t003/install_to_clients.ps1` | 自动安装 Skill 并为 Codex / Orca / Antigravity / Gemini CLI / Grok 生成标准配置片段（默认仅预览，`-Apply` 才写入，不直接覆盖原配置） |
| **Codex 专属上手与测试指南** | [`CODEX_QUICKSTART_AND_TEST.md`](CODEX_QUICKSTART_AND_TEST.md) | 面向外部用户的 Codex 从零安装、配置与三档验收实测步骤 |

---

## 5 分钟快速上手（以 Codex 为例）

详细步骤（含无 SIMPACK 离线自测、接本机帮助实测、验收提示词与排障）请直接查看：
👉 **[CODEX_QUICKSTART_AND_TEST.md](CODEX_QUICKSTART_AND_TEST.md)**

```powershell
# 1. 无 SIMPACK 也可先跑通全套自动化测试（需 Python 3.12+ 与 pytest）
python -B -m pytest packages/simpack-mcp/tests -q -p no:cacheprovider

# 2. 复制公开配置模板到仓库外并填入你本机的 SIMPACK 安装目录
Copy-Item packages/simpack-skill/profiles/public.example.json ..\my_simpack_public.json
# 编辑 ..\my_simpack_public.json，将 "${SIMPACK_2027}" 改为你的 SIMPACK 安装路径（其下应有 doc/spckdoc.qch）

# 3. 验证本机帮助可读
python -B packages/simpack-mcp/run_server.py --config ..\my_simpack_public.json --check

# 4. 安装 Skill 并生成 Codex 配置片段
./scripts/t003/install_to_clients.ps1 -PythonPath python -ProfilePath ..\my_simpack_public.json -Clients Codex -Apply
```

最后将生成在 `$HOME/.simpack-mcp/clients/codex.config.toml` 中的 `[mcp_servers.simpack]` 段落合并到你的 `~/.codex/config.toml`，重启 Codex 后即可在对话中用 `$simpack-skill` 和 10 个只读 MCP 工具。

---

## 配套公开教程书与离线网站

如果你需要系统学习 SIMPACK 建模、求解、柔性体、轮轨、脚本与联合仿真，配套公开的双卷 52 篇工程实战全书（含离线网页、全文搜索、191 页 PDF 与 72 页联合仿真 PDF）位于：
- 在线阅读（GitHub Pages）：`https://d-simpackuser.github.io/simpack-tutorials/`
- 离线打包版：`simpack_full_blog_and_portal_shareable_v2.zip`（解压后双击 `index.html` 即可离线浏览与全文搜索）

## License

MIT License — 详见 [LICENSE](LICENSE)。
