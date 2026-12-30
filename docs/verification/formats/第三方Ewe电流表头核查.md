# 第三方电化学 TXT / CSV 的列名与单位兼容核查

BioLogic EC-Lab 官方资料中的数据列示例包含工作电极电位 `Ewe/V`、平均电流 `<I>/mA`、`time/s` 与控制状态列；CV 示例另有 `<I>/µA`。依据为厂商 [AN13（EQCM 数据处理）](https://my.biologic.net/wp-content/uploads/2019/08/eqcm_electrochemistry-an13.pdf#page=4)、[AN27（电化学欧姆降）](https://my.biologic.net/wp-content/uploads/2019/08/battery-corrosion-ohmic-drop_electrochemistry-an27.pdf#page=4)。本次只使用这些公开列名设计合成数值测试，不使用实验室真实数据，也不根据列名声称设备型号或采样方法。

先前通用文本解析需要首列为可识别坐标，且不识别 `Ewe`、`<I>`；上述两列表、带状态列的多列表均会无法打开。现在独立的 EC-Lab 风格表头入口识别这种明确带单位的列，不修改原厂 CHI BIN 或 TXT 解析。

- 识别工作电极电位、绝对电流和时间的明确列名及单位，允许任意列顺序、逗号、制表符或分号分隔；非逗号分隔时支持小数逗号。支持 UTF-8、UTF-16 和含 µ 的常见旧编码。电位转换为 V、电流转换为 A、时间转换为 s，保留原始采样顺序及辅助数值列，不排序、不重建重复时间。
- 两列电位和电流直接生成电位–电流曲线。若同一表还有时间列，则也提供时间–电流和时间–电位供选择。若存在不同的瞬时电流和平均电流，不合并成一个伪造值。未知实验方法、参比和面积保持未知，不能将电流密度列直接当作绝对电流。不能确定的第三方元数据不从已打开的其他曲线填充。
- 包含阻抗实部/虚部等阻抗字段的表不走本入口，避免将阻抗测量的附带 DC 偏置当作极化曲线；普通无特征文件仍使用已有读取路径，不改变 CHI。缺列、非有限、重复列或歧义坐标明确报错。这里只覆盖已核对的数值 TXT/CSV 列式导出，不声称完整读取 EC-Lab 所有专有格式、软件版本或阻抗变种。

## 核查

```powershell
python -X utf8 -m pytest -q tests/formats tests/reporting/test_grid.py tests/desktop/test_controllers.py
```

测试经过真实桌面桥接的打开文件入口，并验证导出的 VoltLab 原始 CSV 再打开后不丢失主数据、原始面积/参比保持未知。所有数值由合成样本构造；Windows 实际第三方软件导出的文件与界面验收仍待本机，无需连接仪器。
