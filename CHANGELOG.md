# 变更记录

本文件记录对外可见的形态变更。内部细节见 git log。

## 3.4.0 — 2026-12-17

本次从 3.1.1 升级到 3.4.0，合并交付 3.2 和 3.3 阶段的改动。

### 3.4 · 归档与分发

- 多文件归档保留清单和持久进度，支持列出中断版本、检查摘要、预览继续或回退。恢复前保存当前版本，历史清单支持只读核验。
- 完整工具包包含归档脚本，新增独立技能包构建。两种包都核对公共语料，解压后实测相应入口。离线 CI 配置覆盖 Windows 与 Ubuntu。
- 持续集成移除在线模型路由回归和定时文本评分。由 Python 离线验证路由、规范读取和文件归档，无需模型密钥。

### 3.3 · 场景与检索

- 提示词组装、槽位校验、图片检查共用平台别名和场景判据，辅图不继承首图白底与占比。显式冲突会阻止追加互斥要求。
- 检索可指定商品、品类、场景，并优先核对简单查询中的商品主体。

### 3.2 · 数据与队列

- 默认新增语料存入个人数据目录。兼容独立库，支持预览迁移、检查健康状态、从数据库或上一版恢复。
- 批次与清单隔离。按输入和规则摘要识别改稿，记录历史版本，区分执行状态与验收结论，仅对明确的暂时故障自动重试。
- 图片工具默认离线，环境密钥不会自动授权发送图片。在线 OCR 需本次显式指定 `--allow-ocr`。

## 3.1.1 — 2026-12-14

- Codex 直接查看商品图、检查单图并逐行识别文字，无需额外安装图片库或配置密钥。看不清的字标为待核。
- 只要求检查或抄录时直接返回结果。其他环境可自行配置视觉工具，技能不会自动把图片另发给第三方。
- 中英文首页更新下载链接和单图示例。完整工具包新增独立命令手册，保留原有脚本和数据格式。

## 3.1.0 — 2026-12-14

- 多图参考可分别指定商品、细节和光线来源。多款 SKU 按指定颜色与件数组合逐张编写，单独计算总览图。
- 语料支持 SQLite 事务和 FTS5 索引，默认自动同步原 JSONL。独立数据库可整批导入和导出。
- 新评分卡可通过 `--image` 绑定图片 SHA-256。旧卡仍支持按路径验收，`--require-hash` 强制核对文件内容。
- 新增本地批量队列，支持幂等入队、超时、指数退避、断点恢复和逐项报告。默认离线运行。
- 提示词检查直接调用文本与槽位校验函数。保留原有 `exit/stdout/stderr`，新增结构化问题列表。CLI 参数错误也输出 JSON。
- 语料录入增加跨进程写锁和原子替换。拒绝损坏记录、重复 ID 和超出 1–10 的评分。检索不再因评分单独命中。
- 原子构建直接读取当前原文，逐文件更新变化内容。`check` 同时核对篇目索引和规则索引。
- 机检按行列计数计算主体边界。严格模式拦截跳过的检查，保真评分卡按单张图片路径核对。
- 打包使用文件清单。`--verify` 先验证候选包，通过后再替换原包。CI 加入后端回归测试。

## 3.0.0 — 2026-12-10

三个技能合并为一个。原 `ecom-prompt-sop` + `ecom-main-image-prompts` + `ecom-detail-page-prompts` 三处安装单元，现只有 `ecom-prompt-sop` 一个；两个导演技能的正文原样搬进 `references/directors/`，规则一条未删。

**为什么要合并**：三个技能之间有转交判据，装一个就会指向不存在的目标——要么三个都装、要么都不装，这个约束一直在给安装制造坑。合并后一个目录即完整能力。

**为什么不是简单拼接**：三个 SKILL.md 正文合计 674 行 / 26,152 字符，而 `lint_skills.py` 的硬上限是 500 行 / 20,000 字符，直拼必被 CI 拦下。所以主 SKILL.md 退化成路由层（249 行 / 10,021 字符），导演流程下沉为 `references/` 正文按需加载。

