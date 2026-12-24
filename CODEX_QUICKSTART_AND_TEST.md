# 在别人的 Codex 上安装、配置与测试 SIMPACK Skill & MCP（完整操作手册）

本指南面向**拿到公开压缩包（`simpack-shareable-v2.1.0.zip`）或克隆 GitHub 仓库的外部用户**，详细说明如何在自己的电脑上把 `simpack-skill` 与 `simpack-mcp`（v2.1.0）接入 **Codex**，并按 3 个梯度完成测试验收。

> **安全说明**：本工具包 **100% 本地只读运行**，不联网、不调用求解器、不修改模型或软件安装目录；`public` 模式下只会读取你在配置文件中明确指定的本地 SIMPACK 帮助文件（`spckdoc.qch`）。

---

## 一、准备工作（1 分钟）

1. 获取工具包（二选一）：
   - **从压缩包**：将 `simpack-shareable-v2.1.0.zip` 解压到一个**长期固定、不含中文乱码**的目录，例如：
     `D:\Tools\simpack-ai-toolkit\`
   - **从 GitHub 克隆**：
     ```powershell
     git clone https://github.com/D-Simpackuser/simpack-ai-toolkit.git D:\Tools\simpack-ai-toolkit
     ```
2. 进入该目录，确认能看到以下结构：
   - `packages\simpack-skill\SKILL.md`（及 `references\01`–`09`）
   - `packages\simpack-mcp\run_server.py`
   - `scripts\t003\install_to_clients.ps1`
3. 环境要求：
   - **仅用 Skill（专家诊断记忆）**：**无需 Python，也无需安装 SIMPACK**；
   - **启用 MCP 工具（查本机官方帮助、三版对比等）**：需要 **Python 3.12 或更高版本**（自带标准库 SQLite FTS5，**不需要 `pip install` 任何第三方运行时依赖**）。
   > Windows 注意：请确认 `python --version` 返回真实 Python 3.12+ 路径（如 `C:\Python312\python.exe` 或 Conda/venv 路径），不要使用微软商店的空占位 `WindowsApps\python.exe`。

---

## 二、测试档位 1：零门槛仅装 Skill（无需 Python / 无需 SIMPACK）

如果你想立刻体验 9 张 SIMPACK 专家排障/建模/换版参考卡：

### 1. 安装 Skill 到 Codex
在工具包根目录打开 PowerShell 运行（或直接手动复制文件夹）：
```powershell
# 方式 A：使用自带脚本仅装 Skill（无需 Python）
./scripts/t003/install_to_clients.ps1 -SkillOnly -Apply

# 方式 B：手动复制（Windows / macOS / Linux 通用）
# 把 packages/simpack-skill 整个文件夹复制到 ~/.agents/skills/simpack-skill
```

### 2. 在 Codex 中测试 Skill
重启 Codex（或新开一个会话），发送下面这条测试问题：

```text
请使用 $simpack-skill 帮我做只读排查：
我把一个 SIMPACK 模型从 2021x.6 升级到 2027 后，发现某个旋转角度输出结果大约相差 57.3 倍；另外有人让我查“31 号力元（FE_031）”，但在模型里没找到。请告诉我应按什么顺序定位和核对，不要编造不存在的元件。
```

### 3. 验收标准
- Codex 自动加载 `simpack-skill` 及其 `references/08_version_migration_2021x_to_2027.md`、`09_common_errors_and_diagnostics.md`；
- 明确指出 57.3 倍（`180/π`）首先核对 2027 发布说明 `12200_72000`（SI-base 单位制与弧度输出变化）以及全局输出模式；
- 明确指出 `FE_031` 在官方标准力元中无主页，**严禁把 `JT_031`（铰）或工程自定义 `uforce31` 混为一谈**；
- 给出分步骤的可证伪单变量检查顺序。

---

## 三、测试档位 2：离线自动化测试 MCP 服务（无需安装 SIMPACK）

如果你想先确认本机 Python 与 MCP 引擎本身完全正常（即使这台电脑还没装 SIMPACK）：

```powershell
# 在工具包根目录运行（需已安装 pytest；若无 pytest 可先 pip install pytest）
python -B -m pytest packages/simpack-mcp/tests -q -p no:cacheprovider
```

**验收标准**：所有单元测试全部 `passed`（覆盖 stdio JSON-RPC 协议、QCH/FTS5 检索、三版对比、大纲抽取、安全路径沙箱、`public` 模式权限隔离等）。

---

## 四、测试档位 3：接入本机 SIMPACK 帮助到 Codex（完整实战体验）

如果你电脑上安装了任意版本的 SIMPACK（如 `2027`、`2026.5` 或 `2021x.6`），按以下 4 步即可让 Codex 直接精准检索官方帮助库：

### 第 1 步：创建你自己的公开模式配置文件
在工具包**外部**新建一个配置文件（例如 `D:\Tools\my_simpack_public.json`），复制下面内容并把路径改为你电脑上真实的 SIMPACK 安装根目录（该目录下应存在 `doc\spckdoc.qch`）：

```json
{
  "mode": "public",
  "installations": {
    "2027": "C:/Program Files/Simpack-2027"
  }
}
```
> 提示：
> - 如果你装的是 `2026.5`，把 `"2027"` 改成 `"2026.5"` 并填对应路径；
> - 如果同时装了多个版本，可以并列写多行（例如同时配置 `"2026.5"` 和 `"2027"`），即可体验跨版本自动对比；
> - JSON 中请使用正斜杠 `/`（或双反斜杠 `\\`）。

### 第 2 步：运行健康检查（确认帮助库可读）
在工具包根目录执行：
```powershell
python -B packages/simpack-mcp/run_server.py --config D:\Tools\my_simpack_public.json --check
```
看到目标版本下 `"qch": "ready"` 即表示通道打通！（首次查询 QCH 时会在内存中建索引，耗时几秒，后续查询毫秒级响应。）

### 第 3 步：安装 Skill 并生成 Codex 配置片段
```powershell
# 先预览（不写入任何文件）
./scripts/t003/install_to_clients.ps1 -PythonPath "C:\Path\To\python.exe" -ProfilePath "D:\Tools\my_simpack_public.json" -Clients Codex -DryRun

