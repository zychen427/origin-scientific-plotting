# Origin 0.5.5 批量质谱、曲线核验和文本框

## 批量绘图

MCP 入口 `plan_spectrum_batch(manifest_path)` 做只读预检。`run_spectrum_batch(manifest_path)` 在一个 Origin worker 内读取文件并完成数据处理、建图、核验、保存、重开和导出。`$research-cli` 的 Origin 命令使用同一个入口，参数相同。Excel 的工作表、起始行和列号必须明确，文件可用 .xlsx、.xlsm、.csv、.tsv。

```json
{
  "source": "原始质谱.xlsx",
  "sheet": "测试结果",
  "start_row": 2,
  "groups": [
    {"label": "样品 A", "mz_col": 1, "intensity_col": 2},
    {"label": "样品 B", "mz_col": 3, "intensity_col": 4}
  ],
  "plot": "sticks",
  "background": {"mz_col": 5, "intensity_col": 6, "negative": "zero"},
  "normalization": "max",
  "template": "图形模板.otpu",
  "panel": {"rows": 1, "columns": 2, "share_x": true, "share_y": false},
  "checkpoint_every": 1,
  "width": 1600,
  "formats": ["png", "tif"],
  "output_dir": "质谱输出"
}
```

- `template`、`panel`、`background` 均可省略。模板沿用 Origin 的 .otp 或 .otpu。组图共享的是显式统一的坐标范围，各面板仍可独立编辑。
- `negative` 为 `keep` 或 `zero`。扣背景使用公共 m/z 覆盖范围内的线性插值。背景配置的 `grid` 默认 `sample`，仅使用样品实测 m/z。连续谱可指定 `union`，利用样品和参考谱 m/z 的并集，新增插值点的来源行为 0。`normalization` 可单独设为 `none` 或 `max`，后者按各组最大值归一化。新批处理保留原始选中数据及源行；原有单独执行的 `process_mass_spectra_background` 保留其原生 Origin 行为。
- `checkpoint_every` 用于指定每完成几组保存一次已验证检查点。新任务需要独立输出目录，生成 `batch.json`、`spectra.opju` 和图片。通常在新的隔离会话中执行。10 组批次可按恢复成本显式选择间隔 5；若在下一次检查点提交前中断，最多需重做最近 5 组。默认间隔仍是 1。
- 用 `resume=true` 续跑时沿用原清单。服务复查最后一份保存项目的哈希、曲线绑定和已完成的图片，只重新导出缺少的文件。已有但哈希异常的文件需先核实。若保存已结束而重开核验中断，日志记有候选工程时会比对哈希并重新核验后提交；无归属记录的同名文件由操作者检查。异常退出若遗留 `batch.lock`，先核对同名工作目录和 worker 状态，再处理锁文件。
- 同一张图上可用 `inspect_plot_bindings` 查看实际工作簿、工作表、X、Y 和误差棒角色。对矩阵图、隐式 X 或无法解析的曲线，工具报告未核实。

## 文本框

`annotate(kind="text")`、`annotate_spectrum` 和新批处理图名都把中文设为宋体、英文字母和数字设为 Times New Roman。已有命名文本框用 `style_text_annotation(graph_name, name, layer=1)` 更新，用 `inspect_text_annotation` 查看 Origin 保存的字体和字号。显式指定字体的文字保留原字体，同一文本框中其余文字按上述中英文规则补全。默认保留原字号和位置，可用 `font_size` 单独指定字号。

曲线绑定读取使用 Origin 的 [DataPlot::GetDataRange](https://www.originlab.com/doc/OriginC/ref/DataPlot-GetDataRange) 和 [XYRange::GetDatasetNames](https://www.originlab.com/doc/OriginC/ref/XYRange-GetDatasetNames)。

