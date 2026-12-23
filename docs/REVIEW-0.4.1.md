# FrameSprout v0.4.1 独立审查处理与验收记录

范围：三份桌面独立质量报告，目标提交 `e4c3322`（v0.4.0）。v0.4.1 为本地修复候选，并非已发布版本。保留 v0.4.0 的公开发布、原始审查文件与用户未提交改动；不启用远程工作流，不自动推送。

## 36 项统一处理清单

状态定义：**已实现**指当前源码中已有对应修复，须以本文件后续验收数据为准；**已核对**指原意见不成立或属于预期语义，不为凑数改动；**暂缓**指有价值但不是 0.4.1 核心修复；**未验证**指当前环境无充分实测证据。

| 编号 | 事项与最终决定 | 证据/处理位置 |
| --- | --- | --- |
| 01 | 已实现：显式 `--include` 的计算结果可选为真实输出；未确认目标不沿用旧变量。 | `analyze.py`、`model.py`、`regression.py`、`_probe.py`；`test_inference_reliability.py`、`test_regression_process.py` |
| 02 | 已实现：CSV 快照保留文本字段，区别前导零、空值拼写和小数格式；旧基线丢失原始拼写时要求重新审核。 | `values.freeze_csv`、`runner.py`、`probe_replay.py`；`test_csv_output_preserves_field_spelling_including_nulls`、`test_stale_pre_fix_numeric_csv_baseline_requires_review` |
| 03 | 已实现：重复键在容差预算内匹配，不把排序错配当差异；不可确认时标未验证。 | `values.align_rows/compare_tables`、`test_value_reliability.py` |
| 04 | 已实现：兼容 NumPy 布尔标量及 nullable boolean。 | `values.cell`、端到端 `test_nullable_boolean_and_column_change_are_not_unverified` |
| 05 | 已实现：切片/平移等非默认 RangeIndex 被保留；明确业务键且无序的完整默认位置逆序视为重排。 | `values.freeze`、`test_range_shift_in_a_real_program*`、`test_value_reliability.py` |
| 06 | 已核对：`e4c3322` 的 `only_right` 本来就是 `len(right_metrics - left_metrics)`，该审查意见不成立。增加非对称指标计数测试以防回归。 | `audit.compare_observations`、`test_compare_observations_reports_asymmetric_metric_counts` |
| 07 | 已实现：结构变化可明确判失败；缺失输出/不可比较输出仍为未验证。 | `values.compare_tables`、`regression.py`、`test_successful_execution_with_changed_output_schema_fails` |
| 08 | 已实现：`record` 默认可保存合法 0 行结果；`check` 原有默认行数约束不变，可显式配置 `min_rows=0`。 | `config.py`、`model.py`、`regression.py`、`test_empty_filtered_outputs_are_real_tables` |
| 09 | 已实现：没有数据的单指标汇总不冒充 0。 | `audit.total`、`test_total_returns_none_for_an_empty_grouped_table` |
| 10 | 已实现：异常类型、阶段、stderr 类别/字节数等可诊断信息；为隐私不直接保存任意程序原始 stderr 文本。 | `runner.drain_stderr`、`_worker.py`、`test_early_worker_exit_reports_diagnostics_without_leaking_stderr` |
| 11 | 已实现：有界进程等待、树清理及已存在工作目录拒绝复用；无法确认清理明确提示。 | `runner.stop`、`test_cleanup_wait_has_a_deadline_even_for_a_stuck_process`、`test_worker_stop_reaps_real_child_and_grandchild` |
| 12 | 已实现：CSV 捕获阶段先应用快照预算，避免通过结构检查后突然超预算。 | `runner.verify`、`values.MAX_CSV_BYTES`、`test_csv_snapshot_limit_is_applied_before_inspection` |
| 13 | 已实现/文档：允许录制后代码改变，报告保存基线/当前源码指纹，执行期间变动才阻断；不新增默认严格源码检查。 | `regression.py`、README、REGRESSION.md、端到端注释/语义改动验证 |
| 14 | 已核对：依赖缺失、超时、未产生可比较结果为未验证，真实可比较输出不同才失败；运行异常并非一律数值回归。 | `regression.repeat/exercise`、`test_mixed_results_missing_dependency_unstable_and_timeout` |
| 15 | 已实现：Windows 打包 worker 复用已验证的解包上下文，避免重复解包；网络本身的失败仍明确报告。 | `repository._frozen_context`、`test_frozen_worker_reuses_only_validated_pyinstaller_context` |
| 16 | 已实现：每个入口记录有界检查点，超时保留已完成入口与生成样本数量。 | `repo_engine.py`、`repository.py`、`test_run_repository_keeps_partial_report_on_timeout` |
| 17 | 已实现：桌面命令行解析附加参数、拒绝未知/不允许的选项、支持 UTF-8 JSON 与日志。 | `desktop/start.py`、`repository.desktop_arguments`、桌面可靠性测试 |
| 18 | 已实现：缺少 Tkinter 时友好提示；GUI 测试跳过而非阻断非 GUI 测试。 | `gui.py`、`test_gui_v4.py`、`test_gui_test_module_loads_when_tkinter_is_unavailable` |
| 19 | 已实现：GUI 状态区分完成、部分完成、未完成，提示失败细节。 | `gui.py`、`test_gui_detail_feedback_three_states_and_bounded_report_path` |
| 20 | 已实现：共用运行目录与报告链接边界校验，避免越界和错误重指向。 | `model.existing_run`、`cli.py`、`gui.py`、路径及链接测试 |
| 21 | 已实现：仅合法仓库标识/地址触发快捷路由，不误识别已有本地文件。 | `cli.py`、`test_local_file_is_not_a_repository_shortcut` |
| 22 | 已实现：复用运行时避免重复解包残留；文档告诉用户临时 runtime 不应随报告分享。 | `repository.py`、REPOSITORY.md；实际 EXE 验收见下方 |
| 23 | 部分处理：文档提示单文件启动等待，启动画面/onedir 作为体验增强暂缓，不谎称启动必然快速。 | REPOSITORY.md |
| 24 | 已实现部分：ZIP 存在性检查、关闭取消轮询、错误前一份报告不再可点。多个非法参数同时出现时的排序仅信息性建议，保留明确首项错误。 | `gui.py`、`test_invalid_second_request_does_not_offer_the_previous_report`、`test_gui_close_cancels_pending_poll` |
| 25 | 已实现：空表与空列的变异安全跳过。 | `scenarios.Change.apply/cases`、`test_audit_reliability.py` |
| 26 | 暂缓：多行扰动/自适应异常量级需明确生成语义及预算，不作为 0.4.1 兼容修复。 | `scenarios.py` 当前仍有首行和固定步长策略；后续设计 |
| 27 | 暂缓：日期/布尔关联未匹配、一对多、孤立键场景需明确定义有限域，避免生成不合法值；文档声明覆盖边界。 | `scenarios.unmatched`、GUIDE.md |
| 28 | 已核对/暂缓：现有 `atol` 是绝对误差定义；整数与同值浮点按数值相等；相对容差和严格 dtype 是新接口而非现有 Bug。 | `values.equal`、REGRESSION.md |
| 29 | 已实现部分：减少多指标差异的重复回放与缩小探测，仍要求必要的重复确定性验证；不缓存掉真实独立复核。 | `audit.Audit.pair`、`test_audit_reliability.py` |
| 30 | 已实现部分：支持非 ISO 日期边界及非法日期格式反馈；新增空值比例作为独立功能暂缓。 | `generate._parse_date/_boundaries`、日期边界测试、GUIDE.md |
| 31 | 暂缓：拆分 `replay.py` 属架构重构，不与可靠性修复混合。 | v0.5.0 候选；保留当前受限回放安全边界 |
| 32 | 已实现：关键误报/漏报都有独立回归测试。 | 新增七个专项测试文件；实际结果见下方 |
| 33 | 已实现：真实 CLI/subprocess 生命周期测试，包括稳定/失败/未验证、异常、超时等。 | `tests/test_regression_process.py`、`test_reliability_edges.py` |
| 34 | 已实现：包含 `--include`、`--samples`、`--key`、`--ordered`、`--atol`、非 UTF-8、空表等真实回归及值边界测试。 | `test_reviewed_gbk_input_order_keys_and_absolute_tolerance`；修复仅对本地 `iloc` 行切片开放，位置选列仍保持限制 |
| 35 | 已验收：本地源码 GUI、Windows EXE、在线默认路径、离线 ZIP、双版对照、参数及超时保留。 | 验收结果见下方；经网络权限确认后重新执行在线路径 |
| 36 | 未验证：Linux/macOS、真实 GitHub Actions、极大仓库/长期运行、完整第三方再分发许可。 | 不在本机可证明范围；未经授权不启用远程 CI |

