"""Experiment readout for the Cookie Cats gate test.

Reads the dbt mart fct_player_experiment from the local DuckDB file, runs the checks
and tests, writes experiment/results.md and two PNG charts. Run after `dbt build`.
"""
import sys
from pathlib import Path

import duckdb
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy import stats

ROOT = Path(__file__).resolve().parent.parent
ALPHA, POWER = 0.05, 0.80
PRACTICAL = 0.005  # smallest retention change treated as worth acting on (0.5 pp); a judgement call
Z_A, Z_B = stats.norm.ppf(1 - ALPHA / 2), stats.norm.ppf(POWER)

con = duckdb.connect(str(ROOT / "ab_test.duckdb"), read_only=True)
df = con.sql(
    "select variant, game_rounds_14d, reached_30_rounds, retained_d1, retained_d7 from fct_player_experiment"
).df()
ctl, trt = df[df.variant == "gate_30"], df[df.variant == "gate_40"]
n_c, n_t = len(ctl), len(trt)

# The tested dbt summary and this script must agree before anything is reported.
arms = con.sql("select variant, players, retention_d1, retention_d7 from agg_experiment_arms").df().set_index("variant")
for arm, d in [("gate_30", ctl), ("gate_40", trt)]:
    got = (len(d), d.retained_d1.mean(), d.retained_d7.mean())
    want = tuple(arms.loc[arm, ["players", "retention_d1", "retention_d7"]])
    assert np.allclose(got, want, rtol=0, atol=1e-9), f"{arm}: script {got} != agg_experiment_arms {want}"
out = []
p = out.append


def pct(x, d=2):
    return f"{100 * x:.{d}f}%"


def two_prop_counts(x_c, m_c, x_t, m_t):
    """Difference in proportions (treatment minus control), Wald 95% CI, pooled z test."""
    p_c, p_t = x_c / m_c, x_t / m_t
    diff = p_t - p_c
    se = np.sqrt(p_c * (1 - p_c) / m_c + p_t * (1 - p_t) / m_t)
    p_pool = (x_c + x_t) / (m_c + m_t)
    se_pool = np.sqrt(p_pool * (1 - p_pool) * (1 / m_c + 1 / m_t))
    pval = 2 * stats.norm.sf(abs(diff / se_pool))
    return dict(p_c=p_c, p_t=p_t, diff=diff, lo=diff - Z_A * se, hi=diff + Z_A * se,
                rel=diff / p_c, pval=pval, se=se)


def two_prop(metric):
    return two_prop_counts(ctl[metric].sum(), n_c, trt[metric].sum(), n_t)


def mde(p_base):
    """Smallest absolute difference detectable at the actual arm sizes (not observed power)."""
    return (Z_A + Z_B) * np.sqrt(p_base * (1 - p_base) * (1 / n_c + 1 / n_t))


def power_at(p_base, delta):
    """Power to detect an absolute difference delta at the actual arm sizes."""
    return stats.norm.cdf(delta / np.sqrt(p_base * (1 - p_base) * (1 / n_c + 1 / n_t)) - Z_A)


def n_per_arm(p_base, delta):
    return int(np.ceil(2 * (Z_A + Z_B) ** 2 * p_base * (1 - p_base) / delta ** 2))


# 1. Sample ratio mismatch: the design intends a 50/50 split.
chi2, srm_p = stats.chisquare([n_c, n_t])
p("## 1. Sample ratio check")
p(f"- gate_30: {n_c:,} players, gate_40: {n_t:,} players (total {n_c + n_t:,}).")
p(f"- Share in gate_40: {pct(n_t / (n_c + n_t))}. Chi-square vs 50/50: {chi2:.2f}, p = {srm_p:.4f}.")
# Worst case for the SRM: every extra gate_40 player was a non-retained player. Drop them all.
excess = n_t - n_c
s = two_prop_counts(ctl.retained_d7.sum(), n_c, trt.retained_d7.sum(), n_t - excess)
p(f"- Stress test: if all {excess:,} extra gate_40 players were never retained and are removed, "
  f"gate_40 7-day retention becomes {pct(s['p_t'])} vs {pct(s['p_c'])} in gate_30: difference "
  f"{100 * s['diff']:+.2f} pp, 95% CI [{100 * s['lo']:+.2f}, {100 * s['hi']:+.2f}], p = {s['pval']:.4f}.")

