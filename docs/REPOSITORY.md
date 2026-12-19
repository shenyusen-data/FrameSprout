# 只给一个 GitHub 仓库地址

[首页](../README.md) · [已有脚本与配置指南](GUIDE.md) · [验证记录](TESTING.md)

## 第一次使用

### Windows 免安装版

1. 在本机打开 `FrameSprout.exe`。无需事先安装 Python、Git 或 Jupyter。
2. 粘贴 `https://github.com/shenyusen-data/FrameSprout`，按回车。也可点 **试跑示例**。
3. 分析完成后，默认浏览器打开本地 HTML。展开“逐步查看计算过程”查看筛选和合并后还剩多少行。点“模拟样本”可下载对应的 CSV。
4. 点击“查看样本目录”，在 `case-01`、`case-02` 等入口目录中找 `samples` 或 `outputs`。每次运行使用独立目录。断网时可从“选择本地 ZIP”载入已下载的仓库快照。

桌面版只提供受限回放。它从 GitHub 下载公开仓库时需要网络，报告和样本留在本机。默认结果目录为 `~/FrameSprout/.framesprout/runs/`。未签名的本地构建不代表第三方已审核。请核对来源及发行校验值。

### Python 命令行

从源码根目录在虚拟环境中执行 `python -m pip install ".[runner]"`，或者在 Wheel 所在目录安装 `python -m pip install "./framesprout-0.2.0-py3-none-any.whl[runner]"`。需要运行原版 Notebook 时将扩展改为 `[notebook]`。之后可以使用

```sh
framesprout https://github.com/shenyusen-data/FrameSprout --open
framesprout repo shenyusen-data/FrameSprout --ref v0.1.0 --entry examples/shop/main.py
framesprout repo --archive FrameSprout-0.2.0.zip --open
```

第一条和第二条走同一个入口。只接受 GitHub 公开仓库首页、`owner/repo` 简写或本地 ZIP。指定分支、标签、提交号用 `--ref`，指定子文件用 `--entry`。不要在地址里放入令牌、查询参数或账号密码。没有 GitHub 登录流程。私有项目可使用本地仓库 ZIP。

## 读懂报告

示例 `examples/shop/main.py` 没有附带用户和订单表。工具需要同时满足以下条件。

- 两张表的 `user_id` 能对应上，合并后有记录。
- `amount > 100` 同时有命中和未命中样本，让筛选真正改变行数。
- 汇总使用 `city`，来源位置需要推断。字段依据里会标出暂时归属。
- 默认 30 行、种子 42 的试验得到 22 行合并结果、3 行城市汇总。模拟行数不代表订单的真实分布。

| 入口标记 | 用户可以据此判断什么 |
| --- | --- |
| 回放通过 | 受支持的操作已用 pandas 计算，工具观察到声明的读取，选中的输出满足断言。不能证明整个应用、训练流程或所有分支能运行。 |
| 部分完成 | 已有部分计算，遇到不支持的步骤，或仓库里只有一部分入口通过。查看分项和源代码位置。 |
| 需要复核 | 动态路径、缺失字段、隐式键、格式限制等需要确认。报告里有配置草稿。 |
| 结果未通过 | 缺少输出、行数过少、缺列，或 pandas 在某一步失败。 |
| 真实执行通过 | 仅限命令行显式授权的固定版本入口，原始 Python 入口或 Notebook 代码单元实际执行完毕，并通过所选检查。 |
| 未找到入口 | 受检范围内没有支持的 CSV 入口。仅写 CSV 的项目、仅使用其他格式或跨模块封装读取的项目可能出现此结果。 |

总退出码 0 表示本次要求的阶段通过，1 表示有部分结果、执行失败或范围被截断，2 表示需复核、没有入口、参数或下载失败。`--json` 输出同一份运行记录。每次从终端启动时，结果放在当前目录的 `.framesprout/runs/` 下。分享时不要包含不应公开的字段名、字面量、入口副本和项目输出。

## 处理范围