## 旧套件真实迁移验收

用 `e4c3322` 对应的 v0.4.0 独立源码录制两套自造数据测试（不是篡改环境版本模拟）：

- 正常旧套件：0.4.1 `verify` 原结果返回 0；对金额列加 1 返回 1，旧套件字节保持不变。
- 辅助函数错误旧套件：0.4.0 原始录制保存 `variable:df`；0.4.1 拒绝直接验证，返回 2 并要求重新审核。
- 用 0.4.1 重新录制真实 `@display`，用 Python 标准库 `csv` 独立计算满足 `id > 2` 的预期行，完整预期表一致。以新文件名 `framesprout.cases.v2.json` 保存并验证返回 0，旧套件字节未修改。

## 当前补充修复与已完成复测

- 上午追加测试中 GBK 样例最后一次倒序测试原本返回 2（静态分析误把 `df.iloc[::-1]` 当作无法判定的位置选列）。修复 `analyze.py` 后单项真实 CLI 测试通过，保留全套原断言。
- `ruff check src tests desktop` 通过；`ruff format --check src tests desktop` 通过（52 个文件）。
- 已完成 Wheel + sdist 初次构建，使用 `uv pip install --offline --no-deps --target` 将 Wheel 安装到独立目录；`--version` 为 0.4.1；独立合成项目 `record → pin → verify` 返回 0 / 0 / 0。
- Tk 源码 GUI 本地 ZIP：3 入口回放通过、生成 5 份样本；双版本 ZIP 同样 3 入口通过；损坏 ZIP 显示未完成，可读取错误报告；不存在 ZIP 显示未开始且关闭旧报告入口。
- 在线 GUI 试跑：受限环境无法从 codeload.github.com 下载，正确提示换用本地 ZIP；在允许读取公开仓库的环境重跑，默认试跑 3 入口全部通过、5 样本，损坏 ZIP/缺失 ZIP 处理均通过。

