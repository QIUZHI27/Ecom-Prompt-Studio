# 正样本语料库

这里的 `entries.jsonl` 是随技能分发的公开样例。工具只读这份文件。个人提示词和图片路径默认写入用户私库，不随技能包发布。下列命令均在完整工具包根目录运行。

## 私库位置

运行 `python tools/corpus.py health` 可查看当前私库路径、条数和索引状态。设置环境变量 `ECOM_PROMPT_HOME` 后使用其下的 `corpus/`。未指定时按系统选择目录。

| 系统 | 默认目录 |
| --- | --- |
| Windows | `%LOCALAPPDATA%/Ecom-Prompt-Studio/corpus/` |
| macOS | `~/Library/Application Support/Ecom-Prompt-Studio/corpus/` |
| Linux | `$XDG_DATA_HOME/ecom-prompt-studio/corpus/`，未设置时使用 `~/.local/share/ecom-prompt-studio/corpus/` |

同一用户下的项目默认共用私库。需要隔离客户资料时，为每个项目指定不同的 `ECOM_PROMPT_HOME` 或显式传入 `--db 路径`。独立 SQLite 库只检索自身。文件以明文保存在本机，导出或分享前检查提示词和图片路径。

## 录入和检索

```bash
python tools/corpus.py add --title "保温杯 Amazon 白底首图" --prompt-file prompt.txt --subject 保温杯 --platform amazon --category 百货杯壶 --scenario 首图 --score 8 --tags 白底,首图
python tools/corpus.py search --query "保温杯 白底主图" -n 3
python tools/corpus.py search --query 白底 --subject 保温杯 --category 百货杯壶 --scenario 首图 --json
python tools/corpus.py fewshot --query "保温杯 白底" -n 2
```

录入时需提供标题和完整提示词文件，其余参数选填。建议填写商品名、品类和场景。平台匹配、标签重合和 1–10 分的人工评分会影响排序。

`list`、`search`、`fewshot` 默认合并私库和公开样例。同一编号只显示私库那条。查询“保温杯 白底主图”这类简单组合时，先检查商品名，再按相关性排序。“白底 主图”这类纯画面要求可以跨品类检索。

复杂查询请用 `--subject` 明确商品。已填写主体时核对名称，旧记录在标题、标签或正文中查找连续的商品名。`--category` 和 `--scenario` 只选完全匹配的记录。没有符合约束的样例时返回退出码 1。引用范例时仅借鉴结构，不照搬商品和卖点。

## 从旧版迁移

先核对预览中的来源路径及新增数量，再执行带 `--apply` 的命令。

```bash
python tools/corpus.py migrate
python tools/corpus.py migrate --apply
python tools/corpus.py health
```

默认来源为技能目录中的旧 `entries.jsonl`，也可在 `migrate` 后指定其他 JSONL 路径。旧文件丢失或损坏时，用 `migrate --legacy-db` 只读预览旧目录的 `.entries.sqlite3`，核对后加 `--apply`。迁移保留原文件、编号和扩展字段。同编号同内容会跳过，编号相同但内容不同时整批取消。旧目录若仍有个人记录，请在发布前核对私库和备份，确保公开文件只含可发布样例。

## 检查和恢复

私库的 `entries.jsonl` 与 `.entries.sqlite3` 同步。文件变动通过 SHA-256 识别。首次使用允许空文件，已有数据后遇到空白、丢失或损坏会停止同步。有效变更另存上一版到 `previous.jsonl`。

| 命令，前缀均为 `python tools/corpus.py` | 用途 |
| --- | --- |
| `health` | 只读核对 JSONL、SQLite 和索引条数，异常时返回 1 |
| `reindex` | 已核实私库 JSONL 正确时，从它重建索引 |
| `export-jsonl --last-good` | 输出上次已提交的 SQLite 记录。请重定向到新文件，避免覆盖原件 |
| `recover` | 预览用已提交记录恢复，显示条数和摘要 |
| `recover --previous` | 改为预览独立保存的上一版 |

给 `recover` 或 `recover --previous` 加 `--apply` 才会执行。现有内容不同时，先保留当前文件的逐字节副本 `before-recovery-*.jsonl`，再恢复并重建索引。恢复后再次执行 `health`。如怀疑误删了部分有效记录，先预览恢复，暂缓普通检索和录入，避免把仍能解析的文件同步到索引。

## 维护约定

- 只收**真实出过图且机检或人工验收过**的提示词，构想中的不收。
- 同一平台、品类、场景最多留 2-3 条，多了挤占上下文且检索会互相稀释。
- 评分低于 5 的定期清掉，或者用改写后的版本替换。
- 平台或品类规则变了，先查语料里有没有过期样本，过期就删。