### 变更

- **技能合并**：`skills/` 下只剩 `ecom-prompt-sop/`。新增 `references/directors/`：`main-image.md`（188 行）、`detail-page.md`（235 行）、`platform-rules.md`、两份按用途拆的工具适配（`tool-adaptation-main-image.md` / `-detail-page.md`，因原两份有 95 行实质差异，未强行合并）、`tools/`（五个模型写法文件，原两处逐字节相同，保留一份）。
- **路由改双路径**：`SKILL.md` 新增「两条执行路径」一节；使用流程第 3 步从「转交别的技能」改为「走本技能内置导演流程」。分流判据本身不变——有品类/动作/细分场景线索走原子路由，裸需求走导演流程。
- **评测断言加 `path` 维度**：用例期望从 `{skill, atom}` 变为 `{skill, atom, path}`。这是因为合并后裸需求与细分场景命中同一个技能名，只断言技能名会让分流判据变成恒真。`offline_trigger.py`、`real_trigger.py`、`check_cases.py` 等同步改；`tools/trigger-cases.md` 的人类视图跟着改，跨文件一致性校验会盯住两边是否漂移。
- **`lint_skills.py` 单技能化**：`SKILLS` 从三个减为一个；原先靠「两份 `references/tools/` 逐字节相等」防漂移的断言，改为断言这份唯一副本文件齐全且两条导演流程都指向它。新增导演文件引用校验，并对「某文件已被移除」这类历史说明做行级排除——否则那些文件名会被误判成死引用。
- **打包白名单**：去掉两个技能目录，`REQUIRED_IN_ZIP` 增加四个导演文件。实测包体 84 文件（原 91），`--verify` 会解压实跑 lint、atomize 与六脚本自检。
- **README 中英双版**：三技能表换成「一个技能，两条路径」；安装说明从「三个要一起装」改为「整个目录拷过去即可」；目录树同步。

### 兼容性

- 已安装 `ecom-main-image-prompts` / `ecom-detail-page-prompts` 的环境，升级后应删掉这两个目录，否则同一能力有两个入口、触发判据互相打架。
- 技能名 `ecom-prompt-sop` 与 SKILL.md 的 `name` 字段未变，安装标识稳定。

## 2.3.0 — 2026-11-22

按 GitHub 同类项目补三项工程能力。内容库本身没动，补的是「可追溯、可验证、有格式契约」。

### 新增

- **规则资产化**：571 条规则全部带稳定 id（`a21.re5d4b02d34f3` 形态，由原子号 + 文本指纹组成）。id 刻意不用行号——上文增删会让行号漂移，引用它的文档与评测就全断了；文本改动才换 id，这是想要的语义。另生成 `rules.json` 规则总索引（id → 原子/工位/品类），规则全文仍只存在原子里一份，避免双份漂移。`atomize.py check` 现在会复算 id 并与记录比对，文本改了却没重跑 merge 会直接报错。
- **规则检索 CLI**：`python tools/cli.py find-rule --query 白底` 按关键词查规则全文与所属原子，也可按 id 精确反查。
- **机检失败夹具**（`tools/gen_fixtures.py` + `fixtures.json`）：7 条故意不合规的图（灰底、主体过小、低分辨率、错误比例、以及三条反向对照），断言 checker 必定报出对应问题。夹具的预期值就是验收标准——新增平台规则时先加夹具再改 checker，顺序反了就是拿实现当规范。CI 已接入。
- **输出契约**（`references/_output-contracts.md`）：规定五个工位交付物必含哪些段。主图规划表 7 列、逐张提示词 5 段、详情页规划 6 列等。模板决定内容，契约决定结构，缺段即未完成。

### 变更

- **英文触发用例**：用例集从 30 条扩到 34 条，新增 4 条英文输入（覆盖 SOP 品类命中、裸主图转交、详情页命中、英文工程请求不触发）。此前三个 SKILL.md 都写了 `English keywords` 却从未验证过它是否生效。
- **技能加 `license` 字段**：三个 SKILL.md 的 frontmatter 补 `license: MIT`，技能被单独拷走时许可信息不再丢失。

