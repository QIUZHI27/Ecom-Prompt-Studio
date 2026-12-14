# 后端优化与复验记录

2026-12-14 · 基线 `e63c65d` · Windows 本地工作区 · Python 3.12.10

本项目通过 Python CLI 提供检索、校验、语料存储、图片验收和打包功能。单独安装的技能仍可只用 `scripts/read_sop.py` 读取规范。保留原有 JSON、JSONL 和 ZIP 格式，未增加第三方运行依赖。

## GitHub 实现对照

按版本读取公开源码，独立实现本项目需要的部分。发布记录用于判断维护活跃度，不能保证今后的维护周期。

| 参考代码 | 许可与维护信号 | 本地取舍 |
|---|---|---|
| [Click 8.2.1 文件写入](https://github.com/pallets/click/blob/8.2.1/src/click/_compat.py#L392-L467) | [BSD-3-Clause](https://github.com/pallets/click/blob/8.2.1/LICENSE.txt)，[2026 年仍有发布](https://pypi.org/project/click/) | 采用同目录临时文件和替换操作。现有 argparse 已覆盖命令解析，复用它可以保留历史参数和退出码。ZIP 额外等待解压自检成功才替换。 |
| filelock 3.18.0 的 [Windows](https://github.com/tox-dev/filelock/blob/3.18.0/src/filelock/_windows.py#L17-L46) 与 [Unix](https://github.com/tox-dev/filelock/blob/3.18.0/src/filelock/_unix.py#L37-L64) 后端 | [该版本 Unlicense](https://github.com/tox-dev/filelock/blob/3.18.0/LICENSE)，[2026 年仍有发布](https://pypi.org/project/filelock/) | 文件替换会改变被锁对象，故锁定单独的文件。用标准库覆盖单机同步写入，不引入异步、递归或分布式锁。 |
| [jsonlines 4.0.0 逐行解析](https://github.com/wbolster/jsonlines/blob/4.0.0/jsonlines/jsonlines.py#L307-L345) | [BSD，4.0.0 于 2023 年发布](https://pypi.org/project/jsonlines/4.0.0/)，[发布间隔较长](https://pypi.org/project/jsonlines/) | 按物理行解码并附带行号报告失败。业务层仍需重复 ID、标签类型和评分检查，故与 lint 共用本地读取器。 |

## 复现与行为变化

| 原有问题 | 新行为 | 验证位置 |
|---|---|---|
| 缺少平台时指定的槽位文件被跳过，子进程编码差异可能导致空输出 | 同进程调用文本与规则函数。参数、文件、数据错误有非零退出码。保留原有输出字段并增加结构化结果 | `Commands` |
| 并发录入丢记录，损坏行会被静默丢弃，无关样本也能靠评分命中 | 持锁执行读取、编号、写入。等待上限 10 秒，退出进程释放锁。保留锁文件以避免并发时打开不同对象。按内容召回，使用堆选前 N 条 | `Corpus` |
| 旧机械层缓存可覆盖最新原文，两个索引偏离原子时检查仍通过 | 当前原文与语义层、路由索引共同决定输出。先重算全部内容，再逐文件更新，检查时复算并对照所有字段 | `AtomBuild` |
| 前景只有一个像素时越界，空 OCR 响应被误判成无字，评分卡能跨图复用 | 行列计数替代坐标排序，额外计数空间随宽高之和增长。只有明确返回 NONE 才确认无字。严格模式阻断跳过项，评分卡按单图路径核对 | `Review` |
| 目录内临时文件被打包，验证失败时已有 ZIP 已经被替换 | 文件级清单排除未列出的文件，先验候选包再替换。新增运行文件需同步维护 `REQUIRED_IN_ZIP` | `Packaging` |

## 本机性能对照

两份独立临时目录分别使用基线和改后代码及各自的规则文件。设置 `PYTHONUTF8=1` 让旧版的子进程也统一编码。输入文件内容为 `保温杯白底，无水印` 与 `{"subject":"保温杯","constraints":["无水印"]}`。每轮交换新旧版本的先后顺序，各预热一次后各测 15 次。用 `time.perf_counter()` 计时，包含启动解释器和捕获输出，逐次验证两项退出码与规则结果。

~~~sh
python -X utf8 tools/cli.py validate-prompt --file p.txt --slots s.json --platform amazon --scenario 首图
~~~

| 版本 | 中位数 | 最小值 | 最大值 |
|---|---:|---:|---:|
| e63c65d | 116.99 ms | 114.61 ms | 125.40 ms |
| 改后 | 43.35 ms | 42.39 ms | 46.15 ms |

该样本中位耗时下降 62.9%。测量针对单次本地 CLI 调用，无法据此推断在线模型、OCR、图片生成质量或多机吞吐量。

## 首轮复验命令和边界

~~~sh
python -X utf8 evals/test_backend.py -v
python -X utf8 tools/lint_skills.py
python -X utf8 tools/atomize.py check
python -X utf8 evals/test_read_sop.py
python -X utf8 evals/check_cases.py
python -X utf8 evals/offline_trigger.py
node --test evals/test_quality.js
python -X utf8 tools/gen_fixtures.py --verify
python -X utf8 tools/package_skill.py --selftest
~~~

- 仅在本地磁盘验证 Windows 写锁。Unix 分支由 Linux CI 运行，未核实共享目录或同步盘行为。语料新增仍需读取并重写整个 JSONL 文件，大规模写入需另行评估。
- 每个文件单独原子替换。构建时中途断电或磁盘错误可能留下不同代的文件，恢复后运行 `atomize.py check`，核对原文再执行 `merge`。构建期间应避免并发编辑原文。
- 图片测试使用合成夹具与模拟响应。评分卡按解析后的路径匹配，同路径覆盖图片需要重新评分。未向外部模型提交图片或提示词。

## 后续实现与代码对照

在上述版本上增加 SQLite、图片摘要与持久任务队列。此节更新首轮有关存储和评分卡的边界。沿用标准库，未引入第三方运行依赖。

| 项目与源码 | 许可证与维护 | 采用方式 |
|---|---|---|
| [sqlite-utils 3.38](https://github.com/simonw/sqlite-utils/blob/3.38/sqlite_utils/db.py#L2413-L2485) | [Apache 2.0](https://github.com/simonw/sqlite-utils/blob/3.38/LICENSE)，[2026 年有发布](https://pypi.org/project/sqlite-utils/) | 用 [SQLite FTS5](https://www.sqlite.org/fts5.html) 的虚拟表与 MATCH 召回候选。预先切分中文单字和双字，继续使用项目的标题、标签、正文和平台权重。主表和倒排索引同事务写入。 |
| [Huey 2.5.3 SQLite 存储](https://github.com/coleifer/huey/blob/2.5.3/huey/storage.py#L675-L717) 与 [失败重试](https://github.com/coleifer/huey/blob/2.5.3/huey/api.py#L460-L477) | [MIT](https://github.com/coleifer/huey/blob/2.5.3/LICENSE)，[2026 年有发布](https://pypi.org/project/huey/) | 本地单执行器，使用 [BEGIN IMMEDIATE](https://www.sqlite.org/lang_transaction.html) 领取任务。执行期间不持有写事务，结束时同一事务更新状态及尝试记录。仅接受本项目命令，无需启动额外服务。 |
| [CPython hashlib](https://github.com/python/cpython/blob/v3.12.10/Lib/hashlib.py#L195-L246) | [PSF 许可证](https://github.com/python/cpython/blob/v3.12.10/LICENSE) | 按 1 MiB 分块流式读取图片原始字节。令摘要独立于路径和文件时间，同时保留路径核对。 |

### 补充验证

运行 `python -X utf8 evals/test_storage_queue.py -v`。测试覆盖默认库与 JSONL 同步、检索排序、独立库事务回滚、FTS5 缺失回退、评分卡迁移及单像素变化、重复入队、执行器锁、超时与恢复。安装包解压验证会在临时目录重建语料索引并执行两条示例任务。

### 一致性和边界

- 默认模式保留 JSONL，兼容原有编辑和打包流程。SQLite 事务提供库内原子性，JSONL 在数据库提交前单文件原子替换。若替换后进程退出，下一次访问按 JSONL 重新同步。独立库只在显式导入时读取 JSONL。
- 对新卡使用 `--template --image`，对自动验收使用 `--require-hash`。绑定仅能核对字节一致性。原卡与图片同时被替换时，摘要不能证明审阅人身份。旧卡无哈希时仅核对路径，保留原流程。
- 队列按 ID 跳过已完成项。恢复时未提交结果的任务可能再次执行。显式开启在线 OCR 后，重试可能重复计费。使用本机磁盘，避免多个主机共用同一队列。
