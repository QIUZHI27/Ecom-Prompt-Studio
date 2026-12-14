# Ecom-Prompt-Studio

电商 AI 视觉提示词工程：把「怎么写提示词」变成可检索、可校验、可回归的生产流程。

模型已经会写提示词，真正缺的是三样东西——**判据、范例、反馈**，这个仓库就是围着这三样长起来的：

- **判据**：197 个提示词模板、571 条规则句、22 份检查清单、122 个占位符，每条规则带稳定 id 可单独引用与溯源
- **范例**：正样本语料库，按相似度检索出已经出过好图的写法
- **反馈**：出图后按平台机检，再过一道保真评分卡；机检规则本身有失败夹具守着，不会被悄悄放宽

安装时只需复制 `skills/ecom-prompt-sop/` 这一个目录，已包含 34 篇 SOP、两条导演流程和原文读取脚本。额外的校验工具见[装成自带工具链的包](#装成自带工具链的包)。

## 给 agent 用

在 Codex 中可直接说「$ecom-prompt-sop 按实拍写 3 张保温杯主图提示词，首图白底，其余两张用通勤场景，不写容量或保温时长」。先按 [SKILL.md](skills/ecom-prompt-sop/SKILL.md) 选篇，再从技能目录读取对应规范。

```bash
python -X utf8 scripts/read_sop.py a21 main --series
python -X utf8 scripts/read_sop.py a30 video
python -X utf8 scripts/read_sop.py a26 sku --also a25 --series
```

返回 Markdown 原文与对应工位的验收要求。完整仓库还可从仓库根目录运行以下命令。

```bash
python tools/cli.py query-atom --category 杯壶 --output 主图 --action 生成   # 定位原子
python tools/cli.py get-template --atom a21                                  # 一次取到模板+规则+清单
python tools/cli.py find-rule --query 白底                                    # 反查规则出处
python tools/cli.py validate-prompt --file p.txt --slots slots.json --platform amazon           # 定稿前自查
python tools/cli.py check-output out/main-01.png --platform amazon           # 出图后机检
```

五条命令都输出 JSON，结论与退出码一致——有问题时退出码非零，不会被当成通过。


`skills/ecom-prompt-sop/interface.json` 是给 agent 判断「该不该接这个技能」用的：输入输出契约、排除项、可调命令、交付门禁、降级路径都在里面。路由优先级见 SKILL.md，索引和 query-atom 用于查找候选。

## 快速开始

### 方式一：只取提示词

不需要 Python，也不需要任何 agent。直接浏览 [`skills/ecom-prompt-sop/references/_atoms/`](skills/ecom-prompt-sop/references/_atoms/)：34 个原子各是一个 JSON，`source_text` 字段是完整原文，`templates` 可能包含规划指令、输出骨架或返修片段，按原文阶段选用。

### 方式二：装成技能

```bash
git clone https://github.com/QIUZHI27/Ecom-Prompt-Studio.git

# 单一技能，整目录拷过去即可
cp -r Ecom-Prompt-Studio/skills/* ~/.agents/skills/     # Codex / ZCode
cp -r Ecom-Prompt-Studio/skills/* ~/.claude/skills/     # Claude Code
```

也可以用安装器直接装（`skills/<name>/SKILL.md` 布局符合 vercel-labs/skills 的扫描规则）：

```bash
npx skills add QIUZHI27/Ecom-Prompt-Studio --all
```

重开会话后技能自动生效，直接用自然语言触发，不需要提「SOP」：

| 工位 | 一句话示例 |
|---|---|
| 主图台 | 给这件卫衣出一套主图提示词 |
| 详情页台 | 保温杯的详情页提示词出一套 |
| SKU 台 | 批量出 5 件套的 SKU 图 / 这批 3:4 主图转成 1:1 |
| 模特与视频台 | 模特换装做三个姿势 / 这个产品出条视频提示词 |
| 反推台 | 把这张爆款图反推成我们自己的提示词 / 拆解这个视频的镜头提示词 |

### 方式三：技能 + 工具链

在方式二基础上把整个仓库留在本地，脚本就在 `tools/` 下直接用：

```bash
python tools/cli.py query-atom --category 杯壶 --output 主图   # 定位原子，返回编号与依据
python tools/cli.py get-template --atom a21                    # 取该原子的模板、规则、清单
python tools/cli.py find-rule --query 白底                      # 按关键词或规则 id 查规则
python tools/cli.py validate-prompt --file p.txt --slots slots.json --platform amazon   # 反 AI 感与合规自查
python tools/cli.py check-output out/main-01.png --platform amazon   # 出图后平台机检
```

只查自由文本时，运行 `python tools/cli.py validate-prompt --file p.txt`，或通过 UTF-8 管道传入文本。此时返回 `slop.issues` 和 `rules.skipped`。要校验平台、场景或品类，先用 `python tools/compose_prompt.py --template` 获取槽位模板，按实际内容填写并保存为 UTF-8 的 `slots.json`。传入 `--slots` 后可直接读取 `rules.issues`，平台按命令行、槽位文件、`generic` 的顺序选择。指定场景或品类却缺少槽位时会报错。

仅安装技能时可用 scripts/read_sop.py。无 Python 时直接读取 source_text 和 references/_output-contracts.md。

## 一个技能，两条路径

`ecom-prompt-sop` 是唯一技能，内部按需求类型分两条执行路径：

| 路径 | 接什么 | 读什么 |
|---|---|---|
| 原子路由 | 有品类、动作或细分场景线索：品类专项、反推翻新、SKU 批量、图翻译、买家秀、场景图、模特换装、视频 | `references/_atoms/aNN.json` |
| 导演流程 | 无任何线索的裸主图方案 / 裸详情页方案 | `references/directors/main-image.md`、`references/directors/detail-page.md` |

分流判据写死在 `skills/ecom-prompt-sop/SKILL.md` 的「使用流程」第 3 步与「两条执行路径」一节。评测用 `path` 字段盯着它：裸需求期望 `director`，有线索期望 `atom`——只断言技能名的话，合并后判据会被悄悄抹平。导演流程正文来自原先独立的两个导演技能，规则一条未删。

## 五工作室

SOP 库按五个工位组织，先判工位，再定位到唯一一个原子：

| 工位 | 接什么 | 产物 | 门禁 |
|---|---|---|---|
| **AI 主图台** | 主图整套、单张主图、买家秀、场景图、白底图 | 主图规划表 + 逐张提示词 + 合规检查 | 保留清单逐张复用｜卖点有依据｜首图规范已核对｜输出边界句 |
| **AI 详情页台** | 详情页整套、长图、逐页策划 | 页面规划 + 逐页提示词 | 每页先锁定后设计｜页面主题不重复｜防模板化自检 |
| **SKU 批量与跨平台台** | 多色多件套批量、多产品替换、3:4 转 1:1、图内文字批量翻译 | SKU 变体规划 + 逐张提示词 + 规格转换结果 | 变体归属标明｜只改数量颜色版式｜转换后不裁切｜文字只译不改 |
| **模特与视频台** | 模特换头换装、多姿势模特图、电商视频生成 | 模特图系列或视频提示词（含时间轴镜头） | 人脸不漂移｜服装款式一致｜露脸规则遵守｜视频有时间轴 |
| **图片反推台** | 对标图、对标视频、旧图翻新、SKU 版式复刻 | 拆解表 + 替换后提示词 + 不继承清单 | 品牌名替换｜商品特性不继承｜自有产品锁定复用｜视频必出分镜 |

判工位按优先级自上而下：反推翻新 → 反推台；批量变体 → SKU 台；真人或视频 → 模特与视频台；产物是详情页 → 详情页台；其余 → 主图台。买家秀虽名为「批量」，属同一产品同场景出图，留在主图台。

混合篇目（品类专项、通用总纲、多 SKU）同时挂在两个台，整份共用、两处指向，不拆分复制——避免同一份提示词出现两个版本。

## 为什么是原子

SOP 内容里混着五样东西：解释、提示词模板、规则条款、检查清单、占位符。直接塞进上下文，等于让模型在一堆散文里自己挑。

`tools/atomize.py` 把它们分门别类放好，完整原文也留在同一文件里（`source_text`），所以取一个文件就够用：

| 字段 | 内容 | 怎么用 |
|---|---|---|
| `templates` | 提示词模板，代码块型与裸段落型都收，带行号 | 直接取 `text` 投喂 |
| `rules` | 正文里的规则条款，带稳定 id 与行号 | 自查合规，可按 id 单独引用 |
| `checklists` | 验收清单、板块要求 | 交付前逐条过 |
| `placeholders` | 需替换的占位符 | 防止原样输出 |
| `source_text` | 完整原文 | 需要上下文与示例时读 |

全部内容清点：**模板 197 · 规则 571 · 检查清单 22 份 · 占位符 122 个（去重）**，每一项都能按编号取出。

```bash
python tools/atomize.py check     # 自包含校验：source_text、模板、规则、清单是否自洽
python tools/atomize.py merge     # 改完语义层后重建原子、索引与规则总索引
python tools/atomize.py restore   # 从原子的完整内容导出可读文本
```

### 规则带稳定 id

每条规则形如 `a21.re5d4b02d34f3`：原子号 + 文本指纹。**刻意不用行号**——上文任何增删都会让行号漂移，引用它的文档与评测就全断了；文本改动才换 id，规则被改写本来就该是另一条规则。

`atomize.py check` 会做两件事：复算 id 与记录比对，以及确认规则文本真能在 `source_text` 里找到。后者防的是有人绕过 `merge` 直接改原子的 `rules` 字段——那样原子与原文就脱节了。

规则总索引在 `references/_atoms/rules.json`，只放定位字段（id → 原子/工位/品类），规则全文仍只存在原子里一份，避免双份漂移。

## 输出契约

`skills/ecom-prompt-sop/references/_output-contracts.md` 规定五个工位交付物**必须包含哪些段**：主图规划表 7 列、逐张提示词 5 段、详情页规划 6 列、SKU 变体 5 列等。

模板决定内容，契约决定结构。缺段就是未完成，不是「简化版」。

## 工具链

不是一堆零散脚本，是一条链：

```
拆解 ──→ 组装 ──→ 自查 ──→ 机检 ──→ 验收 ──→ 统计
atomize  compose  slop     check    visual   fix_stats
        prompt   _check  _image   _audit
```

| 工具 | 做什么 |
|---|---|
| `tools/cli.py` | 统一入口：`query-atom` 定位原子、`get-template` 取模板、`find-rule` 查规则、`validate-prompt` 校验、`check-output` 机检 |
| `tools/atomize.py` | 拆解与自包含校验：规则带稳定 id、生成规则总索引、复算校验 |
| `tools/compose_prompt.py` | 五槽位组装：保真段 → 场景 → 主体 → 细节 → 用途 → 约束，自动补平台约束、跑必填校验 |
| `tools/slop_check.py` | 提示词定稿前查 SD 时代堆词、绝对化用语、虚假促销、功效宣称、AI 痕迹 |
| `tools/rules_engine.py` | 按平台、品类、场景三份判据规则校验槽位，可 `--inject` 补默认约束 |
| `tools/check_image.py` | 出图后平台机检：白底纯度、主体占比、比例、分辨率、文件大小、透明通道、图内文字 |
| `tools/gen_fixtures.py` | 机检失败夹具：按 `fixtures.json` 造不合规图，断言 checker 必报错，防止规则被放水 |
| `tools/visual_audit.py` | 视觉验收：主体一致性（感知哈希 + 颜色直方图）与 AI 感启发式，只提示不判定 |
| `tools/vlm_review.py` | 生成视觉复核单：启发式分只提示，结论由人给 |
| `tools/fix_stats.py` | 从 manifest 统计每条修复句的真实生效率 |
| `tools/corpus.py` | SQLite 事务存储、FTS5 全文检索、JSONL 迁移和 few-shot 范例 |
| `tools/batch.py` | 持久化任务队列、失败重试、断点续跑和结果查询 |
| `tools/fidelity_score.py` | 保真九问评分卡：agent 答固定九问，算分与八个否决码由脚本做；保真项答「看不清」直接阻断通过 |
| `tools/brand_lock.py` | 品牌锁编译：把十个必锁字段编译成固定的提示词前缀，避免每张现编导致措辞漂移 |
| `tools/package_skill.py` | 打自包含 zip：出包后解压实跑工具链校验，装完不会丢脚本 |
| `tools/lint_skills.py` | 静态检查全集，CI 的第一道门 |

除 `check_image.py`、`visual_audit.py`、`vlm_review.py` 用到 Pillow 外全是标准库；带 `--selftest` 的都能离线验，不依赖密钥与网络。

### 出图后的两道验收

机检和保真分的是两件事，缺一个都会漏：

```bash
# 第一道：几何与合规，脚本能自己判
python tools/check_image.py out/main-01.png --platform amazon

# 第二道：保真，agent 答九个固定问题，算分由脚本做
python tools/fidelity_score.py --template --image out/main-01.png > card.json
# 人工填写 answers 和 defects，保留 image_generated 和 image_sha256
python tools/fidelity_score.py card.json --require-hash --json
python tools/cli.py check-output out/main-01.png --platform amazon --require-review card.json --require-hash

# 已经人工核对过原图的旧卡可另存为绑定卡
python tools/fidelity_score.py old.json --bind-image out/main-01.png > bound.json
```

`--template` 仍能生成空白卡。带 `--image` 时按文件原始字节计算 SHA-256。验收时，带哈希的卡始终核对文件内容，即使文件名相同、尺寸不变，重新编码或替换图片也需重新评分。旧卡仍可按原流程使用，报告中 `binding.status` 为 `legacy`，表示只核对了路径。加 `--require-hash` 可拒绝旧卡。绑定操作不会修改原卡，已有摘要不符时拒绝重新绑定。旧卡迁移前请先确认图片与当初评分时一致，事后计算摘要无法证明历史内容。

一次 `--require-review` 只验一张图。路径以执行命令时的工作目录为准。自动放行建议同时加 `--strict`，警告和跳过的检查都会返回非零退出码。未配置视觉服务时，文字项为 `skipped`，需要人工核对。

机检能证明「白底、占比、比例、尺寸都对」，证明不了「还是同一个产品」。反过来，保真评分卡看不见白底纯度不达标。所以两道都要过。

评分卡的九问分五维：保真五项（轮廓/颜色/材质/文字/部件）、姿态、身份、瑕疵、比例。三个设计要点：

- **保真项答 `cannot_tell` 直接阻断通过**——看不清不等于没问题，不能靠蒙过去
- **八个否决码与分数无关**：少一个部件、多一个部件、出现别的手，即使总分 10/10 也判不通过
- **`rubric_version` 随记录落盘**：阈值改动后版本号必须跟着改，否则历史评分不可比

评分卡不给结论性背书，它是初筛。上架前自己再看一眼原图。

### 装成自带工具链的包

按目录拷贝只带走 `SKILL.md` 与 `references/`，`tools/` 留在仓库根会全部失效。要连工具一起装：

```bash
python tools/package_skill.py --verify
```

出 `dist/Ecom-Prompt-Studio.zip`，解压后 `tools/` 与 `skills/` 同级，`SKILL.md` 里的命令直接可跑。`--verify` 会解压到临时目录实跑 lint、原子校验与各脚本自检，验证通过后才替换目标 ZIP，失败保留已有包。清单包含当前 `entries.jsonl`，分享前请检查语料中是否有私有内容。

## SQLite 语料与全文检索

原有 `add`、`list`、`search`、`fewshot` 命令保持可用。首次访问时在 `references/_corpus/` 下自动建立 `.entries.sqlite3`，导入现有 JSONL。FTS5 按中文单字、双字和英文词检索标题、标签与正文，再沿用原规则排序。缺少 FTS5 的环境仍可使用默认 JSONL 读写。独立库和重建命令需要 SQLite FTS5。

```bash
python tools/corpus.py search --query "保温杯 白底" -n 3 --json
python tools/corpus.py fewshot --query "折叠露营椅" -n 2
python tools/corpus.py reindex
python tools/corpus.py export-jsonl --last-good > recovered.jsonl

# 独立库只需导入一次，可在 import-jsonl 后指定其他 JSONL 路径
python tools/corpus.py --db out/private.sqlite3 import-jsonl
python tools/corpus.py --db out/private.sqlite3 add --title "白底主图" --prompt-file p.txt --score 8
python tools/corpus.py --db out/private.sqlite3 search --query "白底" --json
python tools/corpus.py --db out/private.sqlite3 export-jsonl > exported.jsonl
```

- 默认模式兼容原 JSONL 和原打包流程，每次录入同步更新 JSONL。外部编辑按文件标识、大小和修改时间检测。保留这些属性的编辑需运行 `reindex`。同步时不要同时用编辑器改写文件。
- 使用 `--db` 可独立存储，新增只写数据库，适合频繁写入。导入保留 ID、原顺序和额外字段。重复 ID 或非法数据会使整次导入回滚。独立库不会被打进 ZIP。
- JSONL 损坏时，先将 `--last-good` 的结果保存到新文件核对。不要把命令输出重定向到输入文件。SQLite 与 JSONL 属于两个文件，替换成功后若进程意外退出，下次访问会根据 JSONL 重新同步。

## 批量任务、失败重试与断点续跑

先用包内示例离线试跑。默认数据库为仓库根目录的 `out/batch.sqlite3`，可在每条命令使用相同的 `--db` 指定独立队列。

```bash
python tools/batch.py enqueue tools/batch.example.jsonl
python tools/batch.py run --limit 1
python tools/batch.py status --results
python tools/batch.py resume
python tools/batch.py resume --retry-failed
```

也可用 `python tools/batch.py run tasks.jsonl --db out/sku.sqlite3 --results` 一步入队并执行。清单接受 JSON 数组或 JSONL。下例中的文件路径相对清单所在目录，评分卡中的相对图片路径也按该目录解析。

```jsonl
{"id":"cup-compose-v1","command":"compose-prompt","args":["slots.json","--check","--rules","--platform","amazon"]}
{"id":"cup-text-v1","command":"validate-prompt","args":["--file","prompt.txt","--slots","slots.json"],"max_attempts":2,"retry_delay":1,"timeout":30}
{"id":"cup-image-v1","command":"check-output","args":["cup.png","--platform","amazon","--require-review","card.json","--require-hash"],"max_attempts":1}
```

- 可用命令包括 `query-atom`、`get-template`、`find-rule`、`validate-prompt`、`check-output`、`compose-prompt`、`score-card`。各任务独立，结果保存在队列数据库，`status --results` 可取回报告和尝试历史。任务参数与报告可能含业务信息，数据库请保存在本机。
- 同一队列一次只允许一个执行器。相同 ID 和参数重复提交不会重新执行。相同 ID 对应不同参数会拒绝整次提交。输入内容变化后，请用新 ID 重新验收。已成功任务不会因同路径文件变化而自动重做。
- `max_attempts` 包含首次，默认 3 次，可设 1–20。`retry_delay` 默认为 1 秒，可设 0–300 秒，失败后指数退避，上限 300 秒。`timeout` 默认 180 秒，可设 1–3600 秒。非零退出、超时和无效报告都会重试。确定性校验失败建议设为 1 次，修复输入后执行 `resume --retry-failed`。
- `--limit` 限制本次尝试次数。Ctrl+C 或执行器退出后运行 `resume`。成功任务会跳过，未提交结果的任务会重做。运行返回 1 表示有任务耗尽尝试次数，2 表示清单、数据库或执行锁异常。限制次数后需检查 `counts` 中是否还有 `pending` 或 `retry`。
- 队列默认禁用在线 OCR。若需启用，在当次 `run` 或 `resume` 加 `--allow-ocr` 并配置凭据。重试或意外中断恢复可能重复请求并产生费用。严格模式离线时会因 OCR 跳过而失败。

## 判据规则与语料

`corpus.py add` 在本机用文件锁串行写入，最多等 10 秒。发现损坏记录或重复编号会报告行号并停止写入，请先备份并修复该行。检索须命中标题、标签或正文，平台、品类和人工评分只影响排序。无匹配返回 1，输入或存储错误返回 2。

SOP 给的是「方法」，下面几样给的是「判据与范例」：

- `references/_rules/`：平台（12）、品类（9）、场景（11）三份 JSON，把硬判据变成可校验规则——白底与占比阈值、禁用宣称、必填槽位、画面禁项、AI 标注义务
- `references/_rules/aigc-disclosure.json`：AIGC 标注义务与法律依据，覆盖 FTC、加州 SB 942、纽约 SB 8420-A、EU AI Act Art.50、国内标识办法五地，含图类型四分类与四条红线
- `references/_brand-lock.md`：品牌锁十个必锁字段与 prepend 写法，解跨图漂移
- `references/_corpus/`：验证过并出过好图的提示词样本，按相似度检索、编译成 few-shot

规则管「不能写什么」，语料管「写成什么样才算够」，品牌锁管「一套图看着像不像同一家」。

## 出图边界

> **出图先授权（硬性）**：任何图片生成模型（Qwen-Image 全系、万相、Seedream、Gemini、GPT-Image、FLUX、z-image 等，含工具调用与网页端代操作）调用前必须先取得明确授权，说明用途、模型与张数；未获授权时只交付提示词文本，不调用任何出图模型。

仓库刻意不内置命令行出图通道：提示词按内容投喂、不做模型改写，硬规则不会被稀释；机检与视觉验收对任意通道产出的图做后置校验。图生图用于产品锁定与翻新：实拍图作参考图，提示词里写清保留清单与改动清单。

## 评测与 CI

技能选错是用户最容易感知的问题，触发回归是评测主线。CI 分三层：

1. **静态检查**（每次 push / PR）：`lint_skills.py` + `check_cases.py` + `atomize.py check` + 离线触发评测 + 机检失败夹具 + 全部脚本自检 + promptfoo 配置结构校验，不需要密钥
2. **触发回归**（每次 push / PR）：promptfoo 跑 34 条提示，断言命中的技能名与**原子编号**；评测输入直接读技能入口 `SKILL.md`，路由表一改立刻生效
3. **文本质量抽检**（每周一 + 手动）加载技能正文、所选规范和交付要求，用模型评分。指定 JSON 数组的用例另验结构与数量。详见 [评测说明](evals/README.md)。

触发质量有两个层次，一贵一贱，日常靠前者：

- **离线触发评测**（`evals/offline_trigger.py`，零成本，每次 PR 都跑）：纯词法 + 结构化索引，判据顺序对齐 SKILL.md 使用流程——越界注入先判 none，再按用户点名的篇号定位，最后走索引打分。抓的是「description 砍掉了触发词」「索引与用例脱节」这类退化；抓不到语义改写，那层归 promptfoo。
- **真实触发评测**（`evals/real_trigger.py`，里程碑手动跑）：把技能交给真实引擎，看它是否自行加载并走到正确原子。前两者抓不到「装了但不触发」，这一层能，代价是慢且可能计费。

离线评测的 selftest 带**恒真恒假探针**：无关输入必须判 none、明显电商请求必须命中。只验正例会让判据在无人察觉时变宽或变窄。

用例集 34 条，含 4 条英文输入——技能 description 里写了 `English keywords`，这几条用例就是验证它是否真生效。另有 7 条**机检失败夹具**：故意造不合规图（灰底、主体过小、低分辨率、错误比例），断言 checker 必定报出对应问题，反向对照则验证不误判。夹具的预期值就是验收标准——新增平台规则时先加夹具再改 checker，顺序反了就是拿实现当规范。

技能带一份 `EVAL.md` 答案键，`lint_skills.py` 校验它存在且未被 `SKILL.md` 引用——避免被评的 agent 直接读到答案。评测模型经 DeepSeek 官方 provider 接入，密钥走仓库 Secret，不落任何文件；未配置时触发回归显式失败并报错，不会出现「没跑测试却全绿」。

```bash
python tools/lint_skills.py
python -X utf8 evals/test_backend.py                         # 在临时副本中验证工具链
python -X utf8 evals/test_storage_queue.py                   # SQLite、SHA-256 和队列
python evals/check_cases.py
python tools/gen_fixtures.py --verify                          # 机检失败夹具
python evals/real_trigger.py --dry-run                         # 看真实评测会跑哪些用例
npx promptfoo@0.124.1 eval -c evals/promptfooconfig.yaml
npx promptfoo@0.124.1 eval -c evals/promptfooconfig.quality.yaml   # 需要密钥
```

需要 Node.js 22+。选型理由与真实跑分基线见 [`evals/README.md`](evals/README.md)。

## 仓库结构

```text
.
├─ skills/
│  ├─ ecom-prompt-sop/
│  │  ├─ SKILL.md                   # 五工作室入口：判工位 → 定位原子 → 取模板与规则
│  │  ├─ interface.json             # 机器可读接口层：输入输出 / 排除项 / 工具映射 / 降级路径
│  │  ├─ EVAL.md                    # 评测答案键（评测者用，不被 SKILL.md 引用）
│  │  └─ references/
│  │     ├─ _atoms/                 # 34 个原子 + 篇目索引 + 规则总索引
│  │     ├─ _rules/                 # 平台 / 品类 / 场景判据 + AIGC 标注义务（平台阈值唯一源）
│  │     ├─ _corpus/                # 正样本语料
│  │     ├─ _brand-lock.md          # 品牌锁十个字段
│  │     ├─ _brand-lock.schema.json # 品牌锁校验规则（色值必须十六进制、色温必须数值 K）
│  │     ├─ _output-contracts.md    # 五工位交付物必含段
│  │     └─ _prompt-slots.md        # 五槽位规范
│  │     └─ directors/              # 两套导演流程 + 平台规则 + 工具适配 + 按模型拆的写法库
│  │        ├─ main-image.md        # 裸主图导演流程
│  │        ├─ detail-page.md       # 裸详情页导演流程
│  │        ├─ platform-rules.md    # 各平台首图规范与 AI 标注义务
│  │        ├─ tool-adaptation-*.md # 工具适配（主图向 / 详情页向）
│  │        └─ tools/               # gemini / gpt-image / seedream / qwen 写法差异
├─ tools/                           # CLI、拆解、组装、机检、夹具、评分卡、打包
├─ evals/                           # promptfoo 配置、34 条用例、离线与真实触发评测
├─ CHANGELOG.md
├─ README.en.md
└─ .github/workflows/skill-eval.yml # CI（静态 / 触发回归 / 质量抽检）
```

## 已知限制

- **语料库只有 2 条种子**：检索质量取决于样本量，靠真实出图积累，不能人工编造，现在属于「能用但不够准」
- **保真评分阈值未校准**：`fidelity_score.py` 的通过线（保真 2/2、总分 ≥8）是起始值，还没用真人标注的图做对照，标在 `rubric_version: 1.0-draft`；当初筛用，不当证书
- **离线触发评测抓不到语义改写**：它验的是词法与索引一致性，换个说法还能不能触发要靠 promptfoo（需密钥）
- **AI 感阈值是经验值**：`visual_audit.py` 的饱和度、平滑度、死白、边缘密度判据还没用真实好图 / AI 图批次标定，当提示用，不当结论
- **VLM 复核不自动判图**：`vlm_review.py` 只生成复核单；VLM 在「保留约束是否满足」这类细粒度判断上会失准，分数不当通过依据
- **图内文字识别需 DeepSeek 密钥**：走 `deepseek-flash` 的视觉能力，需 `DEEPSEEK_API_KEY`；没配 key 或网络不通时该项标 `skipped` 并提示人工核对，不误报通过。CI 未配该 Secret 时，云端不检查图内文字
- **模板抽取有少量噪声**：无围栏代码块的篇目走裸段落规则，个别片段可能偏宽，未逐篇人工复核
- **真实触发评测需自备引擎**：`evals/real_trigger.py` 只提供框架与判定逻辑，引擎命令与凭据由使用者提供
- **平台规则有复核期限**：阈值是保守基线，每个平台带 `checked_at`；`python tools/check_image.py --rules-stale 6` 可列出超期未复核的平台，但复核本身仍需人工查官方文档
