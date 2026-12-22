#!/usr/bin/env python3
"""로또 규칙 무한 탐색 (GitHub Actions 가 몇 시간마다 이어서 돌린다).

번호마다 지표 24개(여러 구간 빈도, 안 나온 기간, 직전 1~3회 출현, 동반 출현, 끝수·10단위 쏠림 등)를 만들고,
무작위로 2~6개 지표와 가중치를 고른 '규칙'을 계속 만들어 백테스트한다.

과적합 막는 규칙
- 규칙을 고르는 데는 101~700회(조정 구간)만 쓴다. 순위표도 조정 구간 점수로만 매긴다.
- 701회~최신(검증 구간)은 점수를 기록만 하고 고르는 데 쓰지 않는다.
- 진짜 시험은 앞으로 나올 회차: 판매 마감(토 20:00) 전 마지막 1위 규칙 번호를 lotto/search.json 의 forward 에 고정하고, 추첨 뒤 채점한다.
- 실행 시간: 환경변수 SEARCH_SECONDS (기본 300초).
결과: lotto/search.json

사용
  python3 search.py                       # SEARCH_SECONDS 동안 탐색하고 lotto/search.json 에 합침
  python3 search.py shard OUT.json SEC    # 코어 수만큼 병렬로 SEC초 탐색, 부분 결과만 저장 (병렬 작업용)
  python3 search.py merge P1.json P2.json # 부분 결과들을 lotto/search.json 에 합치고 1위·다음 회차·실전 기록 갱신"""
import json, math, os, sys, time, datetime as dt
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")  # 프로세스마다 1스레드가 가장 빠름
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUTF = os.path.join(ROOT, "lotto", "search.json")
START, SPLIT = 101, 701
MU, VAR = 36 / 45, 6 * (6 / 45) * (39 / 45) * (39 / 44)
TIE = -np.arange(45) * 1e-9
TIE32 = (-np.arange(45) * 1e-5).astype(np.float32)
ODD = (np.arange(1, 46) % 2 == 1)
KEEP = 50

FEATS = ["누적 빈도", "최근 5회 빈도", "최근 10회 빈도", "최근 20회 빈도", "최근 30회 빈도", "최근 52회 빈도",
         "최근 100회 빈도", "최근 200회 빈도", "안 나온 기간", "안 나온 기간÷평균 간격", "직전 회차 번호", "2회 전 번호",
         "3회 전 번호", "직전 번호와 동반 출현", "2회 전 번호와 동반 출현", "연속 출현률", "같은 끝수 최근 10회", "같은 10단위 최근 10회",
         "직전 번호 ±1", "최근 10회 보너스", "최근 52회 - 누적 추세", "평균 간격", "직전 회차 끝수 같음", "번호 크기",
         "같은 추첨기 누적 빈도", "같은 추첨기 최근 20회 빈도",
         # 12/22 추가: 따로 시험했던 기준들
         "인기 추정(4등 당첨자 수)", "용지에서 직전 번호 대각선", "용지에서 직전 번호 옆·위·아래", "거울수(46-직전 번호)",
         "직전 번호 ±2", "직전 번호 ±3", "직전 번호 ±5", "직전 번호와 숫자합 같음", "번호별 주기",
         "최근 100회 보너스", "1년 전(52회 전) 번호", "같은 달 과거 빈도"]

def grid_nb(idx, moves):
    """용지(한 줄 7칸)에서 idx(0-based 번호)의 이웃 칸 표시."""
    out = np.zeros(45)
    for a in idx:
        r, c = divmod(int(a), 7)
        for dr, dc in moves:
            rr, cc = r + dr, c + dc
            if 0 <= cc < 7 and rr >= 0 and rr * 7 + cc < 45: out[rr * 7 + cc] += 1
    return out

def shift(idx, k):
    out = np.zeros(45)
    for a in idx:
        for b in (a - k, a + k):
            if 0 <= b < 45: out[b] += 1
    return out