# 2. Power / minimum detectable effect, using the control baseline.
p("\n## 2. Power check (alpha 0.05 two-sided, power 0.80)")
for m, label in [("retained_d7", "7-day retention"), ("retained_d1", "1-day retention")]:
    base = ctl[m].mean()
    p(f"- {label}: baseline {pct(base)}; minimum detectable difference at these arm sizes "
      f"= {100 * mde(base):.2f} pp; power to detect {100 * PRACTICAL:.1f} pp = {pct(power_at(base, PRACTICAL), 0)}; "
      f"players per arm needed to detect 1.0 pp = {n_per_arm(base, 0.01):,}.")

# 3. Primary and secondary metric.
res = {}
p("\n## 3. Retention (treatment gate_40 minus control gate_30)")
p("| Metric | gate_30 | gate_40 | Difference (pp) | 95% CI (pp) | Relative | p-value |")
p("|---|---|---|---|---|---|---|")
for m, label in [("retained_d7", "7-day retention (primary)"), ("retained_d1", "1-day retention (secondary)")]:
    r = res[m] = two_prop(m)
    p(f"| {label} | {pct(r['p_c'])} | {pct(r['p_t'])} | {100 * r['diff']:+.2f} | "
      f"[{100 * r['lo']:+.2f}, {100 * r['hi']:+.2f}] | {100 * r['rel']:+.1f}% | {r['pval']:.4f} |")

# 3b. Where the sample ratio imbalance sits, and the estimate with that composition held fixed.
# A player under 30 rounds cannot have reached either gate, so both arms gave them the same game
# and the split is fixed before treatment. Stratum sizes should then be 50/50 as well.
p("\n## 3b. Sample ratio and 7-day retention by rounds played")
p("| Stratum | gate_30 | gate_40 | Extra in gate_40 | Chi-square p (50/50) | 7-day gate_30 | 7-day gate_40 | Difference (pp) |")
p("|---|---|---|---|---|---|---|---|")
est = var = 0.0
for flag, label in [(False, "Under 30 rounds"), (True, "30 rounds or more")]:
    c_s, t_s = ctl[ctl.reached_30_rounds == flag], trt[trt.reached_30_rounds == flag]
    r = two_prop_counts(c_s.retained_d7.sum(), len(c_s), t_s.retained_d7.sum(), len(t_s))
    w = (len(c_s) + len(t_s)) / (n_c + n_t)
    est, var = est + w * r["diff"], var + (w * r["se"]) ** 2
    p(f"| {label} | {len(c_s):,} | {len(t_s):,} | {len(t_s) - len(c_s):+,} | "
      f"{stats.chisquare([len(c_s), len(t_s)]).pvalue:.4f} | {pct(r['p_c'])} | {pct(r['p_t'])} | {100 * r['diff']:+.2f} |")
se_st = np.sqrt(var)
strat = dict(diff=est, lo=est - Z_A * se_st, hi=est + Z_A * se_st, pval=2 * stats.norm.sf(abs(est / se_st)))
p(f"\n- Stratified 7-day difference (strata weighted by their share of all players): {100 * est:+.2f} pp, "
  f"95% CI [{100 * strat['lo']:+.2f}, {100 * strat['hi']:+.2f}], p = {strat['pval']:.4f}. "
  f"Unstratified: {100 * res['retained_d7']['diff']:+.2f} pp.")

# 4. Guardrail: engagement (game rounds in 14 days). Heavily skewed, one extreme value.
g_c, g_t = ctl.game_rounds_14d, trt.game_rounds_14d
top = df.game_rounds_14d.nlargest(2).tolist()
cap = df.game_rounds_14d.quantile(0.999)
w_c, w_t = g_c.clip(upper=cap), g_t.clip(upper=cap)
welch = stats.ttest_ind(w_t, w_c, equal_var=False)
se_w = np.sqrt(w_c.var() / n_c + w_t.var() / n_t)
d_w = w_t.mean() - w_c.mean()
mw = stats.mannwhitneyu(g_t, g_c, alternative="two-sided")
p("\n## 4. Guardrail: game rounds in first 14 days")
p(f"- Distribution is very skewed: median {g_c.median():.0f} (gate_30) vs {g_t.median():.0f} (gate_40); "
  f"largest single value {top[0]:,} rounds (next largest {top[1]:,}).")
p(f"- Raw means: {g_c.mean():.2f} vs {g_t.mean():.2f}. The raw gate_30 mean is pulled up by the one extreme player.")
p(f"- Means after capping at the pooled 99.9th percentile ({cap:.0f} rounds): {w_c.mean():.2f} vs {w_t.mean():.2f}; "
  f"difference {d_w:+.2f} rounds, 95% CI [{d_w - Z_A * se_w:+.2f}, {d_w + Z_A * se_w:+.2f}], Welch p = {welch.pvalue:.4f}.")
