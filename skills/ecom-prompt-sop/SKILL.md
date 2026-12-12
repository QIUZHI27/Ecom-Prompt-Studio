---
name: ecom-prompt-sop
license: MIT
description: "为电商商品策划、编写或修订逐张生图和逐镜视频提示词。适用于主图、首图、轮播、白底、买家秀、场景图、详情页、SKU 多色多件套、比例转换、图内文字翻译、模特换装、对标图或视频反推、旧图翻新。支持国内与跨境平台、指定 SOP 编号和工具。Use for product photography prompts, listing images, detail pages, SKU variants and product video storyboards. 纯商品标题、SEO、普通翻译、文件处理不触发。"
---

# 电商视觉提示词工作室

## 使用流程

1. 先确认交付物。默认交付可直接用于生图或视频的中文成稿，按用户指定的语言、工具、数量、比例、禁项和格式调整。只要方案、原文模板、给 Gemini 的任务指令或局部改稿时，按指定范围交付。提示词任务不调用生成服务。
2. 区分自家商品图（锁定外观）、对标图（借用视觉手法）、模特图（人物与姿势）和用户提供的事实。没有图片但有描述可按描述写，不声称看过图。缺少商品身份或反推素材导致无法具体执行时，只问阻塞项。其余未知参数省略，设计假设放在提示词外。
3. 按下表为每个独立目标选一条路径。先识别否定、举例和限制条件，如“不要模特”不等于换装，“多张”不等于多 SKU。组合任务按依赖拆开，如先反推版式再生成三色变体。共用同一商品锁，分别验收。
4. 读取所选规范和对应交付要求，再写成稿。交付前按文末检查。通常无需展示篇号、内部步骤或检查过程。

## 两条执行路径

用户明确点名的篇号、标题或导演流程优先。SOP 号看下表，和文件编号不同，例如 02 号是 a03，04 号是 a10。若编号与任务冲突且影响结果，先澄清。其余按下列顺序匹配，每一步只选一个主规范。表中 `_atoms/` 均相对 `references/`。

### 有明确动作或特殊交付要求

| 用户要做什么 | 读取 |
|---|---|
| 视频反推，只拆镜头 | `_atoms/a32.json` |
| 视频反推换产品，简版时间轴 | `_atoms/a33.json` |
| 视频反推带故事板，可换产品 | `_atoms/a34.json` |
| 只提取详情页设计、构图、配色 | `_atoms/a14.json` |
| 对标详情页改成自家商品（03 号） | `_atoms/a09.json` |
| 对标主图改成自家商品（04 号） | `_atoms/a10.json` |
| 反推对标场景并批量应用 | `_atoms/a11.json` |
| 旧图翻新、改善质感 | `_atoms/a12.json` |
| 复用爆款 SKU 版式换商品 | `_atoms/a13.json` |
| 同商品改件数，例如 3 件与 5 件 | `_atoms/a25.json` |
| 同款多色、多 SKU 产品图或详情页 | `_atoms/a26.json` |
| 已有场景替换或添加多个商品 | `_atoms/a27.json` |
| 已有图改比例，3:4 与 1:1 双向 | `_atoms/a28.json` |
| 图中文字翻译并原位替换 | `_atoms/a29.json` |
| 商品视频创作，无对标拆镜 | `_atoms/a30.json` |
| 模特换头、换装或多姿势系列 | `_atoms/a31.json` |
| 同场景手机买家秀，含批量 | `_atoms/a07.json` |
| 单一核心场景图 | `_atoms/a08.json` |
| 详情页指定五点卖点（05 号） | `_atoms/a04.json` |
| 详情页指定局部模特不露脸（06 号） | `_atoms/a05.json` |

### 普通主图或详情页，按商品选

| 商品 | 读取 |
|---|---|
| 3C 数码、耳机、充电宝、数据线 | `_atoms/a15.json` |
| 包包、背包、手袋（优先于服饰） | `_atoms/a16.json` |
| 家具纯视觉主图 | `_atoms/a17.json` |
| 家具详情页，套做时与主图分开取 | `_atoms/a18.json` |
| 服饰、鞋靴、配饰、卫衣 hoodie | `_atoms/a19.json` |
| 海鲜、海参等海产品（优先于食品） | `_atoms/a20.json` |
| 水杯、保温杯 thermos、水壶、饭盒、生活百货 | `_atoms/a21.json` |
| 美妆日化、口红 lipstick、香水、面膜 | `_atoms/a22.json` |
| 零食、饮料、咖啡、茶等食品 | `_atoms/a23.json` |
| 老檀木串珠、线香 | `_atoms/a24.json` |

