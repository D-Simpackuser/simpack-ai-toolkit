# SIMPACK MCP 2.1.0

本地只读 stdio 服务，配套 [SIMPACK Skill](../simpack-skill/SKILL.md)。支持 2021x.6、2026.5、2027 的帮助查证、三版对比、静态模型与脚本检查、个人文本检索。需要 Python 3.12+ 和带 FTS5 的标准库 SQLite。运行时不联网，不依赖 SIMPACK SDK，不启动求解器。分发包不含帮助、索引、字幕、笔记或模型。

## 五分钟接入

在解压后的**根目录**操作，保留 `packages` 和 `scripts` 的相对位置。先使用 [public 模板](../simpack-skill/profiles/public.example.json)。复制到仓库外，把 `installations` 中 `2027` 的值改为自己的安装根目录，其下应有 `doc/spckdoc.qch`。JSON 可用正斜杠。也可以保留模板，让启动 MCP 的进程继承 `SIMPACK_2027`。仅在当前终端设置变量并不能保证桌面客户端继承。

```powershell
$python = Read-Host '输入 Python 3.12+ 可执行文件路径'
$profileFile = Read-Host '输入本机配置文件路径'
& $python -B packages/simpack-mcp/run_server.py --config $profileFile --check
$setup = './scripts/t003/install_to_clients.ps1'
& $setup -PythonPath $python -ProfilePath $profileFile
& $setup -PythonPath $python -ProfilePath $profileFile -Apply
```

健康检查中目标版有一项 `fts` 或 `qch` 为 `ready` 即可开始。首次查 QCH 会在进程内建索引，后续查询复用。检查状态仅说明数据源结构可读。若只有其他发行版，请同时更改配置键和请求版本。

[安装脚本](../../scripts/t003/install_to_clients.ps1) 缺省或 `-DryRun` 只预览。`-Apply` 才将 12 份 Skill 文件装到 `$HOME/.agents/skills/simpack-skill`，在 `$HOME/.simpack-mcp/clients` 创建私有片段。相同文件跳过，存在不同内容时整批预检停止。不会直接编辑客户端设置。`-TargetRoot` 可换到可信项目，`-SkillsRoot` 指定 Skill 父目录，`-OutputDirectory` 指定片段位置。

可用 `-SkillOnly`、`-ConfigOnly`、`-Clients Orca,Codex`、`-AsJson`。预览不启动 Python。生成配置时先检查 Python 3.12+、FTS5 和配置解析。未指定解释器时依次尝试 `SIMPACK_PYTHON`、`python`。仅装 Skill 无需解释器。预览和配置可能含本机路径，不要提交或公开。

