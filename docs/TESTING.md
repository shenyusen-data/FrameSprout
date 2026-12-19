# FrameSprout 验证记录

## 0.2.0 · 仓库模式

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
