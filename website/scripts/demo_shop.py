"""The demo shop behind the landing's screenshots, terminal output and numbers.

Real configs, the real engine and the real `abk serve` over a synthetic
in-memory warehouse (the test suite's fake). Everything the landing shows of the
product comes from here, so nothing on that page is drawn by hand.

    python website/scripts/demo_shop.py DIR          # build the shop, run it
    python website/scripts/demo_shop.py DIR --serve  # and serve it on :47832
    python website/scripts/shoot_demo_shop.py        # retake public/shots/

Needs the dev install plus the `serve` extra; the shoot needs playwright and
Pillow. The shop's dates follow today's, so after a retake check the numbers
quoted in src/pages/index.astro (the conversation, the config, the terminal).
"""

import datetime as dt
import os
import pathlib
import pickle
import re
import shutil
import sys
import threading
import warnings

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "tests" / "_helpers")]
warnings.simplefilter("ignore")
import numpy as np, yaml
from click.testing import CliRunner
from fake_db import FakeDatabaseManager, serve_assignment_pushdown, serve_moments
import abkit.config.profile as pm
from abkit.cli.main import cli

HERE = pathlib.Path(sys.argv[1]).resolve()
HERE.mkdir(parents=True, exist_ok=True)
P = HERE / "shop"
TODAY = dt.datetime.combine(dt.datetime.now(dt.timezone.utc).date(), dt.time())
D = dt.timedelta(days=1)
M = {  # metric: (type, table, cols, description, tags)
    "checkout_conversion": (
        "fraction",
        "checkouts",
        ("orders", "visitors"),
        "Share of visitors who placed an order",
        ["checkout"],
    ),
    "revenue_per_user": ("sample", "payments", ("amount",), "Money spent per user, $", ["revenue"]),
    "trial_start_rate": (
        "fraction",
        "trials",
        ("trials", "viewers"),
        "Share of paywall viewers who started a trial",
        ["paywall"],
    ),
    "search_click_rate": (
        "ratio",
        "searches",
        ("clicks", "searches"),
        "Clicks per search",
        ["search"],
    ),
    "support_tickets": ("sample", "tickets", ("tickets",), "Support tickets per user", ["safety"]),
    "sessions_per_user": ("sample", "sessions", ("sessions",), "Sessions per user", ["engagement"]),
}
W = re.compile(r"event_time >= '([^']+)' AND event_time < '([^']+)'")


class Shop(FakeDatabaseManager):
    def __init__(s):
        super().__init__()
        s.lock = threading.RLock()
        s.cohort = {}
        s.ev = {}
        s.start = {}

    def execute_query(s, q, params=None):
        with s.lock:
            m = serve_moments(q, lambda i: s.execute_query(i, params))
            if m is not None:
                return m
            flat = " ".join(q.split())
            e = re.search(r"experiment = '([^']+)'", flat)
            exp = e.group(1) if e else None
            for t in [v[1] for v in M.values()]:
                if re.search(r"\." + t + r"\b", flat):
                    return s.agg(flat, t, exp)
            if "FROM assignments" in flat:
                raw = [
                    {"user_id": u, "variant": v, "exposure_ts": x}
                    for u, v, x in s.cohort.get(exp, [])
                ]
                return serve_assignment_pushdown(s._project, flat, raw)
            return super().execute_query(q, params)

    def agg(s, flat, t, exp):
        a, b = [np.datetime64(x) for x in W.search(flat).groups()]
        pop = re.search(r"CROSS JOIN \(SELECT '([^']+)' AS _abk_variant", flat)
        cols = [c for v in M.values() if v[1] == t for c in v[2]]
        out = []
        for x in [exp] if exp else list(s.cohort):
            if (x, t) not in s.ev:
                continue
            u, ts, vals = s.ev[(x, t)]
            k = (ts >= a) & (ts < b)
            n = len(s.cohort[x])
            sums = [np.bincount(u[k], weights=v[k], minlength=n) for v in vals]
            seen = np.bincount(u[k], minlength=n) > 0
            for i in np.nonzero(seen)[0]:
                uid, arm, _ = s.cohort[x][i]
                out.append(
                    {
                        "variant": pop.group(1) if pop else arm,
                        "user_id": uid,
                        **{c: float(z[i]) for c, z in zip(cols, sums)},
                    }
                )
        return out


shop = Shop()
pm.ProfileConfig.create_manager = lambda self, **k: shop
E = []