混合篇只执行所需部分。主图加详情页时先统一商品与视觉设定，再按两种交付结构分别输出。品类篇里的国内平台、示例张数和页面顺序不得覆盖用户要求。

### 无对应品类专项

| 任务 | 读取 |
|---|---|
| 主图和详情页联做（00 号） | `_atoms/a01.json` |
| 指定通用详情页 SOP（01 号）或跨境详情页专项 | `_atoms/a02.json` |
| 指定国内常规 6+2 主图（02 号） | `_atoms/a03.json` |
| 轮播、跨境主图、平台合规或主图含模特与人脸规则（07 号） | `_atoms/a06.json` |
| 其余主图方案，含仅说“常规白底” | `references/directors/main-image.md` |
| 其余详情页方案 | `references/directors/detail-page.md` |

## 如何取规范

从 SKILL.md 所在目录运行，Python 3 标准库即可。任选实际任务对应的一条。脚本只读本地文件，输出原文和所选工位的交付规则，套图加 `--series` 读取品牌锁。工位可选 main、detail、sku、model、video、reverse，可重复指定。

```sh
python -X utf8 scripts/read_sop.py a21 main detail --series
python -X utf8 scripts/read_sop.py a30 video
python -X utf8 scripts/read_sop.py a34 reverse video
python -X utf8 scripts/read_sop.py director-main main --series
python -X utf8 scripts/read_sop.py director-detail detail --series
```

没有 Python 时，直接读对应 JSON 的 `source_text` 或导演文件，加上 `references/_output-contracts.md` 通用与对应工位段。套图读 `references/_brand-lock.md`。原文包含完整上下文，提取字段只辅助检索，可能缺标题、漏规则或为空（如 a30）。不要按模板数组的第一项默认执行白底预处理。指定模型时按需看 `references/directors/tool-adaptation-main-image.md` 或 `references/directors/tool-adaptation-detail-page.md`，再读其指向的模型说明。

## 从规范写到成稿

- 先辨别原文阶段。输入表用于取信息，“你是一名…请生成一套提示词”用于指导你规划，验收和返修段用于检查。用户要成稿时，直接写镜头可见的内容，不把规划指令、示例品牌、空字段或“请再生成提示词”交给生图模型。仅当用户明确要复用母提示词时，保留其任务与格式指令。
- 原文决定适用的品类细节和硬约束，交付契约决定结构，用户指定范围优先于默认整套。只要一条纯提示词就只交一条，规划与验收内部完成。每张或每屏独立可复制，不依赖“同上”。静图按保真段 → 场景 → 主体 → 细节 → 用途 → 约束组织，细则见 `references/_prompt-slots.md`。需要示范时读 `references/writing-examples.md`。
- 逐条区分已确认、有依据、待补证、禁止。只写前两类能支撑的具体内容，外观不能证明容量、材质等级、疗效、认证、价格或性能。明确区分商品原有标识和后加文案，指定上图的文字逐字引述。用光源方向、表面纹理、真实接触影和取景距离替代“顶级、完美、8K”等空词。
- 平台首图、地区与人物披露要求按需查 `references/directors/platform-rules.md` 和 `references/_rules/aigc-disclosure.json`。区分库内建议和已核实的现行规则。未核实就标待核对，不声称已合规、已标注或已做成图检测。严格首图优先保守处理，纯白背景、主体完整、不加营销文字或无关道具。
- 套图在同一视觉组内逐字复用锁定项。白底首图与生活场景分组，共享外观；允许变化的 SKU 色、数量或指定动作从固定项移出。反推只继承获准的视觉关系，禁止继承竞品身份、标识、文案和商品参数。翻译仅改指定展示文字，不改商标、数字、单位和版式，辨不清的保留并标待核。
- 逐项核对数量、比例、画面禁项、证据、占位符和边界句。详情页相邻两屏要回答不同购买问题。视频检查时间轴连续、总时长相符、动作与运镜可执行。改稿只重写受影响部分，外观或证据更正同步所有涉及的图，换平台重核首图与规格。
