# 质谱背景扣除与归一化

## When To Use

同一 Origin 工作表中有多组 m/z 与强度列，并有一组独立实测的背景谱。需要按 m/z 扣背景，将负值归零，再对每组强度归一化。

## 操作

1. 在本会话的 Origin 项目副本中读取原始工作表。按原表标记确认各组样品与背景的 m/z、强度列，列号从 1 开始。核对 m/z 严格递增和两列长度一致。背景谱与样品列由调用者明确指定。
2. 调用 `process_mass_spectra_background`，传入 `book_name`、`sheet_name`、`background_mz_col`、`background_intensity_col` 和 `groups`。每个组对象提供 `label`、`mz_col`、`intensity_col`。
3. 工具调用 Origin 的「分析 → 数学 → 减去参考数据」对每组样品扣除同一背景谱。使用 Origin 的线性插值和「仅减去公共范围」。工作表「背景扣除」包含每组的 m/z 与扣背景强度，使用 Origin 的数值替换将小于 0 的结果置 0。
4. 工具调用 Origin 的「归一化 → 除以最大值」，以每组归零后的最大强度为分母。工作表「归一化」包含对应的 m/z 与归一化强度。若某组扣背景后没有正值，报告无法归一化，不生成该组的归一化数值。

## 核验与保存

每组两张结果表的 m/z 列应逐点相同。核对扣背景强度非负、归一化峰值为 1（浮点精度内）、样品组别与列一一对应。保留完整原始谱，记录结果的公共 m/z 范围。将两个结果工作表保存到可编辑的 OPJU，核对保存后的项目内容。

来源：[减去参考数据](https://www.originlab.com/doc/X-Function/ref/subtract_ref)、[数值替换](https://www.originlab.com/doc/X-Function/ref/wreplace)、[归一化](https://www.originlab.com/doc/X-Function/ref/normalize)。