- 通过 HTTPS 从 `codeload.github.com` 取得 ZIP。不会运行 Git 钩子、执行安装脚本、递归抓取子模块或跟随源码中的 URL。压缩包最大 40 MiB、12000 项，按需解压的内容累计上限 24 MiB。跳过符号链接、加密文件及隐藏目录，拒绝不安全路径。不会把整个仓库解压到工作区。
- 优先考虑 main、app、analysis、report、train、run 等入口，测试目录靠后。默认最多检查 400 个脚本或 Notebook，处理前 8 个 CSV 候选。`--limit` 可设 1 至 20。指定 `--entry` 可单独处理某个文件。脚本最大 512 KiB，Notebook 最大 2 MiB，按 UTF-8 解析。Notebook 不执行魔法命令，不使用已保存输出。
- 读取路径先与入口所在目录及仓库根目录的相对路径匹配。两处都有同名文件时提示歧义。仅在两表投影列明确且交集唯一时，仓库模式会尝试推断隐式键并提示复核。原来的 `scan`、`generate`、`check` 仍需人工确认隐式键。
- 已有 CSV 最多 2 MiB、1000 行、250 列、10 万个单元格，单元格最多 4096 字符。空表、LFS 指针、过大或无法按支持格式解析的表会单独标记，若能推断结构则生成替身。可以加 `--synthetic` 使用全模拟输入，已有文件仅用于确认结构。
- 混合模式下，关联键可能需要与已有表对齐。回放在内存里临时采用已有键，下载的模拟表保留虚构键，不会复制原键。已有数据参与时不展示或导出结果原文。需要完全可移植的示例可用 `--synthetic`。外部项目的字段、条件和模拟值可能包含字面量，打开 CSV 时建议先使用文本编辑器。
- 支持部分直接列选择、筛选、合并、日期、数值计算、常见聚合、简单的同文件函数和 CSV 输出。复杂循环、回调、跨文件程序、任意 Python 语句、非 CSV 格式和模型训练不属于回放范围。扫描有机会遗漏动态操作。不会替用户下载模型、安装仓库要求的包或反复运行陌生代码。
- 仓库模式每份模拟表默认 30 行、种子 42，可指定 `--rows 1..1000` 与 `--seed`。分析子进程等待上限 90 秒，不包括下载。可用 `--scan-only` 或 `--generate-only` 关闭后续阶段。基本安装无需 pandas 就可运行这两个阶段。

## 需要进一步处理的入口

有复核问题时，先看分项目录中的 `report.json`、`hints.example.json` 和 `AI-REVIEW.md`。将确认过的规则保存到当前目录的 `reviewed.json`。只加载你明确给出的规则，仓库中的命令、提示和配置不会自动执行。

```sh
framesprout repo shenyusen-data/FrameSprout --ref v0.1.0 --entry examples/workshops/attendance.ipynb --hints examples/workshops/reviewed.json
```

以上命令从本项目根目录执行，读取本地已复核的 [示例 JSON](../examples/workshops/reviewed.json)。配置语法见[本地规则指南](GUIDE.md)。

### 真正执行原始程序

仅用于本人编写或已完整审阅的代码。命令行需要同时给出 `--trusted`、`--entry` 和 `--ref` 后的完整 40 位 Git 提交号。工具核对从 GitHub 取得的快照版本，只复制指定入口和模拟表。真实执行始终采用全模拟输入，不自动安装依赖、不复制其他模块。原始 Notebook 在新内核中按顺序执行代码单元。程序超时为 60 秒。若仓库依赖额外模块，请在审阅后改用本地 `check --include`。

**真实执行拥有主机文件和网络权限，工作副本没有安全沙箱能力。** 固定版本用于确保执行的是审阅过的那一份代码，无法保证其行为安全。不要对陌生仓库使用这个选项。默认的单链接模式不会切换到真实执行。

### 开发者构建 Windows 版

在 Windows 的独立 Python 环境安装 `pandas`、`psutil` 和 `pyinstaller>=6.16`。在仓库根目录用 PowerShell 执行 `./desktop/build.ps1`。默认生成 `dist/desktop/FrameSprout.exe`。使用 `-Destination` 与 `-Scratch` 可以显式指定其他构建目录。程序内嵌 Python 运行时与依赖，重新分发前需检查软件许可及随附声明。
