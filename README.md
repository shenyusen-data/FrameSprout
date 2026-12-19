# FrameSprout

**给缺少 CSV 的 pandas 仓库补一套能跑、能检查的示例。** 从 Python 脚本或 Jupyter Notebook 推断输入列、关联键和筛选条件，生成一组能相互匹配的模拟表。作者可以把确认过的规则随仓库一起提交，后续用一条命令检查示例。

[English](README.en.md) · [使用细节与限制](docs/GUIDE.md) · [本地验证记录](docs/TESTING.md) · [GitHub Actions 模板](docs/framesprout.yml)

## 0.2.0 · 粘贴一个 GitHub 地址

Windows 用户双击 `FrameSprout.exe`，粘贴公开仓库首页地址，按回车。也可以点 **试跑示例** 或 **选择本地 ZIP**。桌面版独立于源码包分发，内含 pandas。结果保存在个人主目录下的 `FrameSprout/.framesprout/runs/`，每次使用新目录。

使用命令行时，在本项目根目录执行一次 `python -m pip install ".[runner]"`。之后从任意要保存报告的目录运行

```sh
framesprout https://github.com/shenyusen-data/FrameSprout --open
```

**这条命令能做什么？** 工具从公开快照找出 pandas 入口，在每个入口旁和仓库根目录查找 CSV。已有的小表在内存中参与计算，缺失的表按代码需要生成。报告显示每一步的行数、模拟结果、卡住的位置和 CSV 下载链接。示例仓库的 v0.1.0 快照包含三个入口，默认生成五张缺失表，订单、发货和出席统计分别输出 3、2、3 行。

**默认采用受限回放。** 工具解析源码后用内置 pandas 执行支持的操作，不直接执行陌生 Python，也不自动安装仓库依赖。遇到不支持的语句会给出位置或复核提示。全程无须 API 密钥。希望执行审阅过的原始入口时，请阅读[仓库模式与执行边界](docs/REPOSITORY.md)。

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
| [shop](examples/shop) | `framesprout check main.py --trusted` | 两份缺失的表、关联键、筛选对照和打印结果 |
| [warehouse](examples/warehouse) | `framesprout check report.py --trusted` | 日期、改名、计算列、分组和生成的 `dispatch.csv` |
| [workshops](examples/workshops) | `framesprout check attendance.ipynb --hints reviewed.json --trusted` | 用人工确认的隐式关联键检查 Notebook 中的 `summary` 行数和列名 |

可以先在 `workshops` 下试 `framesprout scan attendance.ipynb`。它会以状态码 2 停下，指出哪一个单元格的关联键需要确认。打开 [reviewed.json](examples/workshops/reviewed.json) 对照后再运行上面的命令。

## 哪些情况需要人来决定

- 看不出数据来源、过滤条件相互冲突、隐式关联键未确认时，工具会列出问题。类型或列归属有可行默认值时，报告会标注 `review`，请留意它们。
- 规则可以直接写成 JSON。也可以先检查运行目录中的 `AI-REVIEW.md` 和 `review.request.json`，按需交给已有的 AI 工具。人工复核建议后保存为 `reviewed.json`，用 `--hints reviewed.json` 显式加载。
- 首版聚焦相对路径的 CSV 与常用 pandas 语法。复杂循环、任意动态表达式、数据库、Excel、Notebook 魔法命令和业务正确性检查超出支持范围。详情见 [使用指南](docs/GUIDE.md)。

如要在受信任的仓库接入 CI，先阅读 [模板说明](docs/GUIDE.md#ci)。发行包里只有模板，未启用任何远程工作流。
