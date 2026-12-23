# 在自己的仓库里使用 FrameSprout

[项目首页](../README.md) · [English](../README.en.md) · [本地数值回归指南](REGRESSION.md) · [离线演示](demo.html) · [示例验收报告](example-report.html)

直接用浏览器打开源码包中的 `docs/demo.html` 就能试算。它使用一次真实验收生成的订单和用户样本，试算时固定这两张表，在浏览器中重新筛选、关联、汇总。修改 Python 门槛后再运行 CLI 会按新规则重新生成样本，两种操作的结果可能不同。

## 安装与目录

项目支持 Python 3.11 及以上版本，建议在独立环境中安装。以下以从 v0.4.2 工作区构建的本地 Wheel 为例（未公开发布），在制品所在目录运行；若用其他版本，请换成实际文件名：

```sh
python -m pip install "./framesprout-0.4.2-py3-none-any.whl[notebook]"
framesprout --version
```

从源码安装请参照[首页](../README.md)。Wheel 包含工具，源码包另含示例、测试和文档。缺少 `framesprout` 命令时，可以用同一解释器的 `python -m framesprout` 代替。如果当前环境还没有 pandas 或 Jupyter，安装扩展时需要从已配置的软件源或本地缓存获取这些依赖。

启动命令的目录是仓库工作目录。假设通常在仓库根目录运行 `python src/analyze.py`，那么相应命令是 `framesprout scan src/analyze.py`。CLI 不会自动遍历所有脚本。

| 命令或参数 | 使用方式 |
| --- | --- |
| `scan` | 静态推断、输出提议与证据。不会运行目标代码。 |
| `generate` | 包含静态推断，另生成模拟 CSV。不会运行目标代码。 |
| `check --trusted` | 在工作副本执行目标入口，需要先信任代码。 |
| `--json` | 让终端输出机器可读的 JSON。命令行参数解析错误仍由 argparse 报告。 |
| `--rows`、`--seed` | 每份输入 1 至 10000 行，默认 30 行。种子为 0 至 4294967295 的整数，默认 42。 |
| `--hints reviewed.json` | 只读加载明确指定的人工复核配置。 |
| `--include pkg/io.py` | 在 check 时额外复制一个本地 Python 文件，可重复使用。分析器只分析入口。 |
| `--timeout 120` | 整个执行进程的等待秒数，范围 1 至 3600。 |
| `--frozen` | 要求当前目录已有 `framesprout.json`。即使省略该标志，已有基线也会生效。 |
| `--draft` | 暂时不使用已有基线。明确给出入口和需要保留的参数。 |
| `accept` | 使用本次成功运行的目录新建基线。已有基线不会因该命令被覆盖。 |
| `record`、`pin`、`verify` | 从 v0.4.0 起提供的小输出数值回归流程：准备候选、人工确认并保存基线、复测。`record` 和 `verify` 会执行代码，需要显式 `--trusted`；`pin` 不执行用户代码，不加该参数。详见[回归指南](REGRESSION.md)。 |

## 看懂结果

每次运行单独写入 `.framesprout/runs/日期时间-随机后缀/`。终端会给出路径。

| 文件 | 用途 |
| --- | --- |
| `report.html`、`report.json` | 状态、来源位置、条件命中计数、运行检查和诊断。HTML 使用相对链接，日常查看请保留目录结构。 |
| `contract.proposed.json` | 入口、每表行数、种子、辅助文件、人工提示、推断结构和输出断言。 |
| `samples/` | 已生成的输入表和 `SYNTHETIC.md` 模拟数据标识。 |
| `project/` | 实际执行的副本及程序写出的相对路径文件。 |
| `schema.diff` | 出现结构变化时，展示基线到当前推断结果的差异。 |
| `hints.example.json` | 人工修订起点，动态路径里的 `REVIEW_PATH.csv` 是待替换占位。 |
| `AI-REVIEW.md`、`review.request.json` | 可选的 AI 复核说明和精简问题。分享前先检查内部字段、相对路径和诊断。 |

`review` 是可继续但建议核实的假设，例如合并后引用的列来自哪张表。`error` 需要先解决。退出码 0 表示请求的阶段完成，1 表示结构变化、运行或断言失败，2 表示未验证，例如参数、依赖或文件有问题、超时、取消或未授权。授权拒绝不等于业务数值回归。`scanned` 和 `generated` 都没有执行 Python 入口。

## 补充规则

例如，项目中有 `orders.csv` 与 `users.csv`，你希望明确 `city` 的归属、设置金额候选值，并检查打印的汇总至少有两行。在 [shop](../examples/shop) 目录创建 `reviewed.json`，内容如下。

```json
{
  "columns": {
    "users.csv": {
      "city": {"type": "string", "values": ["Northport", "Eastvale", "Lakeview"]},
      "user_id": {"type": "integer"}
    },
    "orders.csv": {
      "amount": {"type": "number", "values": [55, 100, 101, 125, 190]},
      "user_id": {"type": "integer"}
    }
  },
  "expect": [{"variable": "@display", "min_rows": 2}]
}
```

```sh
framesprout check main.py --trusted --draft --hints reviewed.json
```

