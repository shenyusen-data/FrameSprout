# FrameSprout 验证记录

## 0.4.2 · 本地开发验收

Windows 最终源码全量 524 passed、1 Tk skip（1140.77 秒，退出 0）；同一跳过用例在独立进程复跑 1 passed（0.59 秒），不可合计成全量全绿。本轮新审查的逐项结果、证据分级和未覆盖项见[0.4.2 工作树验收](REVIEW-0.4.2.md)。历史 0.4.1 预发布、以下各候选及其哈希保持不变；不把旧制品测试当成新源码实测。

## 0.4.1 · 候选 04 取消专项

- 03 后新增 7 项取消回归，先 7 失败（1.43 秒），后 7 通过（1.79 秒）。无 psutil 的干净环境实测真实 worker/后代取消（2.172 秒）及 90 秒默认超时（90.389 秒），独立观察均无幸存进程。未将模拟测试说成冻结 EXE 界面实测。
- 纯 Tk、FrameSprout 闲置窗口在原生 Windows 环境下各 12/12 完成打开布局和关闭；两文件专项 44 通过、1 跳过（58.52 秒），仍不能断言此前偶发 Tk 异常消失。候选 04 的其余验收与完整边界见[本轮详细记录](REVIEW-0.4.1.md)。

最终 Windows 全量 `python -B -X utf8 -m pytest -q -p no:cacheprovider --durations=10`：**494 passed, 1 skipped in 761.48s (0:12:41)**，退出 0；共 495 项。本次全量跳过位置 SKIPPED [1] tests\test_desktop_reliability.py:837。不把独立补测并入全量数字。 新 Wheel 两表独立验收 0/0/0/1/2/0，源码真实运行中关闭可取消，冻结版运行中取消尚无直接验证；Ruff 与格式（53 个文件）、差异空白检查均通过。

## 0.4.1 · 本地可靠性修复候选（2026-12-23）

三份独立审查报告的 36 项处理清单及具体验收证据见 [v0.4.1 独立审查与验收记录](REVIEW-0.4.1.md)。这是本地候选，不表示已公开发布。第二轮候选 02 补修了 `utf-8-sig` 无 BOM 审核样本还原，见该记录末尾的独立新旧 Wheel 对照；下列各项为首轮验收。

- Windows 11 / Python 3.14.4 / pandas 3.1.2 / NumPy 2.5.5 / pytest 9.2.0：全量收集 478 项，477 通过、1 因 Tk 窗口初始化跳过，0 失败；新增三个真实窗口测试在独立进程补跑全部通过。Ruff 检查及格式检查通过（52 文件）。
- 实际 v0.4.0 正常旧套件在 0.4.1 输出不变时退出 0，数值改动时退出 1；错误辅助函数基线被拒绝并返回 2，人工复核后用新套件保存，原套件保持不变。独立 Wheel 安装后 record/pin/verify 均返回 0。
- 当前 Windows EXE 及源码 GUI 实际默认试跑公开 FrameSprout：3 个入口回放通过、生成 5 份样本。汽车销售仓库 2 个回放通过、1 个部分完成、99 次探测、3 条待复核，结束耗时 30.41 秒（退出 1，非超时）。离线 ZIP、双版本对照、UTF-8 JSON、无效参数和损坏 ZIP 均有实测。强制超时情况下保留 3/3 已完成入口及 3 份样本，并确认本次 worker 无残留。
- 尚未验证 Linux、macOS、真实 GitHub Actions、大仓库/长期运行以及完整第三方再分发许可；所有远程仓库试跑均为受限回放，未执行陌生代码。

## 0.4.1 · 候选 02、03 的验收口径