| 客户端 | 生成文件 | 使用方式 |
|---|---|---|
| [Orca](https://orca.dev/docs/agents/mcp-servers) | `orca.mcp.json` | 在目标主机的 Settings → MCP servers → Add a server → Custom server 粘贴，限定 Agents 与 Workspaces |
| [Codex](https://developers.openai.com/codex/mcp/) | `codex.config.toml` | 将 `[mcp_servers.simpack]` 块合并至 Codex 的 `config.toml`，新会话可点名 `$simpack-skill` |
| [Gemini CLI](https://geminicli.com/docs/tools/mcp-server/) | `gemini.settings.json` | 合并 `mcpServers.simpack` 到 `settings.json`，用 `/mcp` 核对 |
| [Grok 终端](https://docs.grok.com/build/features/mcp-servers) 和 [Agents Window](https://docs.grok.com/build/agents-window/mcp) | `grok.config.toml`、`grok.mcp.json` | 终端用 TOML，窗口用 JSON，按当前界面选择其一。若需专用 Skill 目录，可配合 `-SkillOnly -SkillsRoot` 指向 `.grok/skills` |
| [Antigravity](https://antigravity.google/docs/mcp/) | `antigravity.mcp_config.json` | 通过 Manage MCP Servers 打开生效的 `mcp_config.json`，只合并本服务 |

保留现有条目。Orca 已向当前客户端注入服务时避免重复登记。其他 stdio 客户端可用 `python -B packages/simpack-mcp/run_server.py --config <profile> --client-json` 生成同一启动块。Claude Code 可使用自己的 `.claude/skills` 和 stdio 注册流程。移动分发包或配置后重新生成片段。没有 PowerShell 时可手工复制 Skill 和使用 `--client-json`。

## 常用场景

- **查不到“31 号力元”**　先调用 `simpack_compare_versions`，参数为 `{"code_or_symbol":"FE_031"}`。分开查 `JT_031` 和 `uforce31`，不要拿同号铰或另一工程的子程序填空。
- **换版后输出相差固定倍数**　比较 `12200_72000`，取 2027 列的路径和锚点。再调用 `simpack_get_doc_outline`，参数为 `{"path":"English/SpckRelHtml/2027_relnotes.html#12200_72000","version":"2027"}`。复查全局输出模式、文件单位和实际反馈端口。
- **找自己的课程**　经授权切到 local 后，调用 `simpack_search_personal_kb`，参数为 `{"query":"轮轨","scope":"subtitles","limit":3}`。依据行号、时间码或页码回到原资料核对，不把历史经验当成官方行为。
- **找可复用的本机模型**　调用 `simpack_search_models`，参数为 `{"domain":"Gear","element":"FE_225","complete_only":true,"limit":3}`。先看保存版本、指纹和依赖状态。路径仅可用于授权的个人会话。

## 配置和权限

未传 `--config` 时读取 `SIMPACK_PROFILE`，均无值则以 public 零挂载启动。配置由操作者维护，目录相对于配置文件或为本机绝对路径。环境占位符需占满整个值且以 `SIMPACK_` 开头，未设置不挂载。拒绝重复字段、未知键、盘根、父目录回退、网络路径和链接。仅使用可信、已结束写入的数据库快照。服务不合并 WAL，不调用外部转换器。

| 字段 | 作用 |
|---|---|
| `mode` | 必填 `public` 或 `local`。public 仅使用配置的官方帮助，拒绝个人访问 |
| `installations` / `qch` | 从三个发行版键映射到安装根或 QCH 文件，显式 QCH 优先。只挂载自己获授权的版本 |
| `fts` | 可选，版本化只读 SQLite FTS5。支持关联 `docs_fts` 与 `docs` 的索引，以及单表含 `version, path, title, body` 的快照。不要混入个人数据 |
| `cache_root` | 仅 local。自动定位 `doclib_index/simpack_doc_fts.sqlite` 和下述固定文本目录，显式 `fts` 优先 |
| `legacy_fts` | 仅 local。若设置，2021x.6 优先使用该旧快照，限定 `namespace=vendor`。三版共用 FTS 时留空 |
| `allowed_roots` | 仅 local。允许静态检查的模型与脚本目录数组，相对文件名必须唯一 |
| `tutorial_roots` | 仅 local。供逐行教程搜索的目录数组，也参与个人索引默认发现 |
| `personal_roots` | 仅 local。可选的分类目录映射，**替换**个人索引默认发现。空对象关闭个人索引，不改变 `tutorial_roots` 给旧工具的权限 |

[local 模板](../simpack-skill/profiles/local.template.json) 为两版安装根、旧版 QCH、缓存根、旧索引、模型目录、教程、博客及字幕提供环境占位符。为了只开放一小部分资料，可在仓库外建立独立配置，例如下面只开放个人索引中的博客和字幕。

```json
{
  "mode": "local",
  "personal_roots": {
    "blog": ["${SIMPACK_BLOG}"],
    "subtitles": ["${SIMPACK_SUBTITLES}"]
  }
}
```

### 个人索引

默认只在 `cache_root` 下识别 `lightweight_corpus`、`extracted_docs`、`ONENOTE_PERSONAL`、`blog`、`subtitles`，兼容 `lightweight_corpus` 中的嵌套 OneNote 和提取文档。另识别已授权的 `tutorial_roots`。不自动遍历缓存根、收件箱或构建缓存。`scope` 和 `personal_roots` 的标准分类为 `lightweight_corpus`、`extracted_docs`、`onenote`、`blog`、`subtitles`、`tutorials`。`all` 仅用于查询，优先给出各命中类别的首项，再按相关度补齐。教程目录与其他分类重合时，文件只索引一次，也可用 `tutorials` 找到。明确授权的目录可放在缓存外。

- 支持 TXT、MD、Markdown、RST、TeX、CSV、TSV、JSONL 文本、SRT、VTT、ASS 和 SSA。使用 UTF-8、带 BOM 的 UTF-16 或 GB18030。OneNote 需先导出文本。请先提取 PDF、Office 等二进制资料的文本。服务不读原视频、笔记数据库、外部链接或模型依赖。
- 发现 `extracted_docs/chunks.jsonl` 时优先读个人 `text` 字段并保留可用的页、幻灯片、段落或行区间，跳过对应的历史 Markdown 分片。通用 JSONL 可用 `text` 或 `content`。双语表优先读取 `zh_text`、`en_text` 和可用时间码，跳过同时含 `relative_source` 和 `status` 的处理台账。每条结果提供挂载序号、相对名、行、可用时间码、定位信息和最多 180 字符片段。
- 首次按范围在内存建立 FTS5，英文词前缀 AND，汉字按连续字符短语匹配。切换范围只补建缺少的语料。每次复核目录清单和命中文件身份，清单变化时重建。重启释放缓存。`cache_hit` 表示本次无需补建。并发修改资料时应改用稳定快照并重启。
- 上限为 20,000 个目录项、96 MiB 输入、400,000 行、每行 4,096 字符。普通单文件 4 MiB，指定的提取文本块文件 16 MiB。`partial`、`skipped`、`unavailable_roots` 表示覆盖限制。相同内容只展示一次。省略可疑路径、凭据行和过长行，不能据此保证授权语料已脱敏。

### 本机模型目录

v2.1 保留前九项工具的声明和默认值。第十项读取操作者预建的独立 SQLite 快照，不扫描磁盘。仅 local 使用 `cache_root` 下的 `model_catalog/simpack_models_catalog.sqlite`。仅返回落在 `allowed_roots` 内、路径通过普通文件检查且长度和修改时间仍与快照相符的精选模型。授权目录也会对文件检查工具开放。服务只读索引及所选模型的文件元数据，不打开模型、脚本或依赖文件的内容。

可省略关键词单独按领域、元素或保存版本筛选。领域支持完整分类和单个英文分项。元素匹配精确编号或标签，区分 CT 约束与 CTN 连接。版本可传原始头码或如 `2021x` 的系列名。多个条件取交集。响应只包含路径、版本、领域、元素、静态依赖状态与教学篇号。路径可能包含个人信息，请确认所用客户端获准接收。

public 在探测文件系统前返回 `disabled`。缺挂载、未授权目录、快照不可用时返回 `unavailable`。可查询范围内没有匹配项时返回 `not_found`。三者均为空列表。更新资产后重建目录。静态在位检查无法证明可加载、可求解或许可证有效。

## 十项工具

| 工具 | 输出和限制 |
|---|---|
| `simpack_health_check()` | 分版本的安装根、QCH、FTS 就绪状态和授权根数量。不检查许可证 |
| `simpack_search_docs(query, version="2027", domain=null, limit=10)` | 同版短标题、相对页名、可用哈希和最多 200 字符检索片段。可按 D01–D10 或模块过滤 |
| `simpack_lookup_element(code_or_name, version="2027")` | 按 FE、JT、CT 族与编号或英文名定位候选，优先编号主页 |
| `simpack_search_tutorials(query, limit=10)` | local 教程逐行检索，最多 10,000 个目录项、64 MiB 输入、单文件 4 MiB |
| `simpack_inspect_spck(path)` | local 模型格式线索和对象拥有者清单，含引用用户子程序的对象 |
| `simpack_inspect_sjs(path)` | local 脚本的具名函数、静态调用候选、首行与出现次数，不执行 |
| `simpack_compare_versions(code_or_symbol, from_version="2021x.6", to_version="2027")` | 总是并排三版，支持 FE、JT、CT、RE、API、发布说明编号及短词。每版最多 16 项，不显示正文。端点比较页集合及同路径哈希，另附迁移提示 |
| `simpack_get_doc_outline(path, version="2027")` | 精确相对 HTML 页名，可附锚点。返回短标题、面包屑、最多 64 个分级标题、128 个锚点与元数据。无 HTML 时仅列可查的结构或元数据，PDF 不读载荷 |
| `simpack_search_personal_kb(query, scope="all", limit=10)` | 仅 local 的内存 FTS5 检索。public 在探测任何个人目录前返回 `personal_kb_disabled` |
| `simpack_search_models(query=null, domain=null, element=null, version=null, complete_only=true, limit=10)` | 只查本机授权的精选入口。关闭完整性过滤也不会打开未精选的目录 |

`unavailable` 表示缺可读来源，`not_found` 表示已查范围无匹配，`text_candidate` 只是候选。比较 API 时可用 `Model.createBody`、`Page::addChart()`，同名属性可用 `Force.user.file` 缩小范围。只查直接声明，弃用标记来自可读的声明分组和模块列表，未标记仍应核对原页。`CURATED_CHECK` 是独立迁移提示，须到同版帮助验证。页哈希变化不能直接证明参数或行为变化。精确页名可带旧库的 `vendor/` 前缀。只有页哈希一致时才将索引信息与 QCH 结构合并。大纲没有正文、摘要或任意链接。输入错误或执行失败请检查 `isError` 和固定错误码。

查询为 1–16 个词、最多 160 字符，`limit` 为 1–50 的整数。模型与脚本单文件限 8 MiB，每类最多列 200 个对象。`partial` 或 `truncated` 时不要据缺失项下结论。原始资料只读仍可能把片段、文件名和对象名传给 AI 客户端。仅在允许接收该数据的客户端、工作区和会话使用 local。

## 验证与安装

从分发包根运行 `python -B -m pytest packages/simpack-mcp/tests -q -p no:cacheprovider`，需要 pytest。合成样本无需真实安装。也可在独立环境 `python -m pip install ./packages/simpack-mcp` 后使用 `simpack-mcp --config <profile>`。协议支持 2025-11-25、2025-06-18、2025-03-26 和 2024-11-05。正常服务使用 UTF-8 单行 JSON-RPC，关闭标准输入退出。`--check` 与 `--client-json` 是一次性选项，不能带入客户端常驻启动命令。