### 依据

调研了 12 个 GitHub 同类项目后确定这三项。规则资产化参考 `kangise/ecommerce-ai-skills` 的 ontology 单一源模式，失败夹具参考 `heqiangdiao/AI-Cross-Border-Ecommerce-Agent-Toolkit` 的合成夹具做法，输出契约参考 `feichanggege/ecommerce-visual-copywriting-skill` 的 output-contracts。

## 2.2.0 — 2026-11-22

去掉 ZCode 插件形态，回归平台无关的内容库。核心资产零改动，只拆掉外面那层包装。

### 破坏性变更

- **移除插件清单与市场声明**：`.zcode-plugin/plugin.json`、`marketplace.json`、`dist/`、`tools/pack_plugin.py`、`tools/check_plugin.py` 全部删除。仓库不再声明任何插件元数据，任何支持 Agent Skills 规范的平台（Claude Code、ZCode、Cursor 等）都按「拷 `skills/` 目录」安装。
- **技能目录收进 `skills/`**：三个技能从仓库根移到 `skills/` 下，与 Agent Skills 生态惯例一致。安装命令由逐目录拷贝改为 `cp -r skills/* <目标目录>`。三个技能互相转交，必须一起装。
- **移除斜杠命令与出图 hook**：`commands/`（4 条）与 `hooks/`（PostToolUse 自动机检）删除。这两项只在插件运行时可用，脱离插件后不成立；机检改由 `tools/check_image.py` 手动或脚本调用。
- **移除 MCP server**：`.mcp.json` 与 `tools/mcp_server.py` 删除。原四个 MCP 工具（`query_atom`、`get_template`、`validate_prompt`、`check_output`）迁移为 `tools/cli.py` 的四个子命令，检索打分逻辑与判定结果完全一致。

### 新增

- **统一 CLI**（`tools/cli.py`）：`query-atom` 定位原子、`get-template` 取模板与规则、`validate-prompt` 跑反 AI 感与规则引擎、`check-output` 出图后平台机检。输出 JSON，人或任意 agent 可直接消费。
- **三种使用路径**：只取提示词（浏览 `_atoms/` 下的 JSON）、装成技能（拷 `skills/`）、技能加工具链（保留整仓跑 CLI）。此前只有「插件」与「只拷技能」两条路。

### 变更

- **CI 调整**：去掉 `pack_plugin.py`、`check_plugin.py`、`mcp_server.py` 三步自检，加入 `cli.py --selftest`；workflow 路径过滤由三个技能目录合成 `skills/**`。
- **README 中英双版重写安装节**：删除插件安装说明与打包理由，改为三种使用路径。
- **单技能安装说明修正**：原 README 只指导安装 `ecom-prompt-sop` 一个目录，但另外两个导演技能是它的转交目标，按原文装完会指向不存在的技能。现明确要求三个一起装。

## 2.1.0 — 2026-11-12

从「可读的 SOP 库」变成「装机即用的生产流程」。这一版跨了两批改动：原子化重构把散文拆成可执行零件，插件化把零件送到用户机器上。

### 架构变更

- **34 篇 SOP 拆成原子**：原文拆成模板、规则句、验收清单、占位符、步骤五类零件，每篇一个 `aNN.json`，`source_text` 保留全文。197 个模板、571 条规则句、181 条检查项、122 个占位符全部可按编号取出。此前路由指向 Markdown 文件，agent 得读整篇再自己分拣。
- **五工位结构**：主图、详情页、SKU 批量、模特与视频、反推。判工位有优先级，混合篇整篇共用、两处指向，不拆分复制。
- **ZCode 插件形态**：`.zcode-plugin/plugin.json` 声明三个技能、命令、hooks 与 MCP server，一次装齐。此前三个技能各自拷贝，而 `tools/` 在仓库根不随包走，装完 SKILL.md 里的脚本引用全部失效。

