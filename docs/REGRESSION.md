# 本地数值回归测试指南

[首页](../README.md) · [仓库单地址模式](REPOSITORY.md) · [旧版结构检查](GUIDE.md) · [验证记录](TESTING.md)

`record`、`pin`、`verify` 用来检查**明确信任的分析代码**是否始终给出预期的完整小结果。它和远程单地址模式的受限回放不同，会实际运行原脚本或 Notebook 代码单元；只有显式提供 `--trusted` 才会运行本地代码。工作副本隔离文件位置和输入，不具备安全沙箱能力，代码仍可访问本机和网络。

## 一条最短流程

在项目平常运行分析的目录中，先审阅入口、它导入的辅助模块和需要安装的第三方依赖。下面以 `main.py` 为例：

```sh
framesprout record main.py --trusted
```

终端会打印一个 `.framesprout/runs/.../report.html`。打开报告，检查：

1. 每个 `case-XX` 的输入变化类型、模拟 CSV、合并行数和结果预览。
2. `candidate.json` 中的 `config` 与完整 `expected` 表。预览只显示前几行，审核和后续比较使用完整的小表。
3. 入口的推断是否正确。需要固定字段、关联或输出时，用 `--hints reviewed.json`；规则语法见[基本使用指南](GUIDE.md)。

确认这些合成结果符合业务预期后，才保存为测试：

```sh
framesprout pin .framesprout/runs/实际运行编号
framesprout verify --trusted
```

`pin` 只接受 `record` 生成的稳定候选，核对候选文件 SHA-256、每组输入字节及入口/辅助文件指纹，然后新建 `framesprout.cases.json`。已有 JSON 不会被覆盖，只选一部分用可重复的 `--case case-02 --case case-03`。`pin` 是你对候选基线的明确确认；`record` 自己不会把候选变成长期测试。

`verify` 读取 `framesprout.cases.json`，在每组样例的独立工作副本中实际运行两次，逐项比较审核过的完整输出。它不会修改入口、CSV、套件或原工作区。`--json` 输出同一份结构化结果。

## 比较规则

默认比较完整表的值，不把预览当作结果。

- 每个输出最多 2000 行、250 列、10000 个单元格，单个冻结表 JSON 不超过 384000 字节。超过预算、未产生输出或无法冻结为标量表时是“未验证”。
- 无分组键的无序输出按行内容归并后比较，行顺序不单独构成失败。除默认的位置 `RangeIndex` 外，非默认索引（包括无名字的整数分组或 `value_counts` 类别索引）会保留为分组键；若索引名与数据列重名，会增加 `_index` 后缀避免丢失。默认位置索引本身不作为业务键。
- 汇总或排名需要人工确认语义。`--key group`（可重复）显式指定分组列；`--ordered` 把行位置作为结果的一部分。排序后的表格若希望检查次序，应加 `--ordered`；模型预测若有稳定顺序要求，也可使用它。
- 数值列默认必须相等。浮点计算可使用有限的非负 `--atol 0.01` 指定绝对容差，`null`、字符串、布尔值与数值仍严格区分。
- `verify` 的 `0` 表示全部一致，`1` 表示程序成功运行但输出结构/行数/值出现明确差异，`2` 表示无法验证。缺依赖、超时、重复执行不稳定、源码被改、输入指纹错误或输入列/格式漂移会阻断并标为未验证。
- 输入漂移检查只关心已保存 CSV 的编码、分隔符、表头和列集合。筛选条件或领域推断文本可以更新，新必需列会触发 `schema.diff` 并停止运行。

## 输入与辅助文件

默认由静态推断生成每表指定行数的合成数据，再用正常、重复记录、空值、关联失败、筛选边界、边界附近和范围外数值等扰动形成候选。`--rows` 最大 1000，`--cases` 包含正常样例在内最多 20 组。每个样例要在两份全新工作副本得到一致结果才会进入候选。

已有或人工准备的可移植合成输入可显式提供：

```sh
framesprout record main.py --trusted --samples reviewed-samples --key city --ordered --atol 0.01
```

`reviewed-samples/` 必须包含推断所需的每个相对 CSV 路径，文件合计不超过 4 MB。保存后的 JSON 内嵌每组输入的完整文本和 SHA-256；复测不依赖工作区里原来的样例目录，也不读取项目中的真实数据文件。

入口若导入本地辅助模块，只有用可重复的 `--include` 明确列出的文件才会被复制到运行副本：

```sh
framesprout record main.py --include helpers/load.py --include helpers/rules.py --trusted
```

辅助文件本身超出静态解析范围，必须由作者审阅。项目所需其他第三方包要提前安装在执行 FrameSprout 的同一个 Python 环境；工具不会安装依赖。缺失模块返回未验证，不会把它误报为数值回归失败。

## 修改代码后

直接再次运行：

```sh
framesprout verify --trusted
```

若计算结果符合新预期，先把代码改动的意图写清楚，再生成新的审核基线。推荐保存到新的套件文件，避免悄悄改写原基线：

```sh
framesprout record main.py --trusted
framesprout pin .framesprout/runs/新的记录编号 --suite framesprout.cases.v2.json
framesprout verify --trusted --suite framesprout.cases.v2.json
```

两份套件都审核完后，再把新版作为 `framesprout.cases.json` 纳入版本管理。也可以手工修订 JSON 中的 `cases[].expected`：`verify` 会严格校验表结构、键、顺序设置和每个输入文件的 SHA-256，再按修改后的期望值比较。源码指纹是基线元数据，手工改期望不会改写它，因此长期更新更推荐重新 `record → pin`。不要把自动生成的新结果直接复制成期望值。

## 可选 GitHub Actions 模板

[regression.yml](regression.yml) 是可选示例，本仓库没有把它放进 `.github/workflows` 自动启用。下游仓库先确认代码、套件和依赖都可信，再把已审阅的 FrameSprout 源码或内部制品放在该仓库的 `tools/framesprout/`，补充项目依赖安装步骤，然后把模板复制为 `.github/workflows/framesprout-regression.yml`。

模板只在 `main` 推送和手动触发时运行，使用只读权限、固定提交号的官方 Actions、禁用 checkout 持久化凭证，并执行 `framesprout verify --trusted`。不要添加 `pull_request` 触发器来执行外部贡献提交的 `--trusted` 代码或修改后的套件。标准 GitHub 托管运行器对公开仓库通常免费，私有仓库超出套餐分钟数、存储或使用更大运行器可能产生费用；启用前请按自己的账户核对外部计费规则。

本版仅在本地验证模板结构，未替任何仓库启用或运行远程工作流。