def popularity_series(d):
    """회차별 번호 인기 추정: 그 회차 전까지의 4등 당첨자 수·판매액으로 능형 회귀(10회차마다 다시 계산)."""
    import math
    C6 = math.comb(45, 6); P4 = math.comb(6, 4) * math.comb(39, 2) / C6
    N = len(d); X, y = [], []; out = np.zeros((N + 1, 45)); b = np.zeros(45)
    for i in range(N + 1):
        if i % 10 == 0 and len(X) > 60:
            A = np.hstack([np.ones((len(X), 1)), np.array(X)]); I = np.eye(46); I[0, 0] = 0
            b = np.linalg.solve(A.T @ A + 5.0 * I, A.T @ np.array(y))[1:]
        out[i] = b - b.mean()
        if i < N:
            r = d[i]
            if r[0] >= 100 and r[4][3][1] and r[5]:
                x = np.zeros(45); x[np.array(r[2]) - 1] = 1; X.append(x)
                y.append(math.log(r[4][3][1] / (r[5] / 1000 * P4)))
    return out

def period_score(hit, i):
    """번호마다 과거에서 자기상관이 가장 큰 간격(2~20)을 찾아, 그 간격 전 회차에 나왔는지."""
    if i < 40: return np.zeros(45)
    x = hit[:i].astype(float); x -= x.mean(axis=0)
    best = np.full(45, -1e9); lag = np.full(45, 2)
    for L in range(2, 21):
        c = (x[L:] * x[:-L]).sum(axis=0)
        m = c > best; best[m] = c[m]; lag[m] = L
    return hit[i - lag, np.arange(45)].astype(float)

def machines(d):
    """회차별 추첨기 '추정값'(그 회차 전까지 알 수 있는 정보만): 같은 달이면 직전 회차 호기, 달이 바뀌면 1→2→3 다음 호기.
    실제 호기(lotto/machine.json)는 지난 회차의 빈도를 셀 때만 쓴다. 자료 없으면 전부 0."""
    fp = os.path.join(ROOT, "lotto", "machine.json")
    real = {int(k): v for k, v in json.load(open(fp, encoding="utf-8"))["m"].items()} if os.path.exists(fp) else {}
    guess, last = [], 0
    for i, r in enumerate(d):
        if i == 0 or not last:
            g = 0
        else:
            g = last if d[i - 1][1][:7] == r[1][:7] else last % 3 + 1
        guess.append(g)
        last = real.get(r[0], g)
    guess.append(last if not d else (last if dt.date.fromisoformat(d[-1][1]).month == (dt.date.fromisoformat(d[-1][1]) + dt.timedelta(days=7)).month else (last % 3 + 1 if last else 0)))
    return real, guess

def load():
    return json.load(open(os.path.join(ROOT, "lotto", "data.json"), encoding="utf-8"))["d"]

def z(v):
    v = v.astype(float); s = v.std()
    return (v - v.mean()) / s if s > 0 else np.zeros_like(v)

