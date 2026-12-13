# 电商视觉提示词技能调研与改动依据

2026-12-13 · 本地基线 630cbe7 · 研究范围为公开 GitHub 源文件。沿商品证据、多图编辑、详情页、SKU 计划、技能评测五条线检索。排除本项目同名历史版本，按能否直接改善中文提示词交付筛选。未执行外部项目代码，也未对各项目生成的成图作排名。

## 八个对照项目

链接固定到所查版本。日期为 GitHub 返回的该分支提交日期，反映快照时间，无法据此判断维护承诺。许可按所读目录或仓库核对，未识别许可的项目只研究流程。以下全部采用本地独立表述和实现。

| 项目与证据 | 快照及许可 | 值得采用的设计 | 兼容性及取舍 |
|---|---|---|---|
| [gpt-img-2 商品工作流](https://github.com/gpt-img-2/gpt-image-2-ecommerce-skill/blob/88aa975b4821309d5b8bb8280e21619dac907a22/docs/zh/ecommerce-product-workflow.md) | 07-16 · MIT | 视角变化受已有照片约束，商品结构需要证据 | 直接用于多角度冲突处理。保留本项目纯描述输入，避免一律要求上传照片 |
| [EcomImageLab 写作及验收标准](https://github.com/ecomimagelab/ecommerce-gpt-image-prompts/blob/6f63eadc6a1ac594a6304e9a3e1eb3e201812d58/docs/PROMPT_AUTHORING_STANDARD.md) | 07-30 · 文档 CC BY 4.0 | 商品编辑与概念设计分开，变体独立出图，核对宣传依据 | 引入单款与总览分别核对。保留既有证据与保真评分流程，无需再建提示词库 |
| [WatchaAI 详情页工作流](https://github.com/WatchaAI/e-commerce/blob/76abddb8988f87c0995f1ae79af273717c266ec8/商品详情页skill/ecommerce-detail-page-workflow/SKILL.md) | 07-08 · 未识别仓库许可 | 把商品图、商品信息与参考屏数分别处理 | 仅在按参考拆屏时数模块。跳过强制精修和逐阶段确认，减少纯文案任务往返 |
| [T-Chen-CN 交付模板](https://github.com/T-Chen-CN/ecommerce-product-listing-skill/blob/f2ec9826623d61b391796751caea76d1e271bd07/OUTPUT_TEMPLATE.md) | 07-17 · 未识别仓库许可 | 先对齐清单、变体和合计，再生产 | 复用本地五列 SKU 规划，不引入生成任务调度、批量上传或外部服务 |
| [saibodafu 工作流路由](https://github.com/saibodafu/e-commerce-skill/blob/abfbb2991a36389978af916b4451e24cb25f1ba0/commands/ecommerce.md) | 06-22 · 未识别仓库许可 | 区分内容策划与单屏视觉执行 | 保持局部修改范围，已有文案直接进入该屏。HTML 原型、拼长图超出目标 |
| [OpenAI imagegen](https://github.com/openai/skills/blob/49f948faa9258a0c61caceaf225e179651397431/skills/.system/imagegen/SKILL.md) | 06-24 · 技能目录 Apache-2.0 | 图片编号、编辑区域、允许修改与保持项 | 高度适配多源参考，只借鉴输入表达。用户要提示词时不调用生成服务 |
| [Anthropic skill-creator](https://github.com/anthropics/skills/blob/c82f95bc9d46711013adb11f692bcd915f559ce0/skills/skill-creator/SKILL.md) | 12-04 · 技能目录 Apache-2.0 | 用真实任务和可观察结果检验，分开触发与行为 | 利用现有评测目录。此次未做多轮随机对照，不宣称质量提升百分比 |
| [Promptfoo JSON 断言](https://github.com/promptfoo/promptfoo/blob/0.124.1/src/assertions/json.ts) | 采用仓库锁定的 0.124.1 · MIT | 对结构化返回使用 JSON Schema | 不升级依赖。长度和重复由程序检查，色款与数量语义交给量表判定 |

## 从本地故障到验收

1. **原文模板和成稿冲突。** a13 在资料不足时提供占位写法，旧 q2 要求直接出图时也保留占位。现在按交付类型区分，模板保留变量，成稿留空对应版位。原始 34 篇均未改写。
2. **组合任务重复加载。** 基线每次读一篇，读两篇就重复交付要求和品牌锁。现在用 a26 sku --also a25 --series 依次取颜色和件数规范。重复编号按首次出现顺序合并，任何一篇与所有工位都不匹配则整次报错，避免只交付前半段。
3. **读取时遗漏范围限制。** 旧版把单条交付例外写在输出契约序言，脚本只取二级标题下的指定段落。现放入通用段，包含导演路径。只选一屏时不展开整套。
4. **抽检绕过实际入口。** 旧构造器只取 source_text，改动技能正文也不影响模型输入。现在用同一 Python 读取器组装，新增 q4 配对及总览、q5 冲突版本、q6 导演单屏。评分规则与生成输入分离。更完整的上下文会增加在线抽检的输入长度，6 例也会增加调用量。

## 复验与边界

在仓库根目录运行以下命令。可独立复制 skills/ecom-prompt-sop 目录执行读取，不需要 Node。Node 只用于仓库评测。

~~~sh
python -X utf8 evals/test_read_sop.py
node --test evals/test_quality.js
python -X utf8 evals/check_cases.py
python -X utf8 evals/offline_trigger.py
python -X utf8 tools/atomize.py check
python -X utf8 tools/lint_skills.py
~~~

另做一次独立文本试跑。输入为米色两只装、松绿三只装及双色各一只的总览，要求方形白底无新增文字。返回三条，画面件数分别为 2、3、2，三条保留白色圆标与同色旋盖。该样本验证了具体输出，无法推断一般成功率。离线路由只评主路径，组合检索由读取器测试覆盖。在线模型评分、真实渲染与平台审核均另计。