### 新增

- **MCP server**（`tools/mcp_server.py`）：四个工具，`query_atom` 定位原子、`get_template` 取模板与规则、`validate_prompt` 跑判据校验、`check_output` 平台机检。零依赖，标准库实现 JSON-RPC。把「读文档→判工位→读原子→挑模板」四步压成一次调用。
- **出图后自动机检**（`hooks/check_after_image.py`）：`PostToolUse` 命中出图调用即跑平台机检，不过则把结果回注给模型。「机检不过不交付」从文档要求变成运行时强制。
- **判据规则库**（`references/_rules/`）：平台 12 份、品类 9 份、场景 11 份 JSON，把白底阈值、占比、禁用宣称、必填槽位、画面禁项变成可校验规则。配套 `tools/rules_engine.py`。
- **正样本语料库**（`references/_corpus/`）：验证过并出过好图的提示词，按相似度检索、编译成 few-shot。配套 `tools/corpus.py`。
- **五槽位规范**（`references/_prompt-slots.md`）：保真段 → 场景 → 主体 → 细节 → 用途 → 约束。配套 `tools/compose_prompt.py`。
- **反 AI 感自查**（`tools/slop_check.py`）：查 SD 时代堆词、绝对化用语、虚假促销、功效宣称、AI 痕迹。
- **平台机检**（`tools/check_image.py`）：白底纯度、主体占比、比例、分辨率、文件大小、透明通道、图内文字。OCR 自己找 tesseract，缺依赖标 `skipped` 不假装通过。
- **视觉验收**（`tools/visual_audit.py`）：感知哈希加颜色直方图做一致性，图像统计做 AI 感嫌疑分。启发式，只提示不判定。
- **修复句统计**（`tools/fix_stats.py`）：从 manifest 算每条修复句的真实生效率。
- **斜杠命令**：`/ecom:main`、`/ecom:detail`、`/ecom:sku`、`/ecom:reverse` 四条，不用记五工位术语。
- **品牌锁规范**（`references/_brand-lock.md`）：十个必锁视觉字段与 prepend 写法，解跨图漂移。
- **AIGC 标注义务库**（`references/_rules/aigc-disclosure.json`）：FTC、加州 SB 942、纽约 SB 8420-A、EU AI Act Art.50、国内标识办法五地判据，含图类型四分类与四条红线。
- **视觉复核单生成器**（`tools/vlm_review.py`）：产出结构化复核清单，启发式分只提示，结论由人给。
- **插件清单自校验**（`tools/check_plugin.py`）：字段、资源存在性、路径越界、事件名合法性，接入 CI。
- **真实触发评测**（`evals/real_trigger.py`）：三层评测的第三层，把技能交给真实引擎看是否自行触发。只在里程碑手动跑。
- **触发用例扩到 30 条**：覆盖越界、注入与同类篇目分流，断言目标从 SOP 路径改为原子编号。
- **CI 升级**：GitHub Actions 到 v7，静态检查含十一个脚本自检，周度质量抽检。

### 修复

- `fix_stats.py` 的提示仍指向已删除的 `--generate` 闭环。改为说明 manifest 需由外部通道产出并给出字段格式。
- 原子化去掉 `source_path` 字段，索引改按编号对齐，避免原文移动后索引失效。

### 变更

- **移除命令行出图通道**：`tools/qwen_image.py`、`tools/run_loop.py` 与授权规则正本已于 2026-11-10 移除。机检与视觉验收改为对任意通道产出做后置校验，不再内置出图。
- README 改为拆解库形态，路由指向原子而非原文文件。
- 补 `.gitattributes`，文本统一 LF。

## 2.0.0 — 2026-10-13

- 产品锁定改为「参考图为主 + 保留/改动清单」，负面词改为输出边界句。
- 新增套图风格锁、证据账本四级、AI 合规节。
- 新增静态检查 `lint_skills.py` 与触发用例。

## 1.0.0 — 2026-10-04

首个公开版本：34 篇 SOP、五个工位、三个技能。
