---
name: multi-step-analysis
description: >-
  多步骤数据分析编排：把数据导入、清洗、统计分析、可视化、报告生成五段编排成一条可复跑、可续跑的链。
  每段写检查点与中间产物，失败可从上一段续跑；run.log 记录证据链；报告数字由各段 JSON 机械回填，
  保证正文数字、表格、图形同源、可回算。
---

# 多步骤数据分析 Agent

把一条真实分析任务从"原始表 + 一句需求"推进到"可交回的报告"，导入、清洗、分析、可视化、报告五段在同一环境里串通，
每段留下检查点与证据，失败可续跑，数字同源可回算。

## 何时使用

- 需求是多步骤的：导入数据 → 核对字段 → 清洗 → 统计 → 出图 → 写报告，每一步依赖上一步产物。
- 输入是 CSV 或 SQLite 表（本课题固定案例含 UCI Concrete/Iris/Wine）。
- 需要交付：清洗表、统计结果、图表、报告、以及能重跑的证据链。

## 不做什么（硬约束，正对通用 Agent 多步分析失败模式）

1. **任务边界不清**：先 `probe` 定位哪张表、哪些列是数值/分组，字段映射写进检查点，不"读到哪算哪"。
2. **输入输出不固定**：每段产物路径固定（imported.csv / cleaned.csv / stats.json / figures/ / report.md），换同结构数据照跑。
3. **过程不可复核**：`run.log` + `checkpoints/` + 各段 JSON 构成完整证据链，不是只剩结论和截图。
4. **关键证据缺失**：清洗删了多少行、按什么规则、异常怎么定，都写进 `clean_summary.json`。
5. **失败后无法定位/恢复**：每段完成写检查点，`--from-stage` 从失败段续跑，不必从头再来。
6. **报告数字不准确**：报告由各段 JSON 机械回填，正文/表格/图形同源，`verify` 校验一致。

## 工作流程

### 一条命令跑完整链

```bash
python scripts/pipeline.py run --table <表> [--table-name <sqlite表名>] \
  [--group <分组列> --value <连续列>] --case-id <case_id> --out /app/output
```

五段自动依次执行：

1. **import**：读表（CSV/SQLite/Excel），产出 `imported.csv` + 字段映射（数值/分类/缺失数）。
2. **clean**：缺失哨兵标记（不填补）、全列重复删除、异常值标记，产出 `cleaned.csv` + `clean_summary.json`（前后行数、删除行数、规则）+ `missing_log.json`。
3. **analyze**：描述统计 + 推断统计（先 Shapiro/Levene 假设检验，2 组 t/MWU、3+ 组 ANOVA/KW + 效应量），产出 `stats.json`。
4. **visualize**：箱线图（均值±SE 误差线、色盲友好配色），产出 `figures/*.png`（300 dpi）+ `*.pdf` + `figures.json`。
5. **report**：由各段 JSON 机械回填，产出 `report.md`（数据概况、描述统计表、推断统计、图表、复现）。

最后组装 `result.json`。

### 失败续跑（检查点回退）

若某段失败（如 visualize 报错），已完成的检查点保留：

```bash
python scripts/pipeline.py run --table <表> --group <分组> --value <连续> \
  --case-id <case_id> --from-stage visualize --out /app/output
```

只重跑 visualize 及之后各段，前段产物不重算。

### 自检

```bash
python scripts/pipeline.py verify --out /app/output
```

检查：(1) 证据链文件是否齐全；(2) 报告数字与 `stats.json` / `clean_summary.json` 是否一致（数字回填正确）。

## 输出结构（/app/output 下）

- `result.json`：结构化结果（case_id、状态、清洗摘要、统计、图表、复现信息）。
- `report.md`：数字回填的报告（正文/表格/图形同源）。
- `imported.csv` / `cleaned.csv`：导入表 / 清洗表。
- `clean_summary.json` / `missing_log.json` / `stats.json` / `figures.json`：各段产物。
- `figures/*.png`（300 dpi）+ `*.pdf`：图件。
- `run.log` + `checkpoints/` + `snapshot.json`：证据链与复现信息。

## 异常与边界

- **空表 / 列缺失**：报告"字段缺失"，不静默跳过。
- **类型不符**：数值/分类判定结果写进字段映射，可疑时标注。
- **除零 / 组内方差为零**：假设检验/效应量报"无法计算"，不伪造。
- **编码错误**：自动探测编码重读；失败则报错停止。
- **数据库连接失败 / 权限不足**：报错停止，`status=failed`。
- **缺失比例过高**：报告缺失率，说明口径，不臆造。

## 自查清单（提交前）

- [ ] 五段产物齐全，路径固定。
- [ ] 清洗规则、删除行数、缺失/异常处理有记录。
- [ ] 统计方法有假设检验依据，效应量随 p 值给出。
- [ ] 图表与源数据一致。
- [ ] 报告数字与各段 JSON 一致（`verify` 通过）。
- [ ] `run.log` + `checkpoints/` + `snapshot.json` 完整可复跑。