# 确认无误后写入 Skill 并生成片段
./scripts/t003/install_to_clients.ps1 -PythonPath "C:\Path\To\python.exe" -ProfilePath "D:\Tools\my_simpack_public.json" -Clients Codex -Apply
```
打开生成的 `$HOME\.simpack-mcp\clients\codex.config.toml`，会看到类似下面一段配置：
```toml
[mcp_servers.simpack]
command = "C:/Path/To/python.exe"
args = [
  "-B",
  "D:/Tools/simpack-ai-toolkit/packages/simpack-mcp/run_server.py",
  "--config",
  "D:/Tools/my_simpack_public.json",
]
```
把这几行**追加**到你自己的 Codex 配置文件 `~/.codex/config.toml`（Windows 通常在 `C:\Users\<你的用户名>\.codex\config.toml`）末尾，**不要删掉你原有的其他配置**。保存后重启 Codex。

> **重要提醒**：`--check` 和 `--client-json` 是一次性调试参数，**切勿**放进 `config.toml` 的 `args` 里！

### 第 4 步：在 Codex 新会话里跑 3 条端到端验收测试

#### 验收题 A：服务连通性自检
```text
请先调用 simpack_health_check 检查 SIMPACK MCP 当前模式和可用版本。
```
**预期结果**：返回 `mode: "public"`、`read_only: true`，且你配置的版本显示 `qch: "ready"`。

#### 验收题 B：元件编号查证 + 防幻觉测试
```text
请用 $simpack-skill 结合 MCP 工具核对 2027 版的 JT_007、FE_031 和 JT_031，写出实际查到的元件族、版本与帮助页相对路径。
```
**预期结果**：
- 真实调用 `simpack_lookup_element` / `simpack_compare_versions`；
- 准确识别 `JT_007` 为轨道铰（Rail-Track Joint）、`JT_031` 为对应铰类型，并明确报告 `FE_031` 无对应力元主页，绝不混淆。

#### 验收题 C：帮助大纲与跨版本变更核对
```text
请用 MCP 比较 12200_72000，并调用 simpack_get_doc_outline 查看 2027 版该发布说明页的标题和大纲结构。
```
**预期结果**：成功返回精确的相对页名、面包屑和标题层级，且不泄露整页版权正文。

---

## 五、附：本地阅读与预览《SIMPACK 双卷工程实战教程》

如果你同时拿到了离线教程包 `simpack_full_blog_and_portal_shareable_v2.zip`（含卷一 36 篇 + 卷二 16 篇联合仿真 + 两本 PDF 电子书）：

1. **最简单（双击即看，完全断网）**：
   - 完整解压到独立目录，双击根目录的 `index.html`；
   - 按 `/` 键呼出全站跨卷搜索，输入 `FE_113`、`H142` 或 `V140` 即可瞬时跳转。
2. **本机局域网/本地 HTTP 服务预览（适合手机/平板同局域网查阅或测试 Pages 路径效果）**：
   ```powershell
   cd D:\Tools\simpack_portal_unpacked
   python -m http.server 8088 --bind 127.0.0.1
   ```
   然后在浏览器打开 `http://127.0.0.1:8088/` 即可。

---

## 六、常见排障（FAQ）

1. **Codex 里看不到 `simpack` MCP 工具？**
   - 检查 `~/.codex/config.toml` 中 `[mcp_servers.simpack]` 的 `command` 是否指向真实的 Python 3.12+（不是 `WindowsApps\python.exe`）；
   - 检查 `args` 中路径是否移动过，移动后重新运行一次 `install_to_clients.ps1`；
   - 确认已完全重启 Codex 会话。
2. **`simpack_search_personal_kb` 或 `simpack_search_models` 提示 disabled？**
   - 这是正常的！`public` 模式默认关闭所有个人私密目录访问，只查官方帮助。如果你希望接入**你自己本机**的笔记/模型目录，请参考 `packages/simpack-mcp/README.md` 中的 `local` 模式说明，在仓库外另建私有配置文件，切勿分享给他人。
3. **只有旧版 `2021x.6` 怎么办？**
   - 在 `my_simpack_public.json` 的 `"installations"` 里把键改为 `"2021x.6"` 并指向对应目录，对话中显式指定查询 `2021x.6` 即可。