def exp(name, desc, owner, tags, start, days, per_day, arms, lifts, comps, status="running", **kw):
    st = TODAY + start * D
    ho = st + days * D
    doc = {
        "name": name,
        "description": desc,
        "owner": owner,
        "tags": tags,
        "status": status,
        "start_ts": st.date().isoformat(),
        "horizon_ts": ho.date().isoformat(),
        "unit_key": "user_id",
        "cadence": "1d",
        "assignment": {
            "query": f"SELECT user_id, variant, exposure_ts FROM assignments WHERE experiment = '{name}'",
            "variants": arms,
            "expected_split": {a: round(1 / len(arms), 6) for a in arms},
        },
        "alpha": 0.05,
        "correction": "bonferroni",
        "comparisons": comps,
        **kw,
    }
    if len(arms) == 3:
        doc["assignment"]["expected_split"] = {arms[0]: 0.34, arms[1]: 0.33, arms[2]: 0.33}
    per_day = int(per_day * 0.4)
    E.append(doc)
    seed(name, st, min(days, max(0, -start)), per_day, arms, lifts)


def seed(name, st, live, per_day, arms, lifts):
    rng = np.random.default_rng(abs(hash_(name)) % 2**32)
    hist = 28
    n = per_day * max(live, 0)
    shop.start[name] = st
    if n == 0:
        shop.cohort[name] = []
        return
    day = np.repeat(np.arange(live), per_day)
    arm = rng.permutation(np.arange(n) % len(arms))
    sec = rng.integers(0, 82800, n)
    exp_ts = np.datetime64(st) + day * np.timedelta64(86400, "s") + sec * np.timedelta64(1, "s")
    shop.cohort[name] = [
        (f"{name[:3]}{i:06d}", arms[arm[i]], exp_ts[i].astype("datetime64[us]").astype(object))
        for i in range(n)
    ]
    L = lambda m: np.array([1 + lifts.get(a, {}).get(m, 0) for a in arms])[arm]
    one = np.timedelta64(1, "s")
    idx = np.arange(n)
    for m, base in (("checkout_conversion", 0.24), ("trial_start_rate", 0.31)):
        hit = (rng.random(n) < base * L(m)).astype(float)
        shop.ev[(name, M[m][1])] = (idx, exp_ts + one, (hit, np.ones(n)))
    rate = rng.gamma(2, 0.5, n)  # user propensity, shared by spend/sessions: what CUPED uses
    for m, f in (
        (
            "revenue_per_user",
            lambda r, l, k: np.where(rng.random(k) < 0.45, r * l * rng.gamma(2, 4, k), 0.0),
        ),
        ("sessions_per_user", lambda r, l, k: rng.poisson(1.2 * r * l).astype(float)),
        ("support_tickets", lambda r, l, k: rng.poisson(0.05 * l).astype(float)),
    ):
        U, T, V = [], [], []
        for d in range(-14, live):  # pre-period for everyone, then from exposure on
            on = np.ones(n, bool) if d < 0 else day <= d
            k = int(on.sum())
            lift = np.ones(k) if d < 0 else L(m)[on]
            v = f(rate[on], lift, k)
            t = np.datetime64(st) + np.timedelta64(d * 86400 + 86000, "s")
            U.append(idx[on])
            T.append(np.full(k, t))
            V.append(v)
        shop.ev[(name, M[m][1])] = (np.concatenate(U), np.concatenate(T), (np.concatenate(V),))
    s_ = rng.poisson(3, n) + 1.0
    p = np.clip(rng.beta(4, 6, n) * L("search_click_rate"), 0, 1)
    shop.ev[(name, "searches")] = (
        idx,
        exp_ts + one,
        (rng.binomial(s_.astype(int), p).astype(float), s_),
    )


def hash_(x):
    h = 2166136261
    for c in x:
        h = ((h ^ ord(c)) * 16777619) & 0xFFFFFFFF
    return h


Z = {"name": "z-test", "params": {"test_type": "relative"}}
T_ = {"name": "t-test", "params": {"test_type": "relative"}}
C = {"name": "cuped-t-test", "params": {"test_type": "relative", "covariate_lookback": "14d"}}
R = {"name": "ratio-delta", "params": {"test_type": "relative"}}


def c(m, meth, role="", d="increase", **k):
    x = {"metric": m, "method": meth, "desired_direction": d, **k}
    if role == "main":
        x["is_main_metric"] = True
    if role == "safe":
        x["is_guardrail"] = True
    return x


def safe():
    return c("support_tickets", T_, "safe", "decrease")


