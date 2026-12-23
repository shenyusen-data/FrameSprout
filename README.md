# FrameSprout

**给缺少 CSV 的 pandas 项目补模拟数据，找出值得复核的数值差异，并把确认过的结果变成可重复的自动化测试。**

从一个公开 GitHub 仓库地址开始，FrameSprout 会找出 pandas 脚本和 Notebook，推断缺失表的列、关联键和筛选条件，生成能相互匹配的模拟数据并做受限回放。它还能用同一组合成输入做小型“差分审计”，把可疑变化缩小到一两行再给出证据；在明确授权的本地项目里，则可以把完整小输出保存成回归测试，以后每次改动后自动复跑。

[English](README.en.md) · [本地回归测试指南](docs/REGRESSION.md) · [仓库模式与限制](docs/REPOSITORY.md) · [基本使用指南](docs/GUIDE.md) · [验证记录](docs/TESTING.md) · [可选 GitHub Actions 模板](docs/regression.yml)

## 0.4.x · 从补数据到数值回归

**版本选择：** 本工作区为 **v0.4.2 本地开发版，未发布**。公开稳定版是 [v0.4.0](https://github.com/shenyusen-data/FrameSprout/releases/tag/v0.4.0)；[v0.4.1 预发布](https://github.com/shenyusen-data/FrameSprout/releases/tag/v0.4.1) 是单独的历史构建，不包含本轮改动。下面的 v0.4.0 下载链接适合需要稳定版的用户。

Windows EXE 只提供仓库模式，不提供本地数值回归命令。要使用本轮的 `record / pin / verify`，请从此工作区本地安装 Python CLI；运行 Notebook 需要 `.[notebook]`，运行脚本需要 `.[runner]` 及脚本自身依赖。下载预发布时请在同一发布页用 `SHA256SUMS.txt` 核对相应手动上传的文件；GitHub 自动生成的 “Source code (zip/tar.gz)” 不是那份手动打包的源码包。

| 你想回答的问题 | 怎么用 | 得到什么 |
| --- | --- | --- |
| 这个缺数据的仓库能不能先跑起来看看？ | `framesprout https://github.com/作者/仓库 --open`，或打开 Windows 版粘贴地址 | 缺失 CSV 的模拟样本、逐步回放结果、卡住的位置，以及网页报告 |
| 改一行代码或某条记录异常后，哪些计算结果会变？ | 上面的单地址命令会自动做同版扰动和两版对照，也可加 `--base-ref`、`--base-archive` | 标为“待复核”的差异、前后合计与分组变化、能稳定复现的缩小样例 |
| 怎样防止已经确认的分析结果无意改变？ | `record → 审核 → pin → verify` | 保存在项目里的自包含 JSON 用例、每次改动后的通过/失败/未验证结果 |
| 每次推送都自动复测？ | 将[可选模板](docs/regression.yml)加入自己信任的下游仓库并配置依赖 | GitHub Actions 中复跑已审核的数值测试 |

Windows 用户可从 [v0.4.0 发布页](https://github.com/shenyusen-data/FrameSprout/releases/tag/v0.4.0) 下载 [FrameSprout.exe](https://github.com/shenyusen-data/FrameSprout/releases/download/v0.4.0/FrameSprout.exe)。程序未签名，校验值见发布页。双击打开，粘贴公开仓库首页地址，按回车。也可以点 **试跑示例** 或 **选择本地 ZIP**。桌面版内含 pandas 和 scikit-learn。结果保存在个人主目录下的 `FrameSprout/.framesprout/runs/`，每次使用新目录。

使用命令行时，在本项目根目录执行一次 `python -m pip install ".[runner]"`。之后从任意要保存报告的目录运行

```sh
framesprout https://github.com/ISHANT-KB/vehicle-sales-analysis --open
```

程序会打印报告路径，也可以自动打开当前目录下 `.framesprout/runs/` 中最新的 `report.html`。公开仓库后续更新可能改变结果；要固定版本，可加 `--ref 分支、标签或提交号`。

**默认采用受限回放。** 工具只计算明确支持的表格、图表和分类操作，不直接执行陌生 Python，也不安装仓库依赖。遇到不支持的语句会给出代码位置或复核提示。全程无须 API 密钥。希望执行审阅过的原始入口时，请阅读[仓库模式与执行边界](docs/REPOSITORY.md)。

### 网页报告新增什么

- **同版输入扰动。** 对同一入口生成重复记录、空值、无法关联的键、筛选边界、边界附近值和范围外数值，逐个与正常合成输入比较完整小输出及图前分组指标。只有同时看到可疑操作、数值确实变化、重复运行稳定，并且缩小到 1–2 行仍能复现，才保存为“待复核”线索。
- **同仓库多入口对照。** 当两个入口读取同一张规范路径的模拟表时，用同一份数据比较它们各自可得到的 `value_counts`、分组聚合或完整输出，帮助定位清洗脚本与 Notebook 或分析脚本之间的差异。
- **两版代码对照。** 自动通过 GitHub 官方只读接口查看入口文件历史，跳过仅注释、文档或展示文字变化，下载最近一次计算相关变化的父提交快照；也可用 `--base-ref` 或 `--base-archive` 明确指定旧版。两边使用同一组合成输入，报告给出变化的分组、前后行数与合计。
- **证据可下载。** 报告里的差异会附上缩小后的输入 CSV、必要时的正常对照输入、变化位置和复现条件。它呈现的是模拟回放得到的待复核线索，不能替代真实数据审计或证明作者写错了代码。

同版扰动、同仓对照和两版对照都受 30 秒、360 次探测及输出大小等预算限制；模型训练、任意第三方库和不支持的图后操作不在数值对照范围。详尽的适用边界、退出码和选项见[仓库模式与限制](docs/REPOSITORY.md)。

## 把确认过的结果变成回归测试

远程单地址模式不会执行陌生代码。若要测试**你信任的本地脚本或 Notebook**，显式加 `--trusted`。它会在一份全新工作副本里实际运行原程序；该副本不是安全沙箱，代码仍有本机文件和网络权限。

以下示例使用 [shop](examples/shop/main.py) 的订单计算，在 `examples/shop` 目录中执行。先确认入口、辅助模块与所需依赖，再：

```sh
framesprout record main.py --trusted
```

`record` 先静态推断输入，再生成一组正常和异常合成样例；每个样例都在两份独立工作副本各跑一次，只有两次完整结果一致才会形成候选。打开终端打印的 `.framesprout/runs/.../report.html`，核对输入、预览和完整 `candidate.json` 中的 `expected`，然后明确保存：

```sh
framesprout pin .framesprout/runs/实际运行编号
framesprout verify --trusted
```

`pin` 会验回候选 JSON、输入字节、源码和记录时的源码指纹，新建 `framesprout.cases.json`，拒绝覆盖已有文件。`verify` 从 JSON 中读取完整输入字节，核对文件 SHA-256 和输入列/格式漂移，再在两份新副本各执行一次并比较完整小输出。完整输出上限为每表 2000 行、10000 个单元格、JSON 384000 字节；超过预算会标为“未验证”，不会拿 `head()` 预览冒充完整结果。

| `verify` 退出码 | 含义 |
| --- | --- |
| `0` | 所有已保存样例都成功执行，完整输出与审核值一致 |
| `1` | 程序给出了可比较结果，但输出结构、行数或数值与基线明确不同 |
| `2` | 未验证：缺少依赖、超时、两次结果不稳定、输入指纹错误、执行期间源码变化、配置变化或超出支持范围 |

`--samples` 可用一份已审核的人工合成 CSV 目录代替自动生成的样例。`--key` 显式指定分组列，`--ordered` 将行顺序作为结果的一部分（适合排名），`--atol` 设置数值绝对容差；默认要求精确一致且不把无序汇总的行顺序当差异。入口导入的辅助 `.py` 文件需用可重复的 `--include` 明确列出。0.4.1 按文本比较 CSV 输出字段（包括前导零和空值拼写），`--atol` 仅适用于数值表中的数值；正常的空结果可以单独保存。升级时请先复核旧套件，尤其是 CSV 与辅助文件的输出，不能把重新录制当作自动修复。详细用法、如何审阅并更新基线以及可选的 GitHub Actions 模板见[本地回归测试指南](docs/REGRESSION.md)。

`verify` 允许基线录制后的代码修改，报告记录基线与当前源码指纹；如果本次执行前后检查到的指纹不一致，就标为未验证。**源码指纹不是防篡改安全机制**，通过也不证明代码与录制时相同。请始终先审阅将要执行的代码。

这不是安全沙箱，也不自动安装项目依赖。请仅对本人编写或完整审阅过的项目使用 `--trusted`，不要对外部贡献自动启用。

### 新版本还能回放哪些情况

- 在快照内解析 `../data`、基于 `__file__` 的路径和文件存在性分支。Notebook 的上传路径只映射到虚拟输入，不读主机绝对路径。
- 解析顶层同目录 `.py` 辅助模块里的 pandas 读取和函数；解析器不导入模块，不支持任意包初始化、递归模块加载或完整 Python 语义。
- 从代码和列名推断年龄、标签、票号、日期、姓名等示例值。证据不足时会标明待复核。作者填写的类型和值优先。
- 回放字符串拆分、多列赋值、位置切片、拼表、分组、独热编码等操作。全模拟输入可生成离线图表，或在限定资源内划分训练集、拟合随机森林并导出预测值。

报告中“部分完成”保留首个停止位置及已完成的步骤。只有全部候选通过且扫描范围未被截断，仓库才会显示“回放通过”。模拟预测只检验流程。

## 本地脚本与 Notebook

项目需要 Python 3.11 或更高版本。建议使用独立虚拟环境。在解压后的项目根目录运行以下命令。最后一步会运行随包提供的 [main.py](examples/shop/main.py)，请先读过它。

```sh
python -m pip install ".[notebook]"
cd examples/shop
framesprout check main.py --trusted
```

这个目录故意没有 `users.csv` 和 `orders.csv`。脚本需要一张用户表、一张订单表，两边都有 `user_id`。订单要先满足 `amount > 100`，再按城市汇总。

| 工具做了什么 | 默认示例的实际结果 |
| --- | --- |
| 静态分析 | 识别两份 CSV、4 个来源字段、一对关联键和一个筛选条件 |
| 生成样本 | 每份 30 行，种子 42。22 笔金额超过 100，8 笔作为对照 |
| 运行检查 | 两份样本均被读到，合并得到 22 行，打印的汇总有 3 行 |

打开终端 `Review` 后面的 `report.html`，可以下载 CSV、查看字段来自哪一行代码、区分推断与实际运行结果。例子里 `city` 出现在关联后，工具暂时将它归入用户表，会在报告中标明这一假设。

**模拟记录只用来测试程序。通过检查不代表真实数据满足这些规则，也不能据此复现原始研究结论。**

## 换成自己的仓库

在仓库平常运行脚本的目录里调用命令，入口和 CSV 路径都相对这个目录。

```sh
framesprout scan main.py
framesprout generate main.py --rows 30 --seed 42
```

这两步不会导入或执行目标程序，也无需安装 pandas。只做这两步时，从 FrameSprout 源码根目录安装 `python -m pip install .` 即可。仅运行脚本可用 `python -m pip install ".[runner]"`。项目本身需要的其他依赖，请安装在同一个 Python 环境。

读过入口、依赖与提议的规则后，再运行 `framesprout check main.py --trusted`。程序在独立工作副本里访问模拟表，默认超时 120 秒。**副本没有安全沙箱能力。代码仍可访问本机和网络，陌生仓库只建议使用 scan 和 generate。** 工具不主动上传代码、数据或 AI 请求。

检查通过后，打开报告与 `contract.proposed.json` 查看规则。确认后执行终端打印的那条 `framesprout accept .framesprout/runs/实际运行编号` 命令。它会新建 `framesprout.json`，已有文件会保留。将这份配置纳入版本管理，并在仓库的 `.gitignore` 中加入 `.framesprout/`。此后在同一目录执行

```sh
framesprout check --trusted --frozen
```

如果输入列、类型、筛选、关联键或输出路径变化，检查将在运行目标代码之前停下，写出 `schema.diff`。用 `--draft` 和明确的入口另做试验，复核新旧差异后手工合并基线。基线记录规则，源代码仍由 Git 管理。

## 三个独立示例

每条命令都在表中所列目录内执行。

| 目录 | 命令 | 关注点 |
| --- | --- | --- |
| [shop](examples/shop) | `framesprout check main.py --trusted`；也可试 `record → pin → verify` | 两份缺失的表、关联键、筛选对照、打印结果和数值回归 |
| [warehouse](examples/warehouse) | `framesprout check report.py --trusted` | 日期、改名、计算列、分组和生成的 `dispatch.csv` |
| [workshops](examples/workshops) | `framesprout check attendance.ipynb --hints reviewed.json --trusted` | 用人工确认的隐式关联键检查 Notebook 中的 `summary` 行数和列名 |

可以先在 `workshops` 下试 `framesprout scan attendance.ipynb`。它会以状态码 2 停下，指出哪一个单元格的关联键需要确认。打开 [reviewed.json](examples/workshops/reviewed.json) 对照后再运行上面的命令。

## 哪些情况需要人来决定

- 看不出数据来源、过滤条件相互冲突、隐式关联键未确认时，工具会列出问题。类型或列归属有可行默认值时，报告会标注 `review`，请留意它们。
- 规则可以直接写成 JSON。也可以先检查运行目录中的 `AI-REVIEW.md` 和 `review.request.json`，按需交给已有的 AI 工具。人工复核建议后保存为 `reviewed.json`，用 `--hints reviewed.json` 显式加载。
- 本地脚本模式聚焦相对路径的 CSV 与常用 pandas 语法。复杂循环、任意动态表达式、数据库、Excel、Notebook 魔法命令和业务正确性检查超出支持范围。详情见 [使用指南](docs/GUIDE.md)。

`check/accept` 仍用于结构规则基线；`record/pin/verify` 用于完整小输出的数值回归，两者可以并存。如要在受信任的仓库接入 CI，请阅读 [旧版结构检查说明](docs/GUIDE.md#ci) 和[数值回归模板说明](docs/REGRESSION.md#可选-github-actions-模板)。发行包里只有模板，未启用任何远程工作流。