- `type` 可选 `integer`、`number`、`boolean`、`string`、`date`。`values` 是允许生成的候选集合，每列最多 100 项。日期可使用 `"format": "%Y/%m/%d"`。格式化与比较以候选值为准，复杂日期解析需要在运行时再验证。
- 对于 `pd.read_csv(some_function())`，在报告指明的位置给出 `"paths": {"lookup.py:3": "parts.csv"}`。这只指定模拟表放在哪里，目标代码仍须自行解析到该相对路径。Notebook 位置如 `attendance.ipynb:cell 3:1`，单元格编号含 Markdown，从 1 开始。
- 仅在没有显式关联键时使用 `"joins": [{"left":"a.csv","right":"b.csv","on":["id"]}]`。对于这种隐式关联，左右推断出的同名输入列需要与已确认的键吻合。详见 [Notebook 复核配置](../examples/workshops/reviewed.json)。
- `expect` 会替代默认输出选择。可指定 `{"variable":"summary","min_rows":2,"columns":["city","total"]}` 或 `{"file":"dispatch.csv","min_rows":1}`。变量须为顶层 DataFrame 或 Series。`@display` 指最后一次捕获的表或序列，来自 print 或 Notebook 单元格结果。命名索引不计入列。结构检查要求有表头、逗号分隔的 UTF-8 CSV，最大 32 MiB；数值回归快照另有 2,000,000 字节及完整表大小限制，按字段文本比较。
- v0.4.2 本地开发版默认优先检查输出 CSV，其次是入口明确显示的表，再其次是最后的候选变量。无法确认显示输出时报告未验证，不用读入的原表代替。`check` 默认至少一行，`record` 的推断规则允许合法空表。重要项目建议通过 `hints.expect` 明确指定业务输出及其约束；排除生成扰动必须显式选择，见[回归指南](REGRESSION.md)。
- 配置是声明式 JSON。工具不会主动把数据交给 AI，也不自动加载 AI 的回答。需要帮助时，先检查提示包，再自行交给已有的 AI 工具，复核它返回的字段名、类型、值和路径后使用 `--hints`。

## 样本为什么能关联

1. 按 Python 语法树跟踪 `read_csv`、列选择、常见算术、改名与派生列。脚本记录行号，Notebook 还记录单元格。推断范围限于入口及可静态追踪的同文件函数。
2. 将关联键的等值关系合并为若干组，每组共用一列值。多个等值合并可以传递，同名键、异名键和多列键均有覆盖。
基础合成样本使用共同关联键值，默认不代表真实的一对多、孤立外键或缺失值比例；差分扰动单独覆盖某些异常。
3. 在边界附近、人工允许值以及由种子生成的候选中找出能满足条件的值。第一行优先同时命中支持的条件，候选允许时另放入不满足条件的对照行。找不到共同样本时停止并提示复核。
4. 在 `check` 阶段记录实际读取到的表、合并后的行数、指定输出的行数和列名检查。报告中的筛选计数来自输入候选逐条判断，不能代替 pandas 运行时的完整执行轨迹。

## 使用边界

- 输入限仓库内相对路径的普通 CSV。支持逗号、分号、制表符或竖线分隔，常用 UTF-8、GBK、GB18030、Latin-1 编码。无表头时写明 `names`。入口脚本上限 2 MB，Notebook 上限 20 MB。最多 64 份输入，每份 250 列，样本合计不超过 100 万个单元格。
- 适用直接比较、`isin`、`between`、部分同列或条件、简单与条件、`groupby`、`merge` 等。对同一输入的多个筛选按共同约束处理。互斥分支、复杂控制流、任意函数、`query`、`iloc`、复杂跨模块数据流和魔法命令可能无法分析。仓库模式可有限解析顶层同目录模块导入，详见[仓库模式说明](REPOSITORY.md)。遇到不支持的代码时，建议另写一个短小的演示入口。
- 静态分析可能遗漏操作。通过不会认证模型质量、真实分布、主键唯一性或业务结果。数据文件可能包含来自代码和配置的字面值，使用电子表格打开前请自行检查。
- `check` 会调用独立 Python 进程，Notebook 使用新内核。工作副本只预先放入声明的文件，环境变量经过筛选。运行的代码仍有主机权限，并可能执行网络和文件操作。超时控制不能约束任意代码。请勿在不受信任的代码上使用 `--trusted`。
- `accept` 会检查提议、入口和辅助文件的摘要是否变化，以减少误用旧运行结果的风险。不能防止人为伪造本地运行记录。源码、配置和运行目录都应来自可信位置。

## CI

[模板](framesprout.yml) 放在文档目录，默认不会运行。要将工具带入自己的仓库，先将经过审阅的 FrameSprout 源码放在 `tools/framesprout/`，使 `tools/framesprout/pyproject.toml` 存在。在仓库根目录成功建立并复核 `framesprout.json`，再按项目需求补充依赖安装步骤。

模板中检查命令为 `framesprout check --trusted --frozen`。只针对受信任的 `main` 分支，使用只读仓库权限，检出后不保留凭证。确认分支、代码和依赖来源可信后，仓库维护者可自行将模板放到 `.github/workflows/framesprout.yml`。不要把它改成执行陌生贡献者提交的代码。运行报告不自动上传。

完整小输出回归的可选模板见 [regression.yml](regression.yml)，使用 `framesprout verify --trusted`，说明见[本地数值回归指南](REGRESSION.md)。两份模板默认都只存放在文档目录，未启用远程工作流。

## 开发与测试

GUI 需要 Python 安装中的 Tcl/Tk（`python -m tkinter` 可检查）；缺少时请使用有 Tcl/Tk 的 Python 或 Windows 免安装版。没有 Tkinter 的测试环境会跳过相关 GUI 测试，不影响非 GUI 测试。

从源码根目录执行

```sh
python -m pip install ".[notebook,test]"
python -m pytest -q
python -m ruff check src tests
python -m ruff format --check src tests
```

用 `python -m pip install build` 安装构建前端，再运行 `python -m build --wheel` 即可生成本地 Wheel。具体测试环境和未验证范围见[测试记录](TESTING.md)。
