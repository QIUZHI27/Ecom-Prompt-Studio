# 离线评测

GitHub Actions 的 `skill-eval` 在 Windows 和 Ubuntu 上执行离线检查。所有自动测试均在本地进程内判定结果，无需模型凭据。图片相关工具的自测使用 Pillow、合成样本和模拟响应。

## 运行检查

以下清单面向源码仓库，在根目录用 Python 3.12 执行。下载版完整工具包仅包含下表的前两条检查和各工具自测。运行 `python tools/package_skill.py --selftest` 可在临时目录构建两种包并验证安装后的入口。独立技能包仅包含技能和许可。

| 命令 | 校验内容 |
|---|---|
| `python tools/lint_skills.py` | 技能描述、文件引用、规则索引与内容约束 |
| `python evals/check_cases.py` | 用例编号、输入、路径及对应的原子文件 |
| `python evals/offline_trigger.py --selftest` | 触发判据能否区分正例、负例和执行路径 |
| `python evals/offline_trigger.py --verbose` | 逐条对照技能、路径和原子编号，列出判定依据 |
| `python evals/test_read_sop.py` | 读取原文、交付工位、组合输入、品牌锁和错误参数 |
| `python evals/test_archive_revision.py` | 多文件归档、版本递增、冲突检测和异常回退 |
| `python evals/test_backend.py` | 后端命令、语料、图片检查和打包 |
| `python evals/test_storage_queue.py` | 分词与排序、SQLite、评分卡和队列恢复 |
| `python evals/test_corpus_private.py` | 公开样例与私库、暂存校验、失败回滚、旧语料迁移、跨品类检索 |
| `python evals/test_batch_revision.py` | 批次与版本、并发中断、失效领取、只读状态、联网授权和重试 |
| `python evals/test_archive_recovery.py` | 子进程强制退出、续跑、回退和人工改动保护 |
| `python evals/test_policy.py` | 平台与场景组合、跨命令一致性、模拟 OCR |
| `python evals/test_release.py` | 两种发布包的范围、默认私库隔离和未审核样例拦截 |

完整命令见 [静态检查工作流](https://github.com/QIUZHI27/Ecom-Prompt-Studio/blob/main/.github/workflows/skill-eval.yml)。离线路由使用技能描述、关键词和结构化索引，结果只反映规则对这些输入的匹配情况。成图质量需要单独检查。

## 后端性能复测

在源码根目录运行 `python -B -X utf8 evals/benchmark_backend.py`。脚本在临时目录生成清单和语料，验证去重、命中编号、分数、历史顺序、上一版文件和索引。每项计时包含命令行启动。默认预热 1 轮、测量 5 轮，输出每轮毫秒数、中位数和脚本摘要。

如需对比两个版本，使用 `python -B -X utf8 evals/benchmark_backend.py --baseline ../baseline --rounds 7 --workers 4`。将 `../baseline` 换成另一份受信任的完整源码目录。脚本会实际执行两份源码中的命令，交替测量新旧版本，并在当前版本额外测试并发。比较串行结果时看两边的 `execute_40_w1`。这项基准只用于本机复测，离线 CI 不按墙钟耗时判定通过与否。

## 维护路由用例

1. 在 [cases.json](cases.json) 添加唯一编号、`input` 和 `expect`。
2. 在 [用例对照表](../tools/trigger-cases.md) 对应分组添加同一编号和输入。
3. 用 `python evals/check_cases.py` 检查两边是否一致，再运行 `python evals/offline_trigger.py`。

命中本技能时，`expect.skill` 为 `ecom-prompt-sop`。指定 SOP 的路径为 `atom`，同时填写原子编号，如 `a21`。导演流程用 `director`，越界请求用 `none`，这两类均省略原子编号。用例 20 和 23 分别覆盖普通白底主图与点名 02 号 SOP 的请求。

## 可选的真实引擎检查

`python evals/real_trigger.py --dry-run` 仅列出用例。持续集成只运行 `--selftest`，使用脚本内置样例验证结果解析。主动传入 `--engine` 才会将用例发送给指定引擎，具体费用取决于该引擎。
