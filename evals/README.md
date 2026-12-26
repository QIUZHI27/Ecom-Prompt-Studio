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
| `python evals/test_release.py` | 两种发布包的范围、私库隔离、版本标签、校验清单和打包失败保护 |

完整命令见 [静态检查工作流](https://github.com/QIUZHI27/Ecom-Prompt-Studio/blob/main/.github/workflows/skill-eval.yml)。离线路由使用技能描述、关键词和结构化索引，结果只反映规则对这些输入的匹配情况。成图质量需要单独检查。

## 标签发布与演练

在 GitHub 的 [Release 工作流](https://github.com/QIUZHI27/Ecom-Prompt-Studio/actions/workflows/release.yml) 选择 **Run workflow**，填入形如 `v3.5.1` 的版本号即可演练。手动运行只测试和打包，产物在该次运行的 Artifacts 中保留 7 天。也可以从仓库根目录运行以下命令。

```bash
gh workflow run release.yml --ref main -f tag=v3.5.1
```

正式发布时，先把代码、双语说明和 CHANGELOG 提交到目标版本。下面以 `v3.5.1` 为例，请替换为未使用的正式版本号，确认当前提交后单独推送该标签。

```bash
git tag -a v3.5.1 -m "ecom-prompt-sop v3.5.1"
git push origin refs/tags/v3.5.1
```

1. 新建的 `v主版.次版.修订号` 标签触发发布。三个数字段不带多余的前导零。普通分支、预发布后缀、移动或删除标签均不会发布。
2. Windows 和 Ubuntu 复用 `skill-eval` 的全部检查。两端都通过后，打包任务才会从该提交的白名单文件生成完整包和独立技能包，解压试跑并生成 `SHA256SUMS.txt`。临时副本按标签更新下载链接、工具手册标题和 `toolkit_version`，保留接口自身的版本和历史记录，不回写仓库。
3. 只有发布任务有写权限。它重新核对两份 ZIP 的摘要和远端标签指向，发布标题为 `ecom-prompt-sop v3.5.1` 的正式版，再下载三份附件逐字节复核。发布使用 GitHub 自带的令牌，无需配置个人令牌。

测试或打包失败时，先查看失败任务的日志。临时故障可重跑该次工作流。需要改代码时，用包含修复的新版本标签发布。若下载复核失败，先核对已有 Release 和附件，流程不会覆盖同名正式版。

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