def features(d):
    """F[i] = i번째 회차(0-based)를 예측할 때 쓰는 지표, 그 이전 회차만 사용. F[N] = 다음 회차용."""
    N = len(d); K = len(FEATS)
    hit = np.zeros((N, 45), dtype=np.int8); bon = np.zeros((N, 45), dtype=np.int8)
    for i, r in enumerate(d):
        hit[i, np.array(r[2]) - 1] = 1; bon[i, r[3] - 1] = 1
    cum = np.vstack([np.zeros((1, 45)), np.cumsum(hit, axis=0)])
    cumb = np.vstack([np.zeros((1, 45)), np.cumsum(bon, axis=0)])
    win = lambda c, i, w: c[i] - c[max(i - w, 0)]
    pair = np.zeros((45, 45)); rep = np.zeros(45); app = np.zeros(45)
    last = np.full(45, -1.0); gsum = np.zeros(45); gcnt = np.zeros(45)
    end = np.arange(1, 46) % 10; dec = (np.arange(1, 46) - 1) // 10
    F = np.zeros((N + 1, K, 45))
    real, guess = machines(d)
    popu = popularity_series(d)
    months = [int(r[1][5:7]) for r in d]
    nxt_month = (dt.date.fromisoformat(d[-1][1]) + dt.timedelta(days=7)).month if d else 1
    mon_cnt = {m: np.zeros(45) for m in range(1, 13)}
    mc = {1: [], 2: [], 3: []}  # 호기별 지난 회차 번호
    for i in range(1, N + 1):
        idx = np.array(d[i - 1][2]) - 1
        if i >= 2:
            p = np.array(d[i - 2][2]) - 1; app[p] += 1; rep[p] += hit[i - 1, p]
        for a in idx:
            if last[a] >= 0:
                gsum[a] += (i - 1) - last[a]; gcnt[a] += 1
        last[idx] = i - 1
        for a in idx:
            pair[a, idx] += 1
        pair[idx, idx] -= 1
        gap = (i - 1) - last
        mg = np.where(gcnt > 0, gsum / np.maximum(gcnt, 1), 7.5)
        h1 = hit[i - 1].astype(float); h2 = hit[i - 2].astype(float) if i >= 2 else np.zeros(45)
        h3 = hit[i - 3].astype(float) if i >= 3 else np.zeros(45)
        co1 = pair[idx].sum(axis=0); co1[idx] = 0
        co2 = pair[np.array(d[i - 2][2]) - 1].sum(axis=0) if i >= 2 else np.zeros(45)
        c10 = win(cum, i, 10)
        e10 = np.array([c10[end == end[k]].sum() for k in range(45)])
        d10 = np.array([c10[dec == dec[k]].sum() for k in range(45)])
        adj = np.zeros(45)
        for a in idx:
            if a > 0: adj[a - 1] = 1
            if a < 44: adj[a + 1] = 1
        pend = np.isin(end, end[idx]).astype(float)
        vals = (cum[i], win(cum, i, 5), c10, win(cum, i, 20), win(cum, i, 30), win(cum, i, 52), win(cum, i, 100),
                win(cum, i, 200), gap, gap / mg, h1, h2, h3, co1, co2, (rep + 1) / (app + 7.5), e10, d10, adj,
                win(cumb, i, 10), win(cum, i, 52) / 52 - cum[i] / i, mg, pend, np.arange(45.0))
        mk = real.get(d[i - 1][0])
        if mk: mc[mk].append(idx)
        g = guess[i]
        same = mc.get(g, [])
        sm_all = np.bincount(np.concatenate(same), minlength=45) if same else np.zeros(45)
        sm_20 = np.bincount(np.concatenate(same[-20:]), minlength=45) if same else np.zeros(45)
        vals = vals + (sm_all, sm_20)
        mon_cnt[months[i - 1]][idx] += 1
        tm = months[i] if i < N else nxt_month
        dr = np.isin(np.arange(45) % 9, idx % 9).astype(float)
        vals = vals + (popu[i], grid_nb(idx, ((1, 1), (1, -1), (-1, 1), (-1, -1))), grid_nb(idx, ((0, 1), (0, -1), (1, 0), (-1, 0))),
                       np.isin(np.arange(45), 44 - idx).astype(float), shift(idx, 2), shift(idx, 3), shift(idx, 5), dr,
                       period_score(hit, i), win(cumb, i, 100), hit[i - 52].astype(float) if i >= 52 else np.zeros(45), mon_cnt[tm].copy())
        for k, v in enumerate(vals):
            F[i, k] = z(np.asarray(v))
    return hit, F

def pick6(S, filt):
    if filt:
        So = np.where(ODD, S, -np.inf); Se = np.where(~ODD, S, -np.inf)
        return np.concatenate([np.argpartition(-So, 3, axis=-1)[..., :3], np.argpartition(-Se, 3, axis=-1)[..., :3]], axis=-1)
    return np.argpartition(-S, 6, axis=-1)[..., :6]

EDGES = np.linspace(0.6, 1.0, 31)

def prep():
    d = load(); nos = np.array([r[0] for r in d])
    hit, F = features(d)
    ti = np.where(nos >= START)[0]
    return d, nos, F, F[ti], hit[ti].astype(bool), nos[ti] < SPLIT

ODD_I = np.where(ODD)[0]; EVEN_I = np.where(~ODD)[0]

def hits_batch(W, Xr, Y, T, f):
    """규칙 묶음 W(B,K)의 회차별 맞힌 개수 (B,T). float32 행렬곱 + 분할로 빠르게."""
    S = (Xr @ W.T).reshape(T, 45, -1).transpose(2, 0, 1) + TIE32
    if f:
        so = S[..., ODD_I]; se = S[..., EVEN_I]
        mo = so >= np.partition(so, 20, axis=-1)[..., 20:21]
        me = se >= np.partition(se, 19, axis=-1)[..., 19:20]
        return (mo & Y[:, ODD_I]).sum(-1) + (me & Y[:, EVEN_I]).sum(-1)
    return ((S >= np.partition(S, 39, axis=-1)[..., 39:40]) & Y).sum(-1)