def build():
    exp(
        "checkout_one_page",
        "Does a one-page checkout bring more orders than three steps?",
        "maria",
        ["checkout", "web"],
        -21,
        21,
        900,
        ["control", "one_page"],
        {
            "one_page": {
                "checkout_conversion": 0.17,
                "revenue_per_user": 0.06,
                "sessions_per_user": 0.0,
            }
        },
        [
            c("checkout_conversion", Z, "main"),
            c("revenue_per_user", C),
            c("sessions_per_user", C),
            safe(),
        ],
    )
    exp(
        "search_ranking_v2",
        "Does the new ranking make people click more?",
        "olga",
        ["search"],
        -15,
        14,
        700,
        ["control", "new_ranking"],
        {"new_ranking": {"search_click_rate": 0.07, "support_tickets": 0.34}},
        [c("search_click_rate", R, "main"), c("sessions_per_user", C), safe()],
    )
    exp(
        "pricing_anchor",
        "Does showing the yearly price first raise spending?",
        "alex",
        ["pricing", "paywall"],
        -22,
        21,
        600,
        ["control", "yearly_first"],
        {"yearly_first": {"revenue_per_user": -0.09}},
        [c("revenue_per_user", C, "main"), c("trial_start_rate", Z), safe()],
    )
    exp(
        "paywall_copy",
        "Which paywall text starts more trials?",
        "dima",
        ["paywall", "android"],
        -14,
        14,
        1000,
        ["control", "short", "benefits"],
        {"short": {"trial_start_rate": 0.02}, "benefits": {"trial_start_rate": 0.19}},
        [c("trial_start_rate", Z, "main"), c("revenue_per_user", C), safe()],
        contrasts="vs_control",
    )
    exp(
        "onboarding_checklist",
        "Does a checklist bring new users back?",
        "maria",
        ["onboarding"],
        -6,
        21,
        400,
        ["control", "checklist"],
        {"checklist": {"sessions_per_user": 0.03}},
        [c("sessions_per_user", C, "main"), c("revenue_per_user", C), safe()],
    )
    exp(
        "push_reminder_time",
        "Evening or morning reminders?",
        "dima",
        ["retention", "push"],
        -4,
        14,
        350,
        ["morning", "evening"],
        {"evening": {"sessions_per_user": 0.01}},
        [c("sessions_per_user", C, "main"), safe()],
    )
    exp(
        "cart_free_shipping",
        "Does the free-shipping bar grow the basket?",
        "alex",
        ["checkout"],
        5,
        21,
        0,
        ["control", "bar"],
        {},
        [c("revenue_per_user", C, "main"), c("checkout_conversion", Z), safe()],
        status="design",
    )
    if P.exists():
        shutil.rmtree(P)
    os.chdir(HERE)
    r = CliRunner().invoke(cli, ["init", "shop"])
    assert r.exit_code == 0, r.output
    for d in ("experiments", "metrics", "audiences"):
        for f in (P / d).glob("*.yml") if (P / d).exists() else []:
            f.unlink()
    for n, (ty, t, cols, desc, tags) in M.items():
        role = {
            "fraction": ("count", "nobs"),
            "ratio": ("numerator", "denominator"),
            "sample": ("value",),
        }[ty]
        q = (
            "{% import 'abkit_assignment.jinja' as ab %}\nSELECT {{ ab.variant_col() }} AS variant, user_id, "
            + ", ".join(f"sum({x}) AS {x}" for x in cols)
            + " FROM {{ data_database }}."
            + t
            + " {{ ab.exposed_units() }} GROUP BY variant, user_id"
        )
        (P / "metrics" / f"{n}.yml").write_text(
            yaml.safe_dump(
                {
                    "name": n,
                    "type": ty,
                    "description": desc,
                    "tags": tags,
                    "state_additive": True,
                    "columns": {"variant": "variant", **dict(zip(role, cols))},
                    "query": q,
                },
                sort_keys=False,
            )
        )
    for d in E:
        (P / "experiments" / f"{d['name']}.yml").write_text(yaml.safe_dump(d, sort_keys=False))
    os.chdir(P)
    r = CliRunner().invoke(cli, ["run"])
    print(r.output[-9000:])
    shop.lock = None
    pickle.dump(shop.__dict__, open(HERE / "shop.pkl", "wb"))
    shop.lock = threading.RLock()


if __name__ == "__main__":
    if (HERE / "shop.pkl").exists() and "--serve" in sys.argv:
        shop.__dict__.update(pickle.load(open(HERE / "shop.pkl", "rb")))
        shop.lock = threading.RLock()
        os.chdir(P)
    else:
        build()
    if "--serve" in sys.argv:
        sys.argv = [
            "abk",
            "serve",
            "--project",
            str(P),
            "--host",
            "127.0.0.1",
            "--port",
            "47832",
            "--insecure-no-auth",
        ]
        cli()