## 最终全量测试与发行构建验收

- 新构建 Windows EXE（PyInstaller 6.22.3），SHA-256 `D9555A9BCF9AB2212670F56E03ADCF8B7DA2E9EBA40BECE7E8C1A6A8FB238B3A`。
- 实际窗口打开约 12.79 秒，正常关闭（退出 0）。单文件首次启动耗时随机器变化。
- 本地 ZIP 完整回放 3 入口、5 样本，退出 0；带 `--scan-only --entry ... --json` 的扫描退出 0，终端 JSON 与保存的 report.json 一致；损坏 ZIP 和禁止的 `--trusted` 参数退出 2，具有本地日志。
- 正常网络条件下默认公开 FrameSprout 仓库 3/3 入口通过，生成 5 样本，退出 0；原报告出现超时的 vehicle-sales 仓库固定提交 `f6f0a27119` 实际耗时 30.41 秒，回放 2 入口、部分完成 1 入口，生成 3 样本，99 次探测、3 条待复核线索，退出 1 符合受限回放的部分完成语义（不是超时）。均未执行陌生仓库源码。
- 在独立测试启动的进程中，仅暂停本次受控 worker 模拟超时：退出 2，约 134 秒，保留 3/3 入口、3 份样本和 HTML 报告；checkpoint 标记审计阶段未完成；无残留 worker、无运行时解包残留。测试通过。