def exact(w, f, X, Y, tr):
    """한 규칙을 float64로 정확히 다시 채점(순위표에 올라가는 규칙만)."""
    S = np.tensordot(w, X, axes=([0], [1])) + TIE
    m = np.take_along_axis(Y, pick6(S, f), axis=1).sum(axis=1)
    return float(m[tr].mean()), float(m[~tr].mean())

def mutate(rng, base, K):
    """순위표 규칙을 조금 바꾼 새 규칙(가중치 흔들기, 지표 추가·빼기)."""
    w = base.copy(); nz = np.nonzero(w)[0]
    w[nz] = np.round(w[nz] + rng.normal(0, 0.4, len(nz)), 1)
    r = rng.random()
    if r < 0.3 and len(nz) < 8:
        z = np.setdiff1d(np.arange(K), nz); w[rng.choice(z)] = np.round(rng.uniform(-2, 2), 1)
    elif r < 0.5 and len(nz) > 2:
        w[rng.choice(nz)] = 0
    if not np.any(w): w[rng.integers(K)] = 1.0
    return w

def search(seconds, seed, data=None, seeds=None):
    """seconds 동안 규칙을 시험. 절반은 무작위 새 규칙, 절반은 순위표 상위 규칙을 조금씩 바꾼 규칙(진화 탐색).
    순위는 조정 구간 점수로만 매긴다. 반환: 부분 결과(dict)."""
    d, nos, F, X, Y, tr = data or prep()
    K = len(FEATS); rng = np.random.default_rng(seed); T = X.shape[0]
    Xr = np.ascontiguousarray(X.transpose(0, 2, 1)).reshape(-1, K).astype(np.float32)
    board = [dict(r) for r in (seeds or [])][:KEEP]
    tb, best, n, t0 = np.zeros(30, dtype=np.int64), None, 0, time.time()
    while time.time() - t0 < seconds:
        B = 256
        W = np.zeros((B, K), dtype=np.float32); filt = rng.integers(0, 2, B)
        for b in range(B):
            if board and b % 2:
                src = board[rng.integers(len(board))]
                W[b] = mutate(rng, np.array([src["w"].get(f, 0.0) for f in FEATS]), K); filt[b] = src["f"] if rng.random() < 0.8 else 1 - src["f"]
            else:
                k = rng.integers(2, 7); idx = rng.choice(K, k, replace=False)
                W[b, idx] = np.round(rng.uniform(-2, 2, k), 1)
        for f in (0, 1):
            sel = np.where(filt == f)[0]
            if not len(sel): continue
            m = hits_batch(W[sel], Xr, Y, T, f)
            mtr = m[:, tr].mean(axis=1); mte = m[:, ~tr].mean(axis=1)
            tb += np.histogram(np.clip(mte, 0.6, 0.999), bins=EDGES)[0]
            cut = board[-1]["train"] if len(board) >= KEEP else -1
            for j in set(np.where(mtr > cut - 0.002)[0].tolist() + [int(np.argmax(mte))]):
                b = sel[j]; w64 = W[b].astype(float)
                a_tr, a_te = exact(w64, f, X, Y, tr)
                rec = dict(w={FEATS[k]: float(round(w64[k], 1)) for k in np.nonzero(w64)[0]}, f=int(f), train=a_tr, test=a_te)
                if len(board) < KEEP or rec["train"] > board[-1]["train"]:
                    if all(r["w"] != rec["w"] or r["f"] != rec["f"] for r in board):
                        board.append(rec); board.sort(key=lambda r: -r["train"]); del board[KEEP:]
                if best is None or rec["test"] > best["test"]:
                    best = rec
        n += B
    return dict(feats=FEATS, tested=n, board=board, tb=tb.tolist(), best_test_seen=best)

def _worker(args):
    return search(*args)

def shard(seconds, procs=None):
    import multiprocessing as mp
    procs = procs or os.cpu_count() or 1
    seed = int(time.time() * 1000) % 2**31
    st = json.load(open(OUTF, encoding="utf-8")) if os.path.exists(OUTF) else {}
    seeds = st.get("board", []) if st.get("feats") == FEATS else []
    if procs == 1:
        parts = [search(seconds, seed, None, seeds)]
    else:
        with mp.get_context("fork").Pool(procs) as pool:
            parts = pool.map(_worker, [(seconds, seed + 7919 * i, None, seeds) for i in range(procs)])
    return combine(parts)

