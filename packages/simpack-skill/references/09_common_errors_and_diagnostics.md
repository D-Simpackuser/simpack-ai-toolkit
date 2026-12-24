# 09　高频报错与诊断树

下列中英文短词用于归类和检索，是症状线索。引用报错时保留用户日志里的实际拼写、对象名、行号、时间和版本，不把这些短词伪装成官方错误码或逐字日志。

## 先沿首错分支

```text
是否已经读入模型
├─ 否 → A 检查版本、依赖、许可、脚本宿主和动态库
└─ 是 → 是否通过初始装配与平衡
         ├─ 否 → B 区分位置残差、速度一致性、力平衡和接触激活
         └─ 是 → 是否到达预定终点
                  ├─ 否 → C 对齐拒步、异常量和最近事件
                  │        首个异常在交换或回调边界 → D
                  └─ 是 → E 核对通道、单位、采样、滤波和物理验收
换版后才出现 → 在对应分支并行检查 F，先复现旧设置
工具本身报错 → 先查 G，不把取证失败算作仿真失败
```

取最早的有区分度信息。若只有最后一行退出状态，先找前一条具体失败。工具调用中的 `v` 是已确认的发行版，`p` 是同版搜索结果的相对页名。示例中的源版和目标版要按实际工况替换，版本未明时保留条件判断。local 文件检查只针对已授权的 `.spck` 和 `.sjs`。服务不会自动上传、执行或解析求解日志、DLL、FBI 及 SBR。

## 高频症状 → 最小判据 → 查证工具

| 分支与症状 | 依次判断 | 查证动作 |
|---|---|---|
| A1　找不到文件、对象或 Marker，`not found` | 第一个缺失对象是顶层文件还是子结构依赖。核对相对路径基准、实例作用域、大小写及最近重命名。若仅图形缺失，先看动力学对象是否仍可解析 | `simpack_inspect_spck(path)` 定位拥有者，`simpack_search_docs("Substructure ID", v, "D01", 3)`，见 [01](01_topology_and_markers.md) |
| A2　许可或模块不可用，`license` | 先确认实际启动的产品、版本、模块与首条授权信息。区分安装缺失、席位占用与配置问题。只记录必要状态，隐藏服务器和账号 | `simpack_health_check()` 只探测文档，`simpack_search_docs("Licensing", v, null, 3)`。许可状态需管理端或启动日志证据 |
| A3　脚本对象未定义、`TypeError`、`not a function` | 接收者为空 → 查实例选择。接收者存在 → 查对象类型、重载、宿主和插件。只在批处理失败 → 查工作目录与退出码 | `simpack_inspect_sjs(path)`，`simpack_compare_versions("Model.createBody", "2021x.6", v)`。改用实际类和成员，见 [05](05_qtscript_sjs_patterns.md) |
| A4　库未加载、符号找不到，`unresolved symbol` | 区分编译、链接、装载和首次调用。核对位数、运行依赖、导出名、Named 或 Classic、本次实际 DLL 身份。编号 31 先隔离三套工程 | `simpack_inspect_spck(path)`，`simpack_search_docs("User Routines", v, "D10", 3)`，`simpack_compare_versions("uforce31", "2026.5", v)` |
| B1　奇异、冗余或过约束，`singular`、`redundant` | 仅特殊姿态失败 → 查死点与轴向。全程失败 → 查重复闭环或驱动。若是质量矩阵奇异，再查零质量、惯量和未连接坐标 | `simpack_lookup_element("CT_001", v)` 仅适用于该约束，另查实际铰号、`Kinematic Tree`，对照 [01](01_topology_and_markers.md) |
| B2　初始条件不一致、静平衡不收敛，`equilibrium` | 位置残差大 → 对齐两端。位置闭合但初速冲突 → 查驱动。几何可行但受力不平衡 → 查预载、重力、无约束运动与接触穿透 | `simpack_search_docs("Equilibrium", v, "D07", 3)`，`simpack_get_doc_outline(p, v)`，见 [04](04_solvers_and_debugging.md) |
| B3　接口节点缺失、挠度或模态异常 | 源节点集 → 保留自由度 → 导入映射 → 连接边界 → 截断频带。先看质量与静柔度，再看高频 | `simpack_search_docs("FBI File Info", v, "D04", 3)`，`simpack_compare_versions("FBI", "2026.5", v)`，见 [03](03_flexible_bodies_fbi.md) |
| C1　步长降到底、拒步激增，`step size` | 先确定内部步是否真的变小。对齐首次切换、摩擦反向、输入折点和交换时刻。若输出稀疏，不能断言力峰在先 | `simpack_search_docs("Step Size Monitor", v, "D07", 3)`，结合实际力元的 `simpack_lookup_element`，见 [02](02_elements_and_forces.md) |
| C2　非有限量、`NaN`、`Inf` | 取首个坏值前的最后有限值，逐层追踪除数、开方、查表边界、插值、单位和用户回调初始化。先后不明时保留多个候选 | `simpack_search_docs("Interpolation", v, null, 3)`，按对象回查模型与接口。不要用截断异常值代替查因 |
| C3　轮轨丢接触或齿轮换侧冲击 | 对齐里程或齿相。先排除接触点改号、左右错配与间隙定义，再看法向、预载和动态载荷 | `simpack_compare_versions("RE_078", "2021x.6", v)` 取同版列，或按实际齿轮编号查 `simpack_search_docs("Gear Pair", v, "D06", 3)`，见 [07](07_rail_and_drivetrain.md) |
| D1　CSE 超时、FMU 初始化失败 | 是否完成握手。若没有，查作业引用、版本、实例和变量。若交换后才失败，查输入因果性、首个时间戳、通信步和回滚 | `simpack_search_docs("CSE", v, "D10", 3)` 或 `FMI Import`、`FMU Export`，见 [06](06_cosim_cse_fmu_and_ur.md) |
| D2　联算漂移、能量持续增加 | 先做单向信号核对。差固定倍数查缩放，差一拍查保持顺序，闭环才发散查直接馈通、重复状态更新与功率残差 | `simpack_get_doc_outline(p, v)` 复核接口章节，双方调用记录与端口时间表才可确认运行行为 |
| E1　结果为空、截短或峰值错位 | 是否达到终点 → 是否读对结果版本和通道 → 对齐采样间隔、频带、窗、单位与参考系。非均匀采样先停止直接 FFT 对比 | `simpack_search_docs("SBR", v, "D08", 3)`、`Spectrum`，再查 [04](04_solvers_and_debugging.md) |
| F1　换版后差约 57.3 倍或百万倍 | 先查同一物理输出编号。角度与压力分别做非零样本量纲检查，再看重复换算、控制增益和是否切到 legacy | `simpack_compare_versions("12200_72000", "2026.5", "2027")`，按 [08](08_version_migration_2021x_to_2027.md) 查发布说明 |
| F2　旧笔记里的 31 号找不到 | 查类别与对话框标题。分别比较 `FE_031`、`JT_031` 和 `uforce31`。证据不足时停止参数映射 | `simpack_compare_versions` 逐个调用。local 可用 `simpack_search_personal_kb("uforce31", "onenote", 3)` 找线索，不能用历史参数填空 |