全量 `python -B -m pytest -q -p no:cacheprovider --durations=10`：478 项收集，477 passed、1 skipped（Tk 显示初始化异常，557.54 秒），0 失败。随后将三项新增真实 GUI 窗口测试分别在独立 Python 进程中补跑，三项均通过（0.95/0.87/0.80 秒），覆盖了该 GUI 跳过项。不能把单进程结果写成 478 passed。

## 第二轮本地复验候选 02 · 2026-12-23

上一节为第一轮候选的历史验收，两次制品均为未公开发布的 0.4.1。第二轮修复一个影响 `record --samples` 的实际问题：

- 入口以 `encoding="utf-8-sig"` 读取合法无 BOM 的 UTF-8 CSV 时，首次候选能执行脚本，但保存审核套件时额外补上 BOM，指纹不再等于原件，`record` 错误退出 2。相同内容带 BOM 的对照组通过。
- 修复只改变从套件重建输入字节的步骤。保留旧套件格式，哪个 BOM 状态匹配已保存的输入指纹，就恢复哪个；两种都不匹配仍拒绝。没有重新生成基线，也没有放宽校验。
- 新增真实 CLI 的带/不带 BOM 两种参数化用例（含中文、CRLF 和输入篡改），修复前 1 失败 / 1 通过，修复后两者均通过。独立将首轮和新 Wheel 离线安装到不同目录，旧 Wheel 正常录制的有 BOM 套件由新 Wheel 复测返回 0；无 BOM 样本旧 Wheel `record` 返回 2，新 Wheel 的 `record → pin → verify` 均返回 0。移走原样本后重放字节与原件完全相同，原套件未被改写，改动内嵌输入的两个对照套件都在执行前被拒绝（退出 2）。
- 新 Wheel 中 29 个 Python 模块与当前源码逐字节相同；Ruff 检查、格式检查（52 个文件）及 `git diff --check` 通过。此问题属于已审阅本地代码的 Python CLI 回归流程；桌面 EXE 的仓库回放入口不提供这三个命令。
- 独立双表用例：同一脚本读取无 BOM/CRLF 的销售 CSV 和带 BOM/LF 的客户 CSV，用 ID 关联。新 Wheel 的 `record → pin → verify` 返回 0/0/0；移走原样本目录，两份复测输入仍各自与原件逐字节相同，关联后的中文结果与手算预期一致。
- 重新构建候选 02 的 Windows EXE：78,585,059 字节，SHA-256 `305DC5CBE60743E84743C1F19B41FE8661903BF7DD7BFA5B72BD2212CDC53BE5`。独立运行四个桌面用例：v0.4.0 离线 ZIP 完整回放（3 个入口、5 份样本）退出 0，指定 1 个入口扫描退出 0；这两次标准输出均与根报告 JSON 相同。损坏 ZIP 退出 2 并保存错误报告，禁止的 `--trusted` 参数退出 2 并记录原因。四次均没有残留运行时解包目录。此处没有把首轮的联网、超时实测重复计为第二轮实测。
- Windows 全量复测：`python -B -X utf8 -m pytest -q -p no:cacheprovider --durations=10` 退出 0，**480 passed in 635.04s**。该次完整运行 0 失败、0 跳过。未在 Linux/macOS 或远程 CI 运行；未验证完整第三方再分发许可。未提交、推送或发布。

## 候选 03：在候选 02 之后补修的范围（2026-12-23）

这是工作区 **0.4.1 的第三个本地候选**，不是新版本号，也不是公开发行。请按子目录及 SHA-256 辨认，不按文件名辨认。桌面“关于FrameSprout的修改”根目录有候选 02 报告的阅读副本；该报告和“FrameSprout v0.4.1 复验候选 02”里的报告内容相同（SHA-256 `485DBB37D67E17B3FFD8786542474D7F19CEEC858A0087C0FCEDD1BBFA741927`）。**候选 02 的四件制品及校验清单在 02 子目录**；根部报告不代表之后的补修，更不替代“FrameSprout v0.4.1 复验候选 03”的新制品和报告。

### 候选 02 独立复核