def combine(parts):
    out = dict(feats=FEATS, tested=0, board=[], tb=[0] * 30, best_test_seen=None)
    for p in parts:
        if p.get("feats") != FEATS: continue
        out["tested"] += p["tested"]
        out["tb"] = [a + b for a, b in zip(out["tb"], p["tb"])]
        for r in p["board"]:
            if r not in out["board"]: out["board"].append(r)
        b = p["best_test_seen"]
        if b and (out["best_test_seen"] is None or b["test"] > out["best_test_seen"]["test"]):
            out["best_test_seen"] = b
    out["board"].sort(key=lambda r: -r["train"]); del out["board"][KEEP:]
    return out

def merge(parts, runs=1):
    d, nos, F, X, Y, tr = prep()
    st = json.load(open(OUTF, encoding="utf-8")) if os.path.exists(OUTF) else {}
    if st.get("feats") != FEATS:  # 지표가 바뀌면 순위표는 새로 시작(실전 기록은 유지)
        st = dict(feats=FEATS, tested=st.get("tested", 0), runs=st.get("runs", 0), started=dt.date.today().isoformat(), board=[], hist=st.get("hist", []),
                  best_test_seen=None, forward=st.get("forward", []), tb=[0] * 30)
    c = combine([dict(st, tested=0)] + parts)
    st["tested"] += sum(p["tested"] for p in parts if p.get("feats") == FEATS)
    st["runs"] += runs; st["board"] = c["board"]; st["tb"] = c["tb"]; st["best_test_seen"] = c["best_test_seen"]
    board = st["board"]; champ = board[0]
    kst = dt.timezone(dt.timedelta(hours=9))
    st["hist"].append(dict(t=dt.datetime.now(kst).strftime("%Y-%m-%d %H:%M"), tested=st["tested"], train=champ["train"], test=champ["test"]))
    st["hist"] = st["hist"][-500:]
    st.update(start=START, split=SPLIT, end=int(nos[-1]), n_train=int(tr.sum()), n_test=int((~tr).sum()), random=MU,
              top_test_mean=float(np.mean([r["test"] for r in board])))
    # 다음 회차 번호 (1위 규칙, 전체 데이터)
    w = np.array([champ["w"].get(f, 0.0) for f in FEATS])
    nxt = sorted(int(i) + 1 for i in pick6(w @ F[len(d)] + TIE, champ["f"]))
    st["next"] = dict(no=int(nos[-1]) + 1, nums=nxt, rule=champ)
    # 실전 기록: 판매 마감(추첨일 토 20:00 KST) 전까지만 최신 1위 번호로 바꾸고 그 뒤로는 고정, 추첨 뒤 채점
    fw = st["forward"]; res = {r[0]: set(r[2]) for r in d}
    for e in fw:
        if e.get("hits") is None and e["no"] in res:
            e["hits"] = len(res[e["no"]] & set(e["nums"]))
    close = dt.datetime.combine(dt.date.fromisoformat(d[-1][1]) + dt.timedelta(days=7), dt.time(20, 0), kst)
    entry = dict(no=int(nos[-1]) + 1, nums=nxt, saved=st["hist"][-1]["t"], train=champ["train"], test=champ["test"], hits=None)
    cur = [e for e in fw if e["no"] == entry["no"]]
    if not cur:
        fw.append(entry)
    elif dt.datetime.now(kst) < close:
        cur[0].update(entry)
    json.dump(st, open(OUTF, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"이번 {sum(p['tested'] for p in parts):,}개, 누적 {st['tested']:,}개 | 1위(조정 {champ['train']:.3f}) 검증 {champ['test']:.3f} | 상위 {KEEP}개 검증 평균 {st['top_test_mean']:.3f} | 다음 {nxt}")

def main():
    a = sys.argv[1:]
    if a and a[0] == "shard":
        p = shard(float(a[2]))
        json.dump(p, open(a[1], "w", encoding="utf-8"), ensure_ascii=False)
        print(f"shard {a[1]}: {p['tested']:,}개")
    elif a and a[0] == "merge":
        parts = [json.load(open(x, encoding="utf-8")) for x in a[1:] if os.path.exists(x)]
        merge(parts, runs=1)
    else:
        merge([shard(float(os.environ.get("SEARCH_SECONDS", "300")))])

if __name__ == "__main__":
    main()
