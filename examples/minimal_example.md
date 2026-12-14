# 最小调用示例（示意，非正式案例结果）

用 Iris 数据（本课题固定案例之一）说明接口。正式案例由平台提供。

## 1. 输入

`iris.csv`（150 行 × 5 列），要回答"三种鸢尾在花瓣长度上有没有差异，并出图、写报告"。

## 2. 调用

```bash
# 一条命令跑完整链
python scripts/pipeline.py run --table ./input/iris.csv --group species --value petal_length --case-id iris_demo --out ./output
# 自检证据链与数字回填
python scripts/pipeline.py verify --out ./output
```

## 3. 示意输出（标为示例）

- 清洗：150 行 → 149 行（删除 1 行全列重复——即 Fisher Iris 已知的重复观测），缺失哨兵标记 0。
- 推断：三组方差不齐 → 自动选 Kruskal-Wallis H，H≈129.5，p<0.001，ε²≈0.875。
- 图表：`figures/boxplot.png` + `.pdf`。
- 报告：`report.md` 数字由 `stats.json`/`clean_summary.json` 回填；`verify` 返回 `clean=true`。

**注意**：以上为示意，用于说明接口与流程，不代表任何正式案例结果。