p(f"- Mann-Whitney U (no capping needed): p = {mw.pvalue:.4f}.")
p(f"- Share of players with zero rounds: {pct((g_c == 0).mean())} vs {pct((g_t == 0).mean())}.")

p(f"- Data oddity: {int(((df.game_rounds_14d == 0) & df.retained_d1).sum())} players are marked retained at day 1 and "
  f"{int(((df.game_rounds_14d == 0) & df.retained_d7).sum())} at day 7 with zero rounds recorded. Left in; too few to move any result.")
p("\nShare of players by rounds played (gate_40 minus gate_30):\n")
p("| Rounds | gate_30 | gate_40 | Difference (pp) | 95% CI (pp) |")
p("|---|---|---|---|---|")
EDGES = list(range(0, 101, 10))
bins = []
for lo_ in EDGES:
    hi_ = lo_ + 9 if lo_ < 100 else np.inf
    r = two_prop_counts(g_c.between(lo_, hi_).sum(), n_c, g_t.between(lo_, hi_).sum(), n_t)
    bins.append(r)
    p(f"| {lo_}-{lo_ + 9} | " if lo_ < 100 else "| 100+ | ")
    out[-1] += f"{pct(r['p_c'])} | {pct(r['p_t'])} | {100 * r['diff']:+.2f} | [{100 * r['lo']:+.2f}, {100 * r['hi']:+.2f}] |"

# 5. Three metrics were tested, so adjust the p-values together (Holm).
raw = {"7-day retention": res["retained_d7"]["pval"], "1-day retention": res["retained_d1"]["pval"],
       "Game rounds (Mann-Whitney)": mw.pvalue}
p("\n## 5. Holm-adjusted p-values across the three metrics")
running = 0.0
for i, (name, pv) in enumerate(sorted(raw.items(), key=lambda kv: kv[1])):
    running = max(running, min(1.0, (len(raw) - i) * pv))
    p(f"- {name}: raw {pv:.4f}, adjusted {running:.4f}.")

(ROOT / "experiment" / "results.md").write_text(
    "# Experiment results (generated by experiment/analyze.py, do not edit by hand)\n\n" + "\n".join(out) + "\n")
print("\n".join(out))

# Charts.
(ROOT / "charts").mkdir(exist_ok=True)
plt.rcParams.update({"font.size": 11, "axes.spines.top": False, "axes.spines.right": False})
fig, ax = plt.subplots(figsize=(8.5, 3.2))
rows = [("7-day, raw", res["retained_d7"]), ("7-day, stratified by rounds", strat),
        ("7-day, worst case for the imbalance", s), ("1-day, raw", res["retained_d1"])]
for y, (label, r) in enumerate(rows[::-1]):
    ax.errorbar(100 * r["diff"], y, xerr=[[100 * (r["diff"] - r["lo"])], [100 * (r["hi"] - r["diff"])]],
                fmt="o", color="#4C72B0", capsize=4)
    ax.text(100 * r["hi"] + 0.05, y, f"{100 * r['diff']:+.2f}", va="center", fontsize=10)
ax.axvline(0, color="grey", lw=1)
ax.set_yticks(range(len(rows)), [r[0] for r in rows[::-1]])
ax.set_ylim(-0.6, len(rows) - 0.4)
ax.set_xlabel("gate_40 minus gate_30, percentage points (95% CI)")
ax.set_title("Effect of the later gate on retention")
fig.tight_layout()
fig.savefig(ROOT / "charts" / "retention_difference.png", dpi=150)

fig, ax = plt.subplots(figsize=(7, 4.2))
d = np.array([100 * r["diff"] for r in bins])
err = [d - np.array([100 * r["lo"] for r in bins]), np.array([100 * r["hi"] for r in bins]) - d]
ax.bar(range(len(bins)), d, yerr=err, capsize=3,
       color=["#DD8452" if e in (30, 40) else "#B0B7C3" for e in EDGES])
ax.axhline(0, color="grey", lw=1)
ax.set_xticks(range(len(bins)), [f"{e}-{e + 9}" if e < 100 else "100+" for e in EDGES], rotation=45)
ax.set_xlabel("Game rounds in first 14 days")
ax.set_ylabel("Share of players, gate_40 minus gate_30 (pp)")
ax.set_title("Where the gates change how far players get (95% CI)")
fig.tight_layout()
fig.savefig(ROOT / "charts" / "game_rounds_bins.png", dpi=150)
sys.exit(0)