- 四件旧制品对其 `SHA256SUMS.txt` 为 4/4 匹配。独立核验时 Wheel/sdist 的 29 个 Python 模块均与当时源码相同（不是说它们仍等于 03 源码）。独立 pandas 项目两输入表：录制、固定、正确公式、错误公式、缺依赖、恢复依次返回 **0/0/0/1/2/0**。详见独立核验记录及本轮交付报告。
- 候选 02 自测 **480 passed in 635.04s**，独立全量 `independent-full-20261223.log` 为 **480 passed in 413.57s**。这两次不是同一次运行，独立 Wheel/EXE 核验报告也不是该全量日志。较早的一次 GBK 用例失败日志不代表此候选的最终状态；当前工作区并未为通过该用例而更换基线。

### 之后确认并补修的六项

| 范围 | 实际处理 | 用例或核查依据 |
| --- | --- | --- |
| 显式显示目标 | `@display` 的显式 hints 继续锁定辅助函数调用，不能回退到碰巧同名或先显示的值。 | `test_explicit_display_hint_still_targets_helper_call` |
| Windows 资源与清理 | 内存监测计入工作进程及后代的 RSS；Windows 可用时用 kill-on-close Job Object，在正常退出或终止时清理剩余后代。不是针对不可信程序的安全沙箱。 | `test_memory_monitor_accounts_for_child_process_tree`、`test_normal_worker_exit_reaps_background_descendants` |
| GUI 关闭 | 退出时取消正在运行的仓库 worker，而不是只取消界面定时器。 | `test_gui_close_cancels_running_worker`、`test_cancel_event_stops_repository_worker` |
| 命令行缩写 | 必须拼出完整的显式确认参数；如 `--tr` 不能替代 `--trusted`。 | `test_trusted_confirmation_flag_cannot_be_abbreviated` |
| 检查点 | 每次用唯一临时文件并原子替换；旧临时文件不阻断写入；超大检查点压缩时保留失败入口的 `at/error`。 | `test_checkpoint_save_survives_a_stale_temp_file`、`test_oversized_checkpoint_keeps_entry_failure_context` |
| Wheel 文档 | 不再把旧 0.4.0 文件名作为当前候选安装命令；区分可直接使用的 0.4.1 示例与其他发行版的实际文件名。 | 核对中英文 README、GUIDE 和 REPOSITORY；`pin` 不需要 `--trusted`。 |

这批工作涉及 `src/framesprout/{cli,gui,regression,repo_engine,repository,runner}.py` 和 5 个测试文件（desktop_reliability、gui_v4、regression_process、reliability_edges、runner_reliability），净增 **8 条测试**。原任务的修复过程显示 7 条测试先以 7 failed in 19.64s 退出；中途曾为 1 failed, 6 passed in 30.97s（后代回收），之后 7/7 在 32.03 秒内通过。独立 worker 取消用例另跑 1 passed in 0.81s。受影响模块 `affected-after-fixes.log` 为 **91 passed in 707.47s**。补修后的首次全量 `final-full-488.log` 为 **487 passed, 1 skipped in 621.99s**；跳过项为 `test_gui_close_cancels_pending_poll` 的本地 Tk/ttk `winTheme.tcl` 初始化。原任务另起进程联跑桌面可靠性和 GUI，命令实际输出 **45 passed in 29.89s**；两次不能相加冒充单次 488 全过。

源码指纹用于提示变化、辅助人工审阅与定位；不是签名，不是防篡改安全机制，也不能证明任意分析程序正确。以下不计入本候选：相对容差（rtol）、缺失值和多行扰动、日期/布尔类型的未匹配关联、拆分 replay.py、默认启动画面；留待 0.4.2/0.5.0 另行评估。

### 候选 03 成品与独立验收

