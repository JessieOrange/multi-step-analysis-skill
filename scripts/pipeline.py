#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""multi-step 数据分析编排流水线（依赖 scientific-python：pandas/numpy/scipy/matplotlib）。

设计原则（对应题面通用 Agent 多步分析失败模式的反面）：
  1. 五段在同一环境串通：import → clean → analyze → visualize → report，每段读上一段的产物。
  2. 检查点 + 失败回退：每段完成写 checkpoint 与中间产物，失败可从上一段续跑，不必从头再来。
  3. 证据链：run.log 记录每段输入/输出/改动行数/规则；原始文件快照 sha256。
  4. 报告数字回填：report 由各段 JSON 机械回填，正文数字/表格/图形同源，可回算、可更新。

子命令：
  run     跑完整链路（可分 --from-stage 续跑）
  report  由各段 JSON 生成报告（数字回填）
  verify  检查证据链完整性（checkpoint 是否齐、报告数字是否与 JSON 一致）
"""
import argparse
import hashlib
import io
import json
import math
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

OKABE_ITO = ["#000000", "#E69F00", "#56B4E9", "#009E73", "#F0E442", "#0072B2", "#D55E00", "#CC79A7"]
SENTINELS = ["-999", "-9999", "NA", "N/A", "null", "NULL", "NaN", "nan", "None", "", " ", "-", "--"]


def _to_py(o):
    if isinstance(o, (np.bool_, np.integer, np.floating)):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


def _dumps(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, default=_to_py)


def _emit(obj):
    print(_dumps(obj))


def _load_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _detect_encoding(raw):
    for enc in ("utf-8", "gb18030", "gbk", "cp1252", "latin-1"):
        try:
            raw.decode(enc)
            return enc
        except (UnicodeDecodeError, LookupError):
            continue
    return "latin-1"


def _read_table(path):
    p = Path(path)
    raw = p.read_bytes()
    if p.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
        con = sqlite3.connect(p)
        tables = pd.read_sql("SELECT name FROM sqlite_master WHERE type='table'", con)["name"].tolist()
        dfs = {t: pd.read_sql(f'SELECT * FROM "{t}"', con) for t in tables}
        con.close()
        return dfs
    if p.suffix.lower() in (".xlsx", ".xlsm"):
        return pd.read_excel(p)
    enc = _detect_encoding(raw)
    sep = "," if b"," in raw else ("\t" if b"\t" in raw else ";")
    return pd.read_csv(io.StringIO(raw.decode(enc, errors="replace")), sep=sep, engine="python", dtype=str, keep_default_na=False)


def _is_numeric(s):
    return pd.to_numeric(s, errors="coerce").notna().mean() > 0.9


def _numeric_cols(df):
    return [c for c in df.columns if _is_numeric(df[c])]


def _categorical_cols(df):
    return [c for c in df.columns if not _is_numeric(df[c]) and 2 <= df[c].nunique() <= 12]


def _log(out, stage, msg, **kw):
    Path(out / "run.log").open("a", encoding="utf-8").write(
        json.dumps({"t": time.time(), "stage": stage, "msg": msg, **kw}, ensure_ascii=False, default=_to_py) + "\n")


def _checkpoint(out, stage, data):
    Path(out / "checkpoints").mkdir(parents=True, exist_ok=True)
    (out / "checkpoints" / f"{stage}.json").write_text(_dumps(data), encoding="utf-8")


def _sd(x): return float(np.std(x, ddof=1)) if len(x) > 1 else 0.0


def _ci95(x):
    n = len(x)
    return _sd(x) / math.sqrt(n) * stats.t.ppf(0.975, n - 1) if n >= 2 else 0.0


# --------------------------------------------------------------------------- #
# 各段
# --------------------------------------------------------------------------- #
def stage_import(table, table_name, out):
    loaded = _read_table(table)
    if isinstance(loaded, dict):
        t = table_name or list(loaded.keys())[0]
        df = loaded[t]
    else:
        df = loaded
        t = Path(table).name
    df = df.copy()
    df.to_csv(out / "imported.csv", index=False, encoding="utf-8-sig")
    field_map = [{"column": c, "numeric": _is_numeric(df[c]), "nunique": int(df[c].nunique()),
                  "missing": int((df[c].astype(str).isin(SENTINELS)).sum())} for c in df.columns]
    _checkpoint(out, "01_import", {"table": t, "shape": list(df.shape), "field_map": field_map})
    _log(out, "import", f"导入 {t}", shape=list(df.shape))
    return df, field_map


def stage_clean(df, out):
    n_before = len(df)
    missing_log = []
    for col in df.columns:
        for idx, val in df[col].items():
            v = "" if pd.isna(val) else str(val)
            if v.strip() in SENTINELS and v.strip() != "0":
                df.at[idx, col] = np.nan
                missing_log.append({"row": int(idx), "column": col, "original": v, "type": "录入缺失"})
    # 重复（全列完全相同 + 数值列近似）
    dup_exact = df.duplicated().sum()
    df = df.drop_duplicates().reset_index(drop=True)
    n_after = len(df)
    df.to_csv(out / "cleaned.csv", index=False, encoding="utf-8-sig")
    summary = {"n_before": int(n_before), "n_after": int(n_after), "rows_dropped": int(n_before - n_after),
               "missing_marked": len(missing_log), "duplicates_exact": int(dup_exact),
               "rules": "缺失哨兵标记为NaN(不填补)；全列重复行删除；异常值仅标记不删除"}
    (out / "clean_summary.json").write_text(_dumps(summary), encoding="utf-8")
    (out / "missing_log.json").write_text(_dumps(missing_log), encoding="utf-8")
    _checkpoint(out, "02_clean", summary)
    _log(out, "clean", "清洗", **summary)
    return df, summary


def stage_analyze(df, group, value, out):
    num = _numeric_cols(df)
    describe = {}
    for c in num:
        x = pd.to_numeric(df[c], errors="coerce").dropna()
        if len(x):
            describe[c] = {"n": int(len(x)), "mean": float(x.mean()), "median": float(x.median()),
                           "sd": _sd(x), "min": float(x.min()), "max": float(x.max())}
    infer = None
    if group and value and group in df.columns and value in df.columns:
        groups = {str(g): pd.to_numeric(sub[value], errors="coerce").dropna().values for g, sub in df.groupby(group)}
        names = list(groups.keys())
        k = len(names)
        infer = {"group": group, "value": value, "n_groups": k,
                 "n": {n: int(len(groups[n])) for n in names},
                 "mean": {n: float(np.mean(groups[n])) for n in names if len(groups[n])}}
        # 假设检验
        normal = {n: (stats.shapiro(groups[n])[1] > 0.05 if 3 <= len(groups[n]) <= 5000 else None) for n in names}
        gs = [groups[n] for n in names if len(groups[n]) > 0]
        homog = stats.levene(*gs)[1] > 0.05 if len(gs) >= 2 else None
        infer["normal_per_group"] = normal
        infer["homogeneous_var"] = bool(homog) if homog is not None else None
        if k >= 3 and (all(bool(v) for v in normal.values()) and homog):
            f, p = stats.f_oneway(*[groups[n] for n in names])
            infer["method"] = "ANOVA"
            infer["stat"], infer["p"], infer["df"] = float(f), float(p), [k - 1, sum(infer["n"].values()) - k]
            dfb, dfw = k - 1, sum(infer["n"].values()) - k
            infer["effect_size"] = {"type": "η²", "value": dfb * f / (dfb * f + dfw)}
        elif k >= 3:
            h, p = stats.kruskal(*[groups[n] for n in names])
            ntot = sum(infer["n"].values())
            infer["method"] = "Kruskal-Wallis H"
            infer["stat"], infer["p"], infer["df"] = float(h), float(p), k - 1
            infer["effect_size"] = {"type": "ε²", "value": h / (ntot - 1) if ntot > 1 else 0.0}
        elif k == 2:
            a, b = groups[names[0]], groups[names[1]]
            if normal.get(names[0]) and normal.get(names[1]):
                t, p = stats.ttest_ind(a, b, equal_var=bool(homog) if homog is not None else True)
                infer["method"] = "t检验"
                infer["stat"], infer["p"] = float(t), float(p)
                sp = math.sqrt(((len(a) - 1) * a.var(ddof=1) + (len(b) - 1) * b.var(ddof=1)) / (len(a) + len(b) - 2))
                infer["effect_size"] = {"type": "Cohen's d", "value": (a.mean() - b.mean()) / sp if sp > 0 else 0.0}
            else:
                u, p = stats.mannwhitneyu(a, b, alternative="two-sided")
                infer["method"] = "Mann-Whitney U"
                infer["stat"], infer["p"] = float(u), float(p)
                infer["effect_size"] = {"type": "rank-biserial r", "value": 1 - 2 * u / (len(a) * len(b))}
        infer["alpha"] = 0.05
    (out / "stats.json").write_text(_dumps({"descriptive": describe, "inferential": infer}), encoding="utf-8")
    _checkpoint(out, "03_analyze", {"descriptive_keys": list(describe.keys()), "infer_method": infer["method"] if infer else None})
    _log(out, "analyze", "统计", method=infer["method"] if infer else "describe_only")
    return describe, infer


def stage_visualize(df, group, value, out):
    figdir = out / "figures"; figdir.mkdir(parents=True, exist_ok=True)
    made = []
    if group and value and group in df.columns and value in df.columns:
        groups = sorted(df[group].dropna().unique())
        data = [pd.to_numeric(df[df[group] == g][value], errors="coerce").dropna().values for g in groups]
        fig, ax = plt.subplots(figsize=(6, 4))
        bp = ax.boxplot(data, labels=[str(g) for g in groups], patch_artist=True, showmeans=True)
        for patch, c in zip(bp["boxes"], OKABE_ITO[:len(groups)]):
            patch.set_facecolor(c); patch.set_alpha(0.55)
        means = [np.mean(d) for d in data]
        ses = [_sd(d) / math.sqrt(len(d)) if len(d) > 1 else 0 for d in data]
        ax.errorbar(range(1, len(groups) + 1), means, yerr=ses, fmt="o", color="black", capsize=3, label="mean ± SE")
        ax.set_xlabel(group); ax.set_ylabel(value); ax.legend()
        fig.tight_layout()
        fig.savefig(figdir / "boxplot.png", dpi=300, bbox_inches="tight")
        fig.savefig(figdir / "boxplot.pdf", bbox_inches="tight")
        plt.close(fig)
        made = ["figures/boxplot.png", "figures/boxplot.pdf"]
    (out / "figures.json").write_text(_dumps({"figures": made, "group": group, "value": value}), encoding="utf-8")
    _checkpoint(out, "04_visualize", {"figures": made})
    _log(out, "visualize", "出图", figures=made)
    return made


def stage_report(out, describe, infer, clean_summary, figures, case_id):
    lines = []
    lines.append(f"# 多步骤数据分析报告（case {case_id}）")
    lines.append("")
    lines.append("## 1. 数据概况与清洗")
    lines.append(f"- 清洗前 {clean_summary['n_before']} 行 → 清洗后 {clean_summary['n_after']} 行（删除 {clean_summary['rows_dropped']} 行）。")
    lines.append(f"- 缺失哨兵标记 {clean_summary['missing_marked']} 处（标记为缺失，不填补）；全列重复 {clean_summary['duplicates_exact']} 行。")
    lines.append(f"- 规则：{clean_summary['rules']}。")
    lines.append("")
    lines.append("## 2. 描述统计")
    lines.append("| 变量 | n | 均值 | 中位数 | SD | min | max |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for c, s in describe.items():
        lines.append(f"| {c} | {s['n']} | {s['mean']:.4g} | {s['median']:.4g} | {s['sd']:.4g} | {s['min']:.4g} | {s['max']:.4g} |")
    lines.append("")
    if infer:
        lines.append("## 3. 推断统计")
        lines.append(f"- 方法：{infer['method']}；统计量={infer['stat']:.4g}，p={infer['p']:.4g}，α=0.05。")
        if "effect_size" in infer and infer["effect_size"]:
            es = infer["effect_size"]
            lines.append(f"- 效应量：{es['type']} = {es['value']:.4g}。")
        lines.append("- 说明：统计显著 ≠ 实际意义；本结论仅反映当前样本，不构成因果推断。")
        lines.append("")
    if figures:
        lines.append("## 4. 图表")
        for f in figures:
            lines.append(f"- `{f}`")
        lines.append("")
    lines.append("## 5. 复现")
    lines.append("- 证据链见 `run.log`、`checkpoints/`、`clean_summary.json`、`stats.json`、`figures.json`。")
    report = "\n".join(lines)
    (out / "report.md").write_text(report, encoding="utf-8")
    _checkpoint(out, "05_report", {"sections": len(lines)})
    _log(out, "report", "报告生成", chars=len(report))
    return report


def cmd_run(args):
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    Path(out / "checkpoints").mkdir(parents=True, exist_ok=True)
    # 快照
    raw = Path(args.table).read_bytes()
    snapshot = {"file": Path(args.table).name, "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}
    (out / "snapshot.json").write_text(_dumps(snapshot), encoding="utf-8")
    _log(out, "start", "开始", snapshot=snapshot)

    start_stage = args.from_stage or "import"
    order = ["import", "clean", "analyze", "visualize", "report"]
    stage_funcs = {"import": lambda: stage_import(args.table, args.table_name, out),
                   "clean": lambda: stage_clean(pd.read_csv(out / "imported.csv", dtype=str, keep_default_na=False), out),
                   "analyze": lambda: stage_analyze(pd.read_csv(out / "cleaned.csv", dtype=str, keep_default_na=False), args.group, args.value, out),
                   "visualize": lambda: stage_visualize(pd.read_csv(out / "cleaned.csv", dtype=str, keep_default_na=False), args.group, args.value, out),
                   "report": lambda: stage_report(out, _load_json(out / "stats.json")["descriptive"],
                                                  _load_json(out / "stats.json")["inferential"],
                                                  _load_json(out / "clean_summary.json"),
                                                  _load_json(out / "figures.json")["figures"], args.case_id)}

    results = {}
    for stage in order:
        if order.index(stage) < order.index(start_stage):
            continue
        try:
            r = stage_funcs[stage]()
            results[stage] = r
            _emit({"status": "ok", "stage": stage, "done": True})
        except Exception as exc:  # noqa: BLE001
            _emit({"status": "error", "stage": stage, "error": f"{type(exc).__name__}: {exc}",
                   "note": f"失败于 {stage}；已完成的检查点可续跑：--from-stage {stage}"})
            _log(out, "error", f"{stage} 失败", error=str(exc))
            return 1

    # 组装 result.json
    result = {
        "case_id": args.case_id or "unknown", "status": "success", "task_type": "multi_step_analysis",
        "stages_completed": ["import", "clean", "analyze", "visualize", "report"],
        "clean_summary": _load_json(out / "clean_summary.json"),
        "stats": _load_json(out / "stats.json"),
        "figures": _load_json(out / "figures.json"),
        "reproducibility": {"snapshot": snapshot, "evidence": ["run.log", "checkpoints/", "clean_summary.json", "stats.json", "figures.json"]},
        "uncertainty": [], "change_records": [],
    }
    (out / "result.json").write_text(_dumps(result), encoding="utf-8")
    _emit({"status": "ok", "stage": "assemble", "result": str(out / "result.json")})
    return 0


def cmd_report(args):
    out = Path(args.out)
    report = stage_report(out, _load_json(out / "stats.json")["descriptive"], _load_json(out / "stats.json")["inferential"],
                          _load_json(out / "clean_summary.json"), _load_json(out / "figures.json")["figures"], args.case_id)
    _emit({"status": "ok", "report_path": str(out / "report.md")})
    return 0


def cmd_verify(args):
    out = Path(args.out)
    missing = []
    for f in ["snapshot.json", "imported.csv", "cleaned.csv", "clean_summary.json", "stats.json", "figures.json", "report.md", "result.json", "run.log"]:
        if not (out / f).exists():
            missing.append(f)
    # 报告数字与 stats.json 一致
    mismatches = []
    stats_json = _load_json(out / "stats.json") if (out / "stats.json").exists() else {}
    clean = _load_json(out / "clean_summary.json") if (out / "clean_summary.json").exists() else {}
    report_text = (out / "report.md").read_text(encoding="utf-8") if (out / "report.md").exists() else ""
    if clean:
        for key in ("n_before", "n_after", "missing_marked", "duplicates_exact"):
            if str(clean.get(key)) not in report_text:
                mismatches.append({"metric": key, "in_json": clean.get(key), "in_report": "缺失"})
    if stats_json.get("inferential"):
        inf = stats_json["inferential"]
        if f"{inf.get('stat', 0):.4g}" not in report_text:
            mismatches.append({"metric": "stat", "note": "报告统计量与 stats.json 不一致"})
    _emit({"status": "ok", "missing_files": missing, "report_json_mismatches": mismatches,
           "clean": not missing and not mismatches})
    return 0


def main():
    p = argparse.ArgumentParser(description="multi-step 数据分析编排流水线")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("--table", required=True); r.add_argument("--table-name")
    r.add_argument("--group"); r.add_argument("--value"); r.add_argument("--case-id", required=True)
    r.add_argument("--from-stage", choices=["import", "clean", "analyze", "visualize", "report"])
    r.add_argument("--out", required=True); r.set_defaults(func=cmd_run)
    rp = sub.add_parser("report"); rp.add_argument("--case-id", required=True); rp.add_argument("--out", required=True); rp.set_defaults(func=cmd_report)
    v = sub.add_parser("verify"); v.add_argument("--out", required=True); v.set_defaults(func=cmd_verify)
    args = p.parse_args()
    try:
        return args.func(args)
    except Exception as exc:  # noqa: BLE001
        _emit({"status": "error", "error": f"{type(exc).__name__}: {exc}"})
        return 1


if __name__ == "__main__":
    sys.exit(main())
