# Origin 科研绘图 MCP 0.5.14

本机 Windows MCP：每个 MCP 会话使用独立 Python worker 和 Origin 实例，worker 内的 STA 线程串行执行请求。默认由 OriginLab 官方 `originpro` / OriginExt 创建会话；工作表、常用 XY 绘图、图层检查、保存及部分导出使用对象 API，拟合、样式和未迁移功能使用同一个应用对象的 OriginExt 或 LabTalk。模块级 `originpro` 状态只存在于所属 worker，未替换其全局代理。能力范围和验证证据见 `UPGRADE-STATUS.md`。

**安装状态：**本目录是可移植分发包。按安装指南配置 Python 后，通过 Codex 安装结果和 MCP 运行身份确认版本。

实测质谱可调用 `process_mass_spectra_background`，使用 Origin 自带功能扣除参考谱、将负值归零并按每组最大值归一化，输出「背景扣除」和「归一化」两个工作表。操作说明可从 `get_skill("mass-spectrum-background")` 读取。


Origin MCP 0.5.14 提供 `plan_spectrum_batch` 和 `run_spectrum_batch`，与本机 `research-cli origin` 共用文件读取、预处理、原生建图与续跑实现。可选图形模板及多面板组图。用 `inspect_plot_bindings` 读回原生图的实际数据来源。文本框、质谱峰标注和图题默认使用宋体（中文）及 Times New Roman（英文和数字）。既有命名文本框可用 `style_text_annotation` 更新。参数见 `get_skill("spectrum-batch")`。

## 安全与生命周期

- 会话创建 Origin 后，通过 Origin 内部 PID、进程映像和创建时间核验归属；不自动附着已有 Origin。`list_open_origin_windows` 可只读列出窗口，`connect_existing_origin` 明确拒绝附着。已有文件在隔离会话中以副本方式打开。
- `diagnose_origin_runtime` 报告 worker PID、Origin PID/映像/创建时间、窗口核验及后端。对象名只对当前会话有效；打开或新建项目后重新查询，不复用旧对象。
- 保存所需项目后调用 `release_origin_session`。未保存、窗口不可验证或进程身份变化时拒绝；通过后释放 COM 并正常退出该实例，等待退出结果。不按 PID 强制结束 Origin。
- 超时或崩溃时结果可能部分执行：停止自动重放写操作。若 worker 仍在运行，等待其结束并检查原会话；worker 退出后旧身份不可用于新 worker，查看 `list_open_origin_windows`、原项目及只读 `python -m origin_pro_mcp.orphans --json`，保留现场。无法核实归属或保存状态时不要自行关闭。
- daemon/worker 意外退出后，Origin 可能留存；不自动结束或清扫。若多个会话打开同一文件，须使用不同副本；跨 worker 文件路径冲突检查尚未实现。

## 运行配置

需要本机授权 Origin、Windows Python 3.10+ 和 `server/requirements.txt` 依赖。将 `mcp.json` 的 Python 命令指向安装这些依赖的解释器，并配置本机独立的锁文件。默认 `ORIGIN_PRO_MCP_BACKEND=originpro`；`com` 是显式选择的传统后端，启动失败后不会自动换绑或回退。禁用 daemon 的旧模式已移除；自动关闭弹窗和自动保存默认关闭。新建或加载项目须显式 `replace_current=True`，并先保存要保留的内容。

## 安装和回滚

1. 保存并释放所有当前任务；关闭正在使用旧版插件的聊天。记录当前版本与市场来源路径，以备恢复。
2. 将发布包解压到独立目录，在 Codex 已配置的本地 marketplace 清单中将 `origin-scientific-plotting` 的本地 `source.path` 指向该目录。使用 `codex plugin add origin-scientific-plotting@origin-research-local --json` 正式安装，并在新聊天加载工具。不要直接修改插件缓存。
3. 检查新聊天的初始化版本及 `diagnose_origin_runtime`，在合成数据上执行必要的读写与释放验证；若安装或加载失败，不把压缩包静态校验称为安装通过。
4. 回滚时先保存并释放当前会话，将 marketplace 的 source 恢复到此前版本目录，再通过同一 `codex plugin add` 安装旧版，在新聊天确认版本。已生成的项目文件不会自动回滚。

## 验证

```powershell
$env:PYTHONPATH='server/src'
$env:ORIGIN_PRO_MCP_INTEGRATION='1'
python -m unittest discover -s server/src/tests -v
python scripts/verify_plugin.py --originpro --plot --require-cold --integration --lockfile <新目录的daemon.json> --output <新目录>
```

冷启动验收会创建和正常关闭合成测试实例；开始前检查确无 Origin 进程。`verify_worker_isolation.py --originpro` 使用两个合成实例；`verify_worker_crash.py` 有意终止已核验的合成 Python worker，不强制终止 Origin。日志和合成产物不应与实际研究数据混淆。

上游 [Origin-Pro-MCP](https://github.com/youngminsw/Origin-Pro-MCP)，MIT 许可见 `server/LICENSE`；官方 API 说明见 [OriginLab External Python](https://docs.originlab.com/externalpython/)。
