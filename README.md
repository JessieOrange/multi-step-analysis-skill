# multi-step-analysis — 多步骤数据分析编排 Skill

一个可被 Agent 调用的多步分析编排 Skill：把导入、清洗、统计分析、可视化、报告生成五段串成一条可复跑、可续跑的链，
每段写检查点，失败可回退，报告数字由各段 JSON 机械回填（同源可回算）。

## 核心特性

- **五段串通**：import → clean → analyze → visualize → report，每段读上一段产物。
- **检查点 + 失败回退**：`--from-stage` 从失败段续跑，不重算前段。
- **证据链**：`run.log` + `checkpoints/` + 各段 JSON + 输入 sha256，可完整复跑。
- **报告数字回填**：report.md 数字由 stats.json / clean_summary.json 机械回填，verify 校验一致。

## 目录

```
SKILL.md                工作流与硬约束
scripts/pipeline.py     编排流水线（run/report/verify）
examples/minimal_example.md 最小调用示例（示意）
```

## 依赖

- Python ≥ 3.9，`pandas`、`numpy`、`scipy`、`matplotlib`（平台 `scientific-python` 工具提供）。

## 调用方式

Agent 按 `SKILL.md` 执行；`run` 一条命令跑完整链，`verify` 自检，失败用 `--from-stage` 续跑。

## 适用与限制

- **适用**：从原始表到报告的完整分析链（组间比较/相关/分布 + 报告）。
- **不适用**：实验设计、统计方法创新、论文写作（题面明确排除）。
- **限制**：字段单位与类型以题面材料为准，口径不明记录不臆造。