## G　取证工具自身的异常

| 回包或状态 | 可以做的下一步 |
|---|---|
| `no_help_for_version`、`qch_unavailable`、`version_not_indexed` | 先读同版健康状态。检查挂载和快照是否完整关闭。确认是否已回退到同版另一来源，不允许跨版本静默补齐 |
| `doc_page_not_found`、`invalid_doc_path` | 从搜索结果复制精确相对页名，保留大小写。移除浏览器协议、主机和查询串，单独检查片段。不要用文件系统绝对路径 |
| `metadata_only`、`indexed_structure_only`、`anchor_status=unverified` | 当前来源不够验证全部锚点。先去掉片段定位整页，再查本机同版原页，不把空大纲解释成空内容 |
| `index_identity_unverified` | 索引与 QCH 未验证为同一页快照。分别记录其版本和哈希，避免拼接论据 |
| `path_denied_or_ambiguous`、`wrong_extension` | 确认最小授权目录和唯一相对名。不要扩大到整盘或跟随链接 |
| `personal_kb_disabled`、`no_personal_roots`、`no_tutorial_roots` | public 下保持禁用。local 下只检查既有授权与已导出文本。无授权时继续用官方页和脱敏证据 |
| `partial`、`truncated`、`skipped`、`unavailable_roots` | 收窄词、作用域或锚点，注明覆盖范围。`simpack_search_tutorials` 只能核对明确挂载的教程文本，不能用来绕过权限 |

## 一次合格的排障交付

例如用户只给出“换版后闭环在首步发散”。先报尚缺首个异常输入及原始单位，暂不认定积分器失效。若证据显示 FE_221 的同一输出由 2 MPa 变为 2,000,000 Pa，换算后物理量相等，优先查控制器入口是否再次乘 `10⁶`。若入口已正确归一化，转查通信顺序或初始状态。明确提出下一项对照、预期结果、什么现象会推翻它，以及尚未执行的验证。