- 独立构建 Windows EXE：78,591,380 字节，SHA-256 `B94A5CB6FA814536B896570176BDAC434326DBD675E5B9B5394E5A2A39E68AB3`；构建前后的功能源码清单指纹均为 `ADC733BFD9C9E6A38D702265CCAD921F2EB1DDF7DEC05C5396B5550DA507758D`。旧版 ZIP 离线回放 3 入口、5 样本（退出 0，39.11 秒），单入口扫描（0，26.47 秒），坏 ZIP（2，24.57 秒），完整/缩写的禁止参数（2，27.26/21.81 秒）；各自监测的进程与运行时解包目录无残留。
- 新 EXE 的独立超时测试：在只含 3 个测试入口的自制 ZIP 已有 3/3 入口和 3 份 CSV 的审计检查点，暂停本次分析 worker，不改程序 120 秒审计超时设置。端到端含冷启动 **199.11 秒**，不是 120 秒墙钟；退出 2、状态 `timeout`，3/3、三份 CSV 和 HTML/JSON/日志保留，标准输出与根 JSON 一致，观察不到遗留的工作进程和 `_MEI*`。独立创建和关闭 Windows Job Object 后，其实际工作树无存活后代。没有以真实负载撞击内存硬上限。
- 冻结 EXE 不带参数启动，20.85 秒看到真实默认窗口；关闭后退出 0（总计 25.04 秒），无工作进程或解包目录遗留。用同一版本源码的真实 Tk 窗口在 worker 存活时触发关闭协议：返回取消、worker 和线程结束，0.36 秒。冻结 EXE 自身**未验证运行中关窗**：控件自动化未能打开 ZIP 选择框，不把源码试验当作 EXE 全流程通过。
- 与源码隔离安装新 Wheel。独立人工审核的两表项目（无 BOM/CRLF 订单、带 BOM/LF 费率）手算“华东 64、华南 33”；录制、固定、正确、错误、缺依赖、恢复依次为 0/0/0/1/2/0，耗时 5.650/0.987/6.174/5.555/3.314/6.831 秒。改错公式时两值变为 90、50，缺依赖明确为 `unverified`，恢复后基线套件字节不变；两份输入从套件重建与原件相同。Wheel 的 29 个 Python 模块与源码及隔离安装目标逐字节一致。
- Ruff 检查及格式检查（52 文件）通过；`git diff --check` 未报告空白错误。核心公共 API、归档布局、文档见对应指南；真实命令及逐项证据在 03 子目录的验收报告及“验收证据”中。

**本轮最终回归**：Windows `python -B -X utf8 -m pytest -q -p no:cacheprovider --durations=10`：**487 passed, 1 skipped in 896.12s (0:14:56)**，退出 0；1 个跳过是 Tk/ttk 初始化（SKIPPED [1] tests\test_desktop_reliability.py:837）。首次两文件联跑在第40项 test_window_layout_controls_and_resize 的 Tk root.update() 处触发 Windows 0xC0000008，进程退出 -1073741816（38.41 秒）；待全量与独立 EXE 窗口实测均结束后，同命令严格串行再跑为 43 passed, 2 skipped in 16.06s（退出 0）；分别新启进程复跑上述窗口布局项和全量跳过的 test_gui_close_cancels_pending_poll，退出 0/0（1 passed in 1.93s；1 passed in 1.12s）。不能抹去首次异常，也不把分项补测算成单次全量全通过。

## 第四轮本地候选 04：关闭窗口时的取消（2026-12-23）

候选 03 后独立确认了两个可复现的缺口。它们与此前 Tk 窗口布局测试的 Windows 异常不是同一个结论。

1. **取消依赖可选的内存监控。** 原仓库 worker 在无 psutil、无法取得进程或随后无法读取 RSS 时退出监控循环，导致真实子进程在收到取消后继续运行。现在取消事件独立于 RSS 读取，暂时读不到内存时不丢失取消。无法读取内存时不能承诺仍能执行同等的 RSS 限额；原来的运行时限和 Windows 进程树清理路径保留。
2. **收到取消后还会开展下一项工作。** 现在在读取本地 ZIP/对照快照、公开快照分块下载和创建 worker 的边界检查取消，并记录为取消（错误状态、退出码 2），不再为已取消的工作启动下一次下载或新的 worker。已在系统中阻塞的单次读取/连接不保证被立即打断；若调用先报错，可返回传输错误。若运行目录尚未建立，不承诺生成空报告。

源码改动限于 `model.py`（取消的可识别异常）、`repository.py`（监测、启动和报告）、`snapshot.py`（分块读取取消）。新文件 `tests/test_repository_cancel.py` 的 7 个测试先在 03 源码全部失败（1.43 秒），修改后 7/7 通过（1.79 秒），未修改旧测试断言。测试用本地合成文件/响应和真实的无害休眠子进程，没有请求第三方仓库。