- **候选 02**：四件制品与其 SHA 清单吻合；当时 Wheel/sdist 的 29 模块与源码一致，独立 pandas 六步退出码 0/0/0/1/2/0。原全量 480 通过（635.04 秒），另一次独立全量 480 通过（413.57 秒）。桌面修改目录根部只有候选02报告的阅读副本；实际 02 制品、清单和同内容报告在其同名 02 子目录。
- **候选 02 之后**：6 项补修（显式显示目标、Windows 进程树及 Job Object、GUI 取消、确认参数不得缩写、检查点唯一临时文件与失败上下文、Wheel 安装文档），新增 8 个测试。修复过程可追溯到针对项由红转绿：7 项 19.64 秒全部失败、中途 1 失败 6 通过（30.97 秒），随后 7 项 32.03 秒通过，另 1 个 worker 取消项 0.81 秒通过；受影响范围 91 项通过。此前 Windows 全量收集 488，487 通过、1 因 Tk 初始化跳过（621.99 秒）；单独运行两份桌面/GUI 测试文件 45 项全部通过（29.89 秒）。
- [审查和分轮证据](REVIEW-0.4.1.md)包含具体测试名。每个候选目录独立保存；不把旧版 EXE 的联网、窗口或超时记录当本轮新结果。源码指纹只提示代码变化，**不是防篡改机制**。


**本轮最终回归**：Windows `python -B -X utf8 -m pytest -q -p no:cacheprovider --durations=10`：**487 passed, 1 skipped in 896.12s (0:14:56)**，退出 0；1 个跳过是 Tk/ttk 初始化（SKIPPED [1] tests\test_desktop_reliability.py:837）。首次两文件联跑在第40项 test_window_layout_controls_and_resize 的 Tk root.update() 处触发 Windows 0xC0000008，进程退出 -1073741816（38.41 秒）；待全量与独立 EXE 窗口实测均结束后，同命令严格串行再跑为 43 passed, 2 skipped in 16.06s（退出 0）；分别新启进程复跑上述窗口布局项和全量跳过的 test_gui_close_cancels_pending_poll，退出 0/0（1 passed in 1.93s；1 passed in 1.12s）。不能抹去首次异常，也不把分项补测算成单次全量全通过。

新 Wheel：独立审核 pandas 六步退出 0/0/0/1/2/0；定位两处金额错误、缺依赖明确返回未验证。新 EXE：正常/单入口/坏 ZIP/拒绝参数和 120 秒审计超时已实测；超时保存 3/3、3 CSV，端到端用时 199.11 秒；默认真实窗口可打开并关闭。运行中取消已在同源码真实 GUI 证实，但冻结 EXE 的相同步骤未直接验证。各项细节、边界与证据见 03 报告。

## 0.4.0 · 数值对照与本地回归

2026-12-21 至 22 日在 Windows 11、Python 3.14.4、pandas 3.1.2、NumPy 2.5.5、scikit-learn 1.10.0、nbclient 0.11.0、ipykernel 7.4.0 环境中完成发布前验收。测试均在本地进行，未启用 GitHub 远程工作流。

随包示例的 3 个入口全部回放通过，共生成 5 份缺失的 CSV。订单示例中，重复一条用户记录会使缩小样例的订单合计从 101 变成 202。另用安装后的 Wheel 验证了本地回归检查的三种结果。原始分组求和通过（退出码 0），改为求平均值后检测出差异（1），缺少依赖时标为未验证（2）。

用 v0.2.0 公开源码 ZIP 做对照时发现，`groupby(as_index=False)` 的分组计数包含键列，旧的统计方式会让仓库出货和活动报名示例无法完成数值对照。改为按实际分组中的行位置计数后，订单、出货、报名三个入口分别完成 18、13、16 项跨版本比较，结果均一致。针对两个入口和 `dropna` 两种取值补充的 4 项测试在修复前全部失败，修复后全部通过。

### 自动化与构建

- 全套测试覆盖 **383 项**。`python -m pytest -q` 单进程运行通过 382 项，因 Tk 窗口初始化失败跳过 1 项（199.09 秒）。随后把这项与其余 5 项真实窗口测试分别放入新进程运行，6 项全部通过。
- `ruff check src tests` 与 `ruff format --check src tests`：通过；44 个 Python 文件符合当前规则。
- 标准构建生成 `framesprout-0.4.0-py3-none-any.whl` 与 `framesprout-0.4.0.tar.gz`。在全新的虚拟环境安装 Wheel 的 `[runner,notebook]` 扩展后，用安装的命令对一份已审核人工合成样例执行 `record → pin → verify --trusted`，三次退出码为 `0, 0, 0`，启用 `--key group --ordered --atol 0.01`，两份分组汇总之和均通过完整结果比较。
- Windows 免安装程序由 PyInstaller 6.22.3 构建，共 78,555,268 字节，SHA-256 为 `F55347764331F5DEBC8EB36F66CF51BB79438EA4660760DDEF492B491FDD0C6D`。汽车销售快照的预期结果为 2 个入口回放通过、1 个部分完成（退出码 1），数值对照执行 99 次探测并留下 3 处待复核线索。全程未用 `--trusted` 执行陌生仓库代码。