另建没有安装 psutil 的 Python 环境，运行实际仓库进程管理路径。只将 worker 负载替换为独立、可控的休眠进程与后代，未改产品的 90 秒默认时限。外部监视器独立核对 PID 和创建时刻：取消返回 `cancelled=true`（2.172 秒）；默认超时返回 `timed_out=true`（90.389 秒）。两次均观测到 6 个相关进程，结束后均无存活。超时报告在缺 psutil 时保守注明本进程不能确认后代清理；实测的外部检查不能当作每台机器的保证。

原生 Windows 中，纯 Tk 窗口和加载 FrameSprout 的闲置窗口各连续创建、布局、关闭 12 次，均成功；两文件串行复跑 44 通过、1 跳过（58.52 秒，`sizegrip.tcl` 初始化）。事后单独从同一 Python 基目录可读到 init.tcl、tk.tcl、sizegrip.tcl、winTheme.tcl；不能断言系统缺少安装文件，也不能将空窗口对照当作 03 的 0xC0000008 已修复。没有安装、重装或修改系统 Tcl/Tk。


三个原有窗口用例分别单开进程、保留原断言，pending_poll、running_worker、layout 各自通过（15.18/2.91/1.11 秒），不把分跑算进一次全量。

独立测试启动候选04源码的实际 Tk 窗口（隐藏显示以不抢焦点）与真实本地 ZIP 分析，确认 worker 正在运行后触发该窗注册的 WM_DELETE_WINDOW。1.60 秒内得到 cancelled=true，线程已退出，观察到的子进程均结束；冻结 EXE 没有相同步骤的直接通过证据。

新 Wheel 离线装到独立目录，29 个模块与源码逐字节一致，独立 pandas 项目的录制/固定/正确值/错误公式/缺依赖/恢复为 0/0/0/1/2/0。在干净无 psutil 的环境中用同一 Wheel 的实际 repo 命令离线扫描合成 ZIP，3 个入口全部 scanned，退出 0、1.181 秒，stdout 与根报告一致。Ruff 检查与 53 文件格式检查通过。

最终 Windows 全量 `python -B -X utf8 -m pytest -q -p no:cacheprovider --durations=10`：**494 passed, 1 skipped in 761.48s (0:12:41)**，退出 0；共 495 项。本次全量跳过位置 SKIPPED [1] tests\test_desktop_reliability.py:837。不把独立补测并入全量数字。

候选 04 的 Windows 免安装 EXE 重新构建，78,592,525 字节，SHA-256 `044EC3757DF83693B3F42356CAEAA5407168812C332ECB586F1B08CF74BB3504`。构建前/后/复核时功能源码清单一致。

| EXE 场景 | 退出 | 端到端耗时 | 实际结果 |
| --- | ---: | ---: | --- |
| 本地正常 ZIP 受限回放 | 0 | 27.28 秒 | 3 入口、5 样本，stdout 等于根 JSON，并保存 HTML/日志。 |
| 单入口 scan-only | 0 | 26.57 秒 | 1 入口完成扫描。 |
| 损坏 ZIP | 2 | 15.11 秒 | 明确诊断，报告和日志可用。 |
| 拒绝 --trusted / --tr | 2 / 2 | 16.44 / 22.99 秒 | 拒绝并记录原因，没有正常分析报告。 |
| 120 秒审计限时 | 2 | 135.58 秒 | 在 19.92 秒时仅暂停该测试的实际 worker；该时刻检查点 3/3 且有 3 CSV。最终 timed_out=true，保留 3/3、3 CSV、HTML/JSON/run.log/worker.log，stdout 与根 JSON 相同，worker 所属 Job 已核实，未见遗留 PID 或本次解包目录。 |

冻结 EXE 的真实默认窗口可被识别，测试实例正常退出（110.02 秒含等待），无进程或解包目录残留；本轮界面控制未能让它启动选定的本地 ZIP，观察器未发现活跃 worker 或报告，因此**不能证明冻结版在运行中关窗已通过**。