新增专项覆盖包括：完整数值快照与索引/分组键、重复记录和多对多关联放大、空值分组丢失、筛选边界与缩小复现、同仓多入口同时比较完整输出与聚合指标、两版语义差异/纯注释与图表标题变化、历史 API 预算与 ZIP 校验、`record → pin → verify` 的源码和输入指纹、输出结构变化、缺失依赖、非稳定结果、模板权限与固定提交号、报告转义和特殊文件名下载链接。另实际确认了独立子进程在 `python -I` 下可加载随包脚本并完成脚本与 Notebook 的可信回归流程。

### 只输入 GitHub 地址的真实复测

把上述 Wheel 安装到独立环境后，对上一轮同一批 10 个仓库仅提交公开首页地址，附加的 `--json` 只选择输出格式。没有人工提示、没有指定提交、没有执行任何仓库代码。下载、处理与报告均发生在本地，自动历史查询只调用 GitHub 官方只读接口。以下均为本次 URL 当时返回的实际提交，前 9 个与 v0.3 固定快照相同，最后一个仓库在期间已更新。

| 仓库 | 实际提交 | 总状态 / 退出码 | 处理入口 | 数值对照结果 |
| --- | --- | --- | ---: | --- |
| [Netflix 数据清洗](https://github.com/Ranjithsi/Netflix-Data-Analysis) | `57151c71fe` | partial / 1 | 3 | 未完成；入口停在自定义列函数、多子图等不支持操作 |
| [汽车售价分析](https://github.com/ISHANT-KB/vehicle-sales-analysis) | `f6f0a27119` | partial / 1 | 3 | **待复核 3 处**：Notebook 与同仓分析脚本在 `saledate`、`odometer`、`sellingprice` 空值扰动下，`make` 计数聚合出现 29/30 的稳定差异；可缩到 2 行复现 |
| [Netflix 节目探索](https://github.com/Ravihakhan21/netflix-ml-project) | `741bd2b9b5` | partial / 1 | 1 | 未完成；原地修改和自定义排序超出范围 |
| [Titanic 机器学习](https://github.com/UbiOneKenobi/titanic-ml-kaggle) | `7c50173b47` | partial / 1 | 1 | 未完成；遇到未加载的 `SimpleImputer` 依赖 |
| [电影推荐系统](https://github.com/valentinamacek/movie_recommendationsys) | `83139d25b2` | partial / 1 | 5 | 自动选中父提交 `37ec1dd94c39` 作对照，但两边在 `TfidfVectorizer` 处停下，无可比完整输出，标为未验证 |
| [M5 零售预测](https://github.com/kojunghsu/m5-sales-forecasting) | `0b8cedbe36` | partial / 1 | 5 | 未完成；数据操作超出支持范围或缺少随机等外部调用 |
| [Titanic 生存预测](https://github.com/iles-iles/kaggle-titanic-survival-prediction) | `1632e76715` | partial / 1 | 1 | 未完成；遇到未加载的 `XGBClassifier` |
| [Python 练习集](https://github.com/devanshmeena422/PYTHON-main) | `0d2f9e3f34` | partial / 1 | 8 | **待复核 1 处**：`147_group_by_operation.py` 将分组键 `category` 置空后，汇总从 4260.02 变为 4244.6，缩到 1 行仍出现分组缺失 |
| [销售预测](https://github.com/daryappa8018/sales-forecasting) | `246563bd16` | partial / 1 | 2 | 未完成；遇到未加载的 `seasonal_decompose` |
| [Titanic 数据处理](https://github.com/abhi9vaidya/titanic-ml-pipeline) | `b9e8d2a3ef` | **replayed / 0** | 1 | 全部候选通过；模拟分类流程完成 5 行展示并导出预测。模型操作不在数值对照范围，标为未验证 |

**只输入地址的汇总：**

- 整仓所有候选均通过：**1 / 10**（10 号 Titanic 数据处理）。
- 至少实际读到一张自己在本次运行中生成的模拟表：**10 / 10**。
- 共处理 **30 个入口**：11 个回放通过、10 个部分完成、8 个需要复核、1 个超出回放范围。按入口计生成 30 份样本，其中 25 份在对应入口实际读到。
- 172 次数值探测中有 65 次单输入扰动改变了结果；其中 4 次形成可缩小复现的“待复核”线索，来自 2 个仓库（汽车销售 3 条同仓多入口、练习集 1 条同版变化）。其余变化没有达到自动线索条件，报告单列其数量和差异，不显示为“未见差异”。
- 自动历史查找在电影推荐仓库选中一个真实父提交；其余仓库因入口只有首次新增、历史预算或无法可靠解析等原因说明未选旧版。本次没有取得可同时比较的两版完整输出，因此真实 URL 试跑中的跨版本结论为 0 条；同版/多入口合成差异与显式旧版快照对照由专项测试独立验证。
- 12 月 22 日复测时同时处理 3 个地址，10 个仓库共用 41.93 秒，单仓约 6–21 秒，不含排队时间。Python 练习集的历史查询因网络或超时跳过。结果受公开仓库后续变化、网络、依赖和合成数据的具体取值影响，不代表任意仓库的通过率。

完整原始摘要与各仓库独立报告保存在本次本地验收工作区，不与发行包混放。

### 未验证范围

没有触发远程 GitHub Actions，没有运行 Linux/macOS 成品，没有安装任意第三方仓库依赖来强行推进回放，也没有对陌生仓库使用 `--trusted`。数值核对只涵盖明确支持的 pandas 回放、完整小表和聚合步骤指标；不能用模拟数据推断真实结论，不能把“待复核”当成已确认漏洞。Windows 程序由本机构建且未签名，重新分发前仍需检查来源、校验值与第三方许可。

## 0.3.0 · 单地址受限回放

安装 `.[runner,notebook,test]` 后运行 `python -m pytest -q`。完整测试包含示例仓库、Notebook、输入与输出路径隔离、模拟类型、列操作、图表、特征处理和分类结果的交叉核验。远程仓库试跑独立于单元测试，使用 `framesprout https://github.com/作者/仓库`。此命令默认每份样本 30 行、种子 42，最多处理 8 个入口，不使用手动提示或真实执行。

新回归用例覆盖同名异目录、路径越界、存在性分支冲突、同目录列推断、人工规则优先、复合文本、聚合结果、图表转义和现有数据保密。分类测试直接调用独立的 scikit-learn 实例比对导出的模拟预测，并检查超限参数、混合数据、再次拟合和自定义回调均会停下。通过代表回放结果满足约定，不能据此判断真实数据或业务结论。

### 本地验证结果

Windows 11、Python 3.14.4、pandas 3.1.2、NumPy 2.5.5 和 scikit-learn 1.10.0，完整回归 284 项通过，包含源码包的示例入口数量检查。把构建后的 Wheel 装在独立环境，复测上一轮的 9 个公开数据项目与 1 个练习集。10 对快照的 Git 提交号、ZIP 的 SHA-256 和选中的入口列表逐项一致。没有删去原表，也没有向工具提供项目提示。旧版附加的 `--json` 只选择输出格式。

| 默认受限回放 | v0.2.0 | v0.3.0 |
| --- | ---: | ---: |
| 所有候选均通过且范围完整的仓库 | 0/10 | 2/10 |
| 至少读到一张模拟表的仓库 | 2/10 | 10/10 |
| 已验收的入口 | 4/29 | 11/29 |
| 已生成的模拟表，按入口计 | 5 | 29 |
| 实际读入的模拟表，按入口计 | 5 | 24 |

[汽车销售](https://github.com/ISHANT-KB/vehicle-sales-analysis) 的两个入口各验收 30 行结果，独立复核了 4 幅图。[Titanic 数据处理](https://github.com/abhi9vaidya/titanic-ml-pipeline) 用 30 行模拟训练记录、11 个特征和 300 棵树生成 30 个预测，独立构造特征后复算的 30 个值全部相同。用 Windows 成品的 `--url` 入口复测同样 10 个公开地址。与独立安装的命令行相比，除了运行目录，10 份 JSON 报告完全一致。29 份输入样本与 1 份预测 CSV 的字节也全部相同。

其余 8 个仓库部分完成。[练习集](https://github.com/devanshmeena422/PYTHON-main) 默认处理的 8 个脚本都通过，但仍有 67 个候选待处理。29 个入口共 11 个通过、9 个部分完成、8 个需要复核、1 个超出范围。生成的 29 份表中有 28 份用于缺少的输入，1 份替代超过读取上限的表。模拟数据只检验操作，不能复现实验结论。样本按缺表情况定向选择，不能据此推算其他仓库的通过率。

## 0.2.0 · 历史仓库模式记录

Windows 11 / Python 3.14.4 / pandas 3.1.2。本地 `python -m pytest -q` 通过 **199 项**。其中新增 85 项覆盖地址和归档校验、入口选择、已有文件保护、受限回放、错误归因、固定提交和真实执行。测试套件用本地生成的快照代替远端请求，在线检查另行进行。

| 实际输入 | 结果 |
| --- | --- |
| [FrameSprout 首版](https://github.com/shenyusen-data/FrameSprout/tree/5fe57782bf48328a44779eee446459dd93b4fe6b) | 扫描 21 个文件，3 个入口、5 份缺失输入、5 份模拟表。三个回放结果分别为 3、2、3 行。Windows 打包程序通过公开地址独立完成同一流程。 |
| [KeithGalli/pandas](https://github.com/KeithGalli/pandas/tree/d0025fc924d0eb00aa65a157e5086001fda0b780) | 识别已有 800 行数据，analysis.py 的回放展示 5 行。Notebook 涉及位置索引等未支持语法，整体标为部分完成。未执行第三方 Python。 |
| 仅写 CSV 的采集仓库 | 未发现可用入口，未编造 CSV 输入。 |
| 混合数据和 Notebook | 仅保存缺失表的模拟数据，已有表的关联值仅在内存中对齐。固定快照的三份自有示例分别用回放与真实执行验证输出行数。 |
| 桌面入口 | 在 Tk 组件测试中验证了无效地址、本地 ZIP、运行状态和报告打开请求。测试替换了浏览器启动函数。 |

Windows 构建使用 PyInstaller 6.22.3。受限回放只覆盖所支持的操作，未验证 Linux、macOS、远程 CI、所有 pandas 版本和任意第三方仓库。默认的 URL 模式不会主动执行下载的源码。

## 0.1.0 · 历史验证记录

[项目首页](../README.md) · [English](../README.en.md) · [离线试算](demo.html) · [实际验收报告](example-report.html)

**Windows 本地共 114 个测试全部通过。** 使用独立的 Python 3.14.4 环境构建 Wheel，再把 Wheel 安装到另一个空白虚拟环境。取消源码路径注入后，以安装好的 `framesprout` 命令运行三个示例。以下结果只针对本次工具、环境与模拟数据。

## 结果概览

| 检查 | 实测结果 |
| --- | --- |
| `python -m pytest -q --tb=short --durations=4` | 114 passed，含 Python 脚本、Notebook 实际执行和失败路径 |
| `ruff check src tests`、`ruff format --check src tests` | 通过，18 份 Python 文件符合格式要求 |
| Wheel 构建与读取 | 构建成功，压缩包校验通过。逐个比对包内 Python 和 CSS 文件与源码一致 |
| 独立安装 | 含 notebook 扩展的环境共 39 个包，依赖兼容检查通过 |
| Python 3.11.17 与 3.12.4 | 分别在未安装 pandas 的新环境中安装基础 Wheel，3 个示例均通过 scan 和 generate |
| Python 3.14.4 | 三个示例均通过静态阶段和可信执行，指南中手写的订单规则也通过检查 |
| 离线试算与验收报告 | 本地 Chrome 在 320、400、865、1360 像素宽度下无页面横向溢出，浏览器未发出 HTTP 或 HTTPS 请求 |
| 下载内容 | 对比浏览器下载的 CSV、JSON、复核说明、独立 HTML 与原文件，字节一致 |
| Actions 模板 | YAML 可解析，测试核对了分支条件、权限、检出凭证设置、完整提交号和最终命令。未在 GitHub 启用或运行 |

核心验证环境使用 pandas 3.1.2、NumPy 2.5.5、nbclient 0.11.0、nbformat 5.11.1、ipykernel 7.4.0、psutil 7.2.2。测试工具为 pytest 9.2.0 和 Ruff 0.17.8。

## 从安装包实际运行

每个示例复制到新的空目录，只放入口和随附的 JSON 提示文件。所有项目 CSV 都由工具从零生成。每份输入 30 行，种子 42。

| 示例 | 观察到的行为 | 验收 |
| --- | --- | --- |
| shop | 2 份输入，4 个字段。`amount > 100` 命中 22 行，合并后 22 行，打印汇总为 3 行 1 列 | 通过。执行 accept 后再用 frozen 复跑，两份输入逐字节相同 |
| warehouse | 1 份输入。数量、分区两个条件各自命中 22 行。输出 `dispatch.csv` 有 2 行，列为 zone、month、units、total | 通过。原工作目录没有新增发货结果 |
| workshops | 首次不带提示执行 scan，返回 2 并指出隐式关联。加载 reviewed.json 后，2 份输入，合并 22 行 | 通过。summary 有 3 行，含 track 和 total_hours |
| 浏览器试算 | 同一组静态样本，门槛 100 保留 22 笔，99 保留 24 笔，0 保留全部，250 全部排除，重置后恢复默认值 | 通过。页面自行计算，未在浏览器中启动 Python |

## 专门验证的失败情形

- 缺少 `--trusted`、扫描含写文件语句的入口、动态路径未确认、输出专用脚本、绝对路径和父级路径、重名列与大小写冲突。
- 字段来源、重命名、衍生列、同名键与异名键、多列和传递关联、区间开闭边界、互相冲突的条件、错误提示配置。
- 已有输入和输出文件保持不变。空结果、预期列缺失、运行超时、Notebook 单元格出错、动态路径提示与运行不符都不能通过。
- 已有基线不被覆盖。检查后修改提议文件或入口会阻止确认。冻结后修改字段会返回 drift 并写出 schema.diff，在运行项目之前停下。
- 运行日志不包含原始标准输出和任意异常正文。可选 AI 请求不复制代码和筛选字面值。报告仍可能包含内部文件名、列名及配置值。

## 真实代码的静态抽查

另外将 5 份已有代码的源码或 Notebook 代码单元交给静态分析器，未导入或执行第三方项目，未把第三方源码、原始数据或 Notebook 输出收进发行包。链接指向抽查来源，分支内容可能变化。此抽查用于识别支持边界，不能证明外部仓库已经跑通。

| 代码类型 | 抽查结果 |
| --- | --- |
| 仅保存 CSV 的采集脚本 | 未虚构输入，提示找不到可分析的 CSV 读取 |
| [销售分析](https://github.com/realpython/materials/blob/master/positron-ide/src/analyze_sales.py) | 推断 7 个来源字段，能生成一份样本 |
| [邮件分类](https://github.com/Niketkumardheeryan/ML-CaPsule/blob/master/Email%20Classifier/train_model.py) | 识别 email 和 label，能生成样本。未进行模型训练 |
| [地理知识图谱](https://github.com/usail-hkust/UUKG/blob/main/UrbanKG_Embedding_Model/get_embedding.py) | 识别多种大小写的 ID 字段，另一个读取位置的动态路径需要确认 |
| [电影推荐 Notebook](https://github.com/Niketkumardheeryan/ML-CaPsule/blob/master/Movie-Recommendation-System/Movie%20Lens%20Collaborative%20Filtering.ipynb) | 识别两份输入，在隐式关联和缺少列信息时要求作者确认 |

## 未验证范围

本轮未在 Linux 或 macOS 上运行，未在 GitHub 服务器运行 Actions，也没有验证支持区间内每个 pandas、Python 或 Jupyter 版本的组合。静态检查覆盖明确支持的语法，不具备证明任意程序行为的能力。独立工作副本没有安全沙箱能力。只对审阅过的项目使用 `--trusted`。

## English summary

All 114 tests passed on Windows with Python 3.14.4. A clean wheel install passed all three trusted examples, including a notebook and byte-for-byte frozen fixture replay. Static scans and generation also passed on Python 3.11.17 and 3.12.4 without pandas. Browser checks covered four viewport widths and verified downloads locally. Five additional real-world code samples were inspected statically only. Linux, macOS, hosted CI and other dependency combinations were not exercised.
