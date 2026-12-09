#!/usr/bin/env python3
"""Analisis gerbang G1 (uji M3) untuk eksperimen bot gaya pemain.

Skrip ini melaksanakan Langkah C sampai F spek run G1 (versi SIAP 2026-12-09):
  C  pemilihan baris (mekanis, sama untuk semua sel)
  D  prasyarat (kontrol Referensi dan Sensitivitas)
  E  kriteria gerbang sel gaya, aturan label, keputusan tahap, cek X
  F  cek manipulasi (tidak dipakai di kriteria gerbang)
  G  pembahasan wajib untuk gaya yang memenuhi butir 1

Dua mode terpisah:
  --cek-teknis  hanya Langkah C dan kolom yang boleh dilihat selama pengumpulan data (format buta).
                Tidak mencetak DamageDealt (selain cek > 150), Outcome/EnemyWon, durasi per sel,
                kolom perilaku, maupun jumlah episode anomali.
  --analisis    Langkah C sampai G lengkap. Dijalankan satu kali per tahap, atas persetujuan peneliti.

Hanya pustaka standar Python dan numpy. scipy sengaja tidak dipakai (tidak terpasang di laptop);
bila tersedia, pakai hanya sebagai pembanding silang (lihat test_g1_analisis.py).

Masukan: berkas manifest JSON, daftar Play per sel menurut urutan Play. Play berurutan dengan
nomor sesi yang sama dianggap Play susulan dan disambung sesudah Play pertama sesi itu.
  {"sel": {"Referensi": [{"sesi": 1, "run_id": "G1-S1-Referensi-2026-12-12",
                          "eval": "eval_....csv", "metrics": "metrics_....csv", "player": "player_....csv"},
                         ...],
           "Agresif": [...], "Lincah": [...], "HatiHati": [...], "Sensitivitas": [...]}}
Path relatif dihitung dari folder manifest. Contoh pakai:
  python scripts/g1_analisis.py --cek-teknis --manifest m.json
  python scripts/g1_analisis.py --analisis --tahap 1 --manifest m.json --out hasil.md
  python scripts/g1_analisis.py --analisis --uji-tanpa-aturan --manifest smoke.json --out uji.md
"""
import argparse
import csv
import hashlib
import json
import math
import os
import platform
import subprocess
import sys
import zlib

import numpy as np

# ---------------------------------------------------------------- konstanta terkunci (spek, desain)
SEED = 20261209            # seed RNG tetap untuk bootstrap dan simulasi cek X (dicatat di laporan)
BOOT_N = 10000             # E.1(a)
SIM_REPS = 2000            # E.7
SELL = ["Referensi", "Agresif", "Lincah", "HatiHati", "Sensitivitas"]
GAYA = ["Agresif", "Lincah", "HatiHati"]
HOLM = (0.0098, 0.0147, 0.0294)   # Pocock + Holm, 3 gaya
ALPHA_SENS = 0.0294        # D.2 (tanpa Holm)
MIN_DROP = 0.25
MIN_DELTA = 0.28
ANOMALI_DETIK = 2.0
BARIS_PER_SESI = 50
TIMEOUT_STEPS = 5000
HANTU_STEPS = 50
BASE_WIN = (13, 100)       # pilot B0, D.1
STAB_MAX = 0.20
LANTAI_MAX = 0.05
LANGIT_MAX = 0.20
DMG_MAX = 150.0
TOL_LO, TOL_HI = 49.5, 50.5
LABEL_KUAT = "lolos, didominasi kekuatan"
LABEL_M3 = "M3 terbukti"


class GagalTeknis(Exception):
    """Kondisi gagal teknis menurut spek: hentikan dan laporkan."""


# ---------------------------------------------------------------- statistik dasar
def rank_avg(v):
    v = np.asarray(v, float)
    uniq, inv, cnt = np.unique(v, return_inverse=True, return_counts=True)
    cum = np.cumsum(cnt)
    return (cum - (cnt - 1) / 2.0)[inv.ravel()], cnt


def mannwhitney(x, y):
    """Mann-Whitney dua sisi, koreksi ties pada varians, aproksimasi normal dengan koreksi
    kontinuitas 0,5 (sama dengan scipy method='asymptotic'). Kembalian: (U_x, p)."""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    n1, n2 = len(x), len(y)
    big_n = n1 + n2
    ranks, cnt = rank_avg(np.concatenate([x, y]))
    u1 = ranks[:n1].sum() - n1 * (n1 + 1) / 2.0
    mu = n1 * n2 / 2.0
    tie = float((cnt.astype(float) ** 3 - cnt).sum())
    var = n1 * n2 / 12.0 * ((big_n + 1) - tie / (big_n * (big_n - 1)))
    if var <= 0:
        return u1, 1.0
    z = max(0.0, (abs(u1 - mu) - 0.5) / math.sqrt(var))
    return u1, min(1.0, math.erfc(z / math.sqrt(2.0)))


def cliff(a, b):
    """Cliff's delta = P(a > b) - P(a < b)."""
    a = np.asarray(a, float)
    b = np.sort(np.asarray(b, float))
    lo = np.searchsorted(b, a, side="left")
    hi = np.searchsorted(b, a, side="right")
    gt = int(lo.sum())
    lt = int((len(b) - hi).sum())
    return (gt - lt) / (len(a) * len(b))


def cohen_d(ref, sty):
    """(rerata Referensi - rerata gaya) / SD gabungan; positif = gaya lebih rendah."""
    ref = np.asarray(ref, float)
    sty = np.asarray(sty, float)
    n1, n2 = len(ref), len(sty)
    if n1 < 2 or n2 < 2:
        return float("nan")
    sp = math.sqrt(((n1 - 1) * ref.var(ddof=1) + (n2 - 1) * sty.var(ddof=1)) / (n1 + n2 - 2))
    return float("nan") if sp == 0 else (ref.mean() - sty.mean()) / sp


def wilson(k, n, z=1.96):
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, c - h), min(1.0, c + h)


def fisher_two_sided(a, b, c, d):
    """Fisher exact dua sisi (jumlah peluang tabel yang tidak lebih mungkin dari tabel teramati,
    toleransi relatif 1e-7, sama dengan scipy)."""
    r1, r2, c1 = a + b, c + d, a + c
    n = r1 + r2
    den = math.comb(n, r1)

    def pm(k):
        return math.comb(c1, k) * math.comb(n - c1, r1 - k) / den

    obs = pm(a)
    lo, hi = max(0, r1 - (n - c1)), min(r1, c1)
    return min(1.0, sum(pm(k) for k in range(lo, hi + 1) if pm(k) <= obs * (1 + 1e-7)))


def holm_pocock(pvals):
    """pvals: {nama: p}. Kembalian {nama: (p, ambang, signifikan)}. Urut p naik; berhenti pada
    perbandingan pertama yang gagal (sisanya tidak signifikan)."""
    order = sorted(pvals, key=lambda k: pvals[k])
    out, stop = {}, False
    for i, k in enumerate(order):
        thr = HOLM[min(i, len(HOLM) - 1)]
        ok = (not stop) and pvals[k] < thr
        if not ok:
            stop = True
        out[k] = (pvals[k], thr, ok)
    return out


def _seed_for(label):
    return np.random.default_rng([SEED, zlib.crc32(label.encode("utf-8"))])


def boot_block(ref, sty, rng, n_boot=BOOT_N):
    """Bootstrap persentil, resample di dalam blok tiap sel. ref/sty: dict blok -> (dmg, dur).
    Kembalian: array drop, array L, array L_D (per replika)."""
    def draw(blocks):
        s_d = 0.0
        s_t = 0.0
        n = 0
        for b in sorted(blocks):
            d, t = blocks[b]
            idx = rng.integers(0, len(d), size=(n_boot, len(d)))
            s_d = s_d + d[idx].sum(axis=1)
            s_t = s_t + t[idx].sum(axis=1)
            n += len(d)
        return s_d / n, s_t / n

    md_r, mt_r = draw(ref)
    md_s, mt_s = draw(sty)
    with np.errstate(divide="ignore", invalid="ignore"):
        drop = 1.0 - md_s / md_r
        big_l = np.log(md_r / md_s)
        l_d = np.log(mt_r / mt_s)
    return drop, big_l, l_d


# ---------------------------------------------------------------- baca berkas
def _num(s):
    s = (s or "").strip()
    if s == "":
        return None
    try:
        return float(s)
    except ValueError:
        return s   # mis. AnomalyInstance "new"/"old"


def _read(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def baca_play(entry, base):
    """Gabungkan eval_, metrics_, player_ satu Play dengan kunci Episode. Kembalian (rows, info)."""
    def p(k):
        return entry[k] if os.path.isabs(entry[k]) else os.path.join(base, entry[k])

    ev, me, pl = _read(p("eval")), _read(p("metrics")), _read(p("player"))
    info = {"sesi": entry["sesi"], "run_id": entry.get("run_id", "?"), "n_eval": len(ev),
            "n_metrics": len(me), "n_player": len(pl)}
    keys = [[r["Episode"] for r in x] for x in (ev, me, pl)]
    if not (len(ev) == len(me) == len(pl) and keys[0] == keys[1] == keys[2]):
        info["sejajar"] = False
        raise GagalTeknis("jumlah baris atau kunci Episode tidak sejajar (eval/metrics/player) di Play "
                          f"{info['run_id']}: {len(ev)}/{len(me)}/{len(pl)}")
    info["sejajar"] = True
    rows = []
    for e, m, q in zip(ev, me, pl):
        try:
            row = {
                "ep": int(e["Episode"]), "dmg": float(e["DamageDealt"]), "won": int(e["EnemyWon"]),
                "outcome": m["Outcome"], "dur": float(m["DurationSeconds"]), "steps_m": int(m["Steps"]),
                "enc": _num(m["MeanEncirclementSpanDeg"]), "distp": _num(m["MeanDistanceToPlayer"]),
                "pl": {k: (v if k == "Outcome" else _num(v)) for k, v in q.items()},
                "sesi": entry["sesi"], "play": info["run_id"],
            }
        except (KeyError, ValueError, TypeError) as exc:
            raise GagalTeknis(f"Play {info['run_id']} episode {e.get('Episode')}: kolom hilang atau bukan angka ({exc!r})")
        for kol in WAJIB_PLAYER:
            v = row["pl"].get(kol)
            if not isinstance(v, float):
                raise GagalTeknis(f"Play {info['run_id']} episode {row['ep']}: kolom {kol} di player_*.csv kosong "
                                  f"atau bukan angka ({v!r})")
        rows.append(row)
    return rows, info


# ---------------------------------------------------------------- Langkah C: pemilihan baris
def tandai_play(rows):
    """Beri alasan pembuangan per baris (alasan pertama menurut urutan: episode_1_2, hantu,
    sesudah_hantu, serap_timeout) dan hitung cek konsistensi. Baris diasumsikan berurutan menurut Episode."""
    n = len(rows)
    hantu = []
    for r in rows:
        q = r["pl"]
        hantu.append(q["Spawns"] == 0 or (q["Steps"] < HANTU_STEPS and r["outcome"] != "EnemyWon"))
    cek = {"timeout_tak_berimpit": [], "dmg_gt150_tanpa_timeout": [], "dmg_gt150_dengan_timeout": 0,
           "enemywon_beda_outcome": 0, "anomali_beda_flag": 0}
    for i, r in enumerate(rows):
        q = r["pl"]
        t_flag = q["TimeoutSuspect"] == 1
        sp = q["Spawns"] > 1
        t_rule = t_flag or q["Steps"] >= TIMEOUT_STEPS or sp
        if t_flag != sp:
            cek["timeout_tak_berimpit"].append(r["ep"])
        if r["dmg"] > DMG_MAX + 1e-6:
            if t_flag:
                cek["dmg_gt150_dengan_timeout"] += 1
            else:
                cek["dmg_gt150_tanpa_timeout"].append(r["ep"])
        if (r["won"] == 1) != (r["outcome"] == "EnemyWon"):
            cek["enemywon_beda_outcome"] += 1
        r["anomali"] = r["outcome"] == "EnemyWon" and r["dur"] < ANOMALI_DETIK
        if r["anomali"] != (q["AnomalyFlag"] == 1):
            cek["anomali_beda_flag"] += 1
        if r["ep"] in (1, 2):
            r["alasan"] = "episode_1_2"
        elif hantu[i]:
            r["alasan"] = "hantu"
        elif i > 0 and hantu[i - 1]:
            r["alasan"] = "sesudah_hantu"
        elif t_rule:
            r["alasan"] = "serap_timeout"
        else:
            r["alasan"] = None
    return cek


WAJIB_PLAYER = ("Steps", "Spawns", "TimeoutSuspect", "AnomalyFlag", "DurationSeconds")
ALASAN = ["episode_1_2", "hantu", "sesudah_hantu", "serap_timeout"]


def pilih_baris(manifest_sel, base, aturan=True):
    """Langkah C untuk satu sel. Kembalian dict: plays (info per Play), terpakai (baris sah yang
    dipakai, dengan 'blok'), kurang {sesi: kekurangan}, galat (list gagal teknis)."""
    plays, galat = [], []
    per_sesi = {}
    for entry in manifest_sel:
        try:
            rows, info = baca_play(entry, base)
        except GagalTeknis as e:
            galat.append(str(e))
            plays.append({"sesi": entry["sesi"], "run_id": entry.get("run_id", "?"), "sejajar": False})
            continue
        cek = tandai_play(rows)
        info["cek"] = cek
        info["mentah"] = len(rows)
        info["dibuang"] = {a: sum(1 for r in rows if r["alasan"] == a) for a in ALASAN}
        info["sah"] = sum(1 for r in rows if r["alasan"] is None)
        sm = sum(r["steps_m"] for r in rows)
        st = sum(r["dur"] for r in rows)
        info["steps_per_detik"] = sm / st if st > 0 else float("nan")
        info["baris_luar_toleransi"] = sum(1 for r in rows if r["steps_m"] >= 500 and not
                                           (r["dur"] > 0 and TOL_LO <= r["steps_m"] / r["dur"] <= TOL_HI))
        if cek["dmg_gt150_tanpa_timeout"]:
            galat.append(f"Play {info['run_id']}: DamageDealt > 150 tanpa TimeoutSuspect = 1 di episode "
                         f"{cek['dmg_gt150_tanpa_timeout']} (tanda bug logger)")
        if cek["timeout_tak_berimpit"]:
            galat.append(f"Play {info['run_id']}: TimeoutSuspect = 1 dan Spawns > 1 tidak berimpit di episode "
                         f"{cek['timeout_tak_berimpit']}")
        plays.append(info)
        per_sesi.setdefault(entry["sesi"], []).extend(rows)
    terpakai, kurang = [], {}
    for sesi in sorted(per_sesi):
        rows = per_sesi[sesi]
        if aturan:
            sah = [r for r in rows if r["alasan"] is None]
            pakai = sah[:BARIS_PER_SESI]
            if len(pakai) < BARIS_PER_SESI:
                kurang[sesi] = BARIS_PER_SESI - len(pakai)
            for r in pakai:
                r["blok"] = sesi
            terpakai.extend(pakai)
        else:
            for r in rows:
                r["alasan"] = None
            half = (len(rows) + 1) // 2   # hanya uji: blok = dua separuh baris
            for i, r in enumerate(rows):
                r["blok"] = 1 if i < half else 2
            terpakai.extend(rows)
    return {"plays": plays, "terpakai": terpakai, "kurang": kurang, "galat": galat}


# ---------------------------------------------------------------- himpunan analisis
class Himpunan:
    """Baris satu sel untuk satu analisis (utama atau sensitivitas)."""

    def __init__(self, rows):
        self.rows = rows
        self.dmg = np.array([r["dmg"] for r in rows], float)
        self.dur = np.array([r["dur"] for r in rows], float)
        self.won = np.array([r["won"] for r in rows], int)
        self.blok = np.array([r["blok"] for r in rows], int)
        ok = np.array([bool(r["dur"] > 0 and math.isfinite(r["dur"])) for r in rows], dtype=bool)
        # Baris sah bukan anomali dengan durasi <= 0 atau bukan angka = tanda bug logger (gagal teknis). Episode anomali
        # berdurasi <= 0 hanya dikeluarkan dari laju per detik (syarat (d) dan deskriptif laju); tetap masuk yang lain.
        bad = [r for r, o in zip(rows, ok) if not o and not r.get("anomali", False)]
        if bad:
            raise GagalTeknis("DurationSeconds <= 0 atau bukan angka pada baris sah bukan anomali (laju per detik tidak "
                              "terdefinisi): " + ", ".join(f"{r['play']} episode {r['ep']}" for r in bad[:5]))
        self.laju_ok = ok
        self.n_tanpa_laju = int((~ok).sum())
        self.rate = self.dmg[ok] / self.dur[ok]

    @property
    def n(self):
        return len(self.rows)

    def blocks(self):
        return {int(b): (self.dmg[self.blok == b], self.dur[self.blok == b]) for b in np.unique(self.blok)}


def buat_himpunan(terpakai, max_sesi, utama):
    rows = [r for r in terpakai if r["blok"] <= max_sesi and (not utama or not r["anomali"])]
    return Himpunan(rows)


# ---------------------------------------------------------------- Langkah D
def prasyarat_referensi(h):
    k, n = int(h.won.sum()), h.n
    lo, hi = wilson(k, n)
    p_f = float(fisher_two_sided(k, n - k, BASE_WIN[0], BASE_WIN[1] - BASE_WIN[0]))
    bm = {int(b): float(h.dmg[h.blok == b].mean()) for b in np.unique(h.blok)}
    gab = float(h.dmg.mean())
    stab = (max(bm.values()) - min(bm.values())) / gab if gab > 0 else float("inf")
    p0 = float((h.dmg <= 0).mean())
    p150 = float((h.dmg >= DMG_MAX - 1e-6).mean())
    return {"k": k, "n": n, "wilson": (lo, hi), "fisher_p": p_f, "blok_rerata": bm, "stab": stab,
            "stabil": bool(stab <= STAB_MAX), "p0": p0, "p150": p150,
            "lantai": bool(p0 > LANTAI_MAX), "langit": bool(p150 > LANGIT_MAX),
            "lolos": bool(p_f >= 0.05 and stab <= STAB_MAX)}


def kriteria_dasar(ref, sty):
    drop = float(1.0 - sty.dmg.mean() / ref.dmg.mean())
    _, p = mannwhitney(ref.dmg, sty.dmg)
    return {"drop": drop, "p": float(p), "delta": float(cliff(ref.dmg, sty.dmg)), "delta_dur": float(cliff(ref.dur, sty.dur)),
            "delta_rate": float(cliff(ref.rate, sty.rate)), "d": float(cohen_d(ref.dmg, sty.dmg))}


def prasyarat_sensitivitas(ref, sens):
    c = kriteria_dasar(ref, sens)
    c["lolos"] = bool(c["drop"] >= MIN_DROP and c["p"] < ALPHA_SENS and c["delta"] >= MIN_DELTA)
    return c


# ---------------------------------------------------------------- Langkah E
def label_dari_rasio(rasio, ik):
    lab = LABEL_KUAT if rasio > 0.5 else LABEL_M3
    if ik is not None and ik[0] <= 0.5 <= ik[1]:
        lab += " (batas: IK memuat 0,5)"
    return lab


def kriteria_gaya(ref, sty, nama, tag, n_boot=BOOT_N):
    """E.1 dan E.4 untuk satu gaya (p belum dikoreksi Holm)."""
    c = kriteria_dasar(ref, sty)
    rng = _seed_for(f"boot|{tag}|{nama}")
    drop_b, l_b, ld_b = boot_block(ref.blocks(), sty.blocks(), rng, n_boot)
    c["drop_ik"] = tuple(np.percentile(drop_b, [2.5, 97.5]))
    m_r, m_s = ref.dmg.mean(), sty.dmg.mean()
    d_r, d_s = ref.dur.mean(), sty.dur.mean()
    big_l = math.log(m_r / m_s) if m_s > 0 else float("inf")
    l_d = math.log(d_r / d_s)
    c["L"], c["L_D"] = big_l, l_d
    c["L_R"] = big_l - l_d
    if big_l > 0 and math.isfinite(big_l):
        c["rasio"] = l_d / big_l
        ok = l_b > 0
        ratio_b = ld_b[ok] / l_b[ok]
        c["rasio_ik"] = tuple(np.percentile(ratio_b, [2.5, 97.5])) if len(ratio_b) else None
        c["rasio_boot_n"] = int(ok.sum())
        c["label"] = label_dari_rasio(c["rasio"], c["rasio_ik"])
    else:
        c["rasio"], c["rasio_ik"], c["rasio_boot_n"], c["label"] = float("nan"), None, 0, "n/a (L <= 0)"
    return c


def gerbang_gaya(ref, gaya_set, tag):
    """gaya_set: {nama: Himpunan}. Terapkan E.1 sampai E.4. Kembalian {nama: dict}."""
    res = {g: kriteria_gaya(ref, h, g, tag) for g, h in gaya_set.items()}
    holm = holm_pocock({g: r["p"] for g, r in res.items()})
    for g, r in res.items():
        r["holm_ambang"], r["signifikan"] = holm[g][1], holm[g][2]
        r["a"] = bool(r["drop"] >= MIN_DROP)
        r["c"] = bool(r["delta"] >= MIN_DELTA)
        r["d_ok"] = bool(r["delta_rate"] >= MIN_DELTA)
        r["butir1"] = bool(r["a"] and r["signifikan"] and r["c"] and r["d_ok"])
    return res


def keputusan_tahap(res, tahap):
    """E.5 (tahap 1) dan E.6 (tahap 2)."""
    lolos = [g for g, r in res.items() if r["butir1"]]
    m3 = [g for g in lolos if res[g]["label"].startswith(LABEL_M3)]
    if m3:
        return "lanjut G2"
    if tahap == 1:
        return "tahap 2"
    return "G2 diputuskan bersama dospem" if lolos else "tidak ditemukan bukti M3"


# ---------------------------------------------------------------- Langkah E.7: cek X
def _lolos_x(rd, rt, sd, st):
    if sd.mean() <= 0 and rd.mean() <= 0:
        return False, False
    drop = 1.0 - sd.mean() / rd.mean()
    if drop < MIN_DROP:
        return False, False
    _, p = mannwhitney(rd, sd)
    if p >= HOLM[0]:
        return False, False
    if cliff(rd, sd) < MIN_DELTA:
        return False, False
    with np.errstate(divide="ignore", invalid="ignore"):
        if cliff(rd / rt, sd / st) < MIN_DELTA:
            return False, False
    big_l = math.log(rd.mean() / sd.mean()) if sd.mean() > 0 else float("inf")
    l_d = math.log(rt.mean() / st.mean())
    return True, (l_d / big_l <= 0.5 if big_l > 0 and math.isfinite(big_l) else True)


def simulasi_x(pool_dmg, pool_dur, n1, r_list, reps=SIM_REPS):
    """Peluang lolos syarat E.3 pada satu gaya berefek r (Holm paling ketat 0,0098), tahap 1 (n1 per
    lengan) dan sampai tahap 2 (kumulatif 2*n1 per lengan, baris tahap 1 dipertahankan).
    Kembalian {r: dict(tahap1, sampai_tahap2, tahap1_label, sampai_tahap2_label)}."""
    pool_dmg = np.asarray(pool_dmg, float)
    pool_dur = np.asarray(pool_dur, float)
    out = {}
    for r in r_list:
        rng = _seed_for(f"cekx|{r}")
        c1 = c2 = c1l = c2l = 0
        for _ in range(reps):
            ir = rng.integers(0, len(pool_dmg), size=2 * n1)
            is_ = rng.integers(0, len(pool_dmg), size=2 * n1)
            rd, rt = pool_dmg[ir], pool_dur[ir]
            sd, st = pool_dmg[is_] * (1.0 - r), pool_dur[is_]
            ok1, l1 = _lolos_x(rd[:n1], rt[:n1], sd[:n1], st[:n1])
            c1 += int(ok1)
            c1l += int(ok1 and l1)
            if ok1 and l1:
                c2 += 1
                c2l += 1
                continue
            # tahap 1 tidak lolos, atau lolos butir 1 tetapi berlabel kekuatan: tahap 2 dijalankan (E.5)
            ok2, l2 = _lolos_x(rd, rt, sd, st)
            c2 += 1 if ok1 else int(ok2)
            c2l += int(ok2 and l2)
        out[r] = {"tahap1": c1 / reps, "sampai_tahap2": c2 / reps,
                  "tahap1_label": c1l / reps, "sampai_tahap2_label": c2l / reps}
    return out


# ---------------------------------------------------------------- Langkah F: cek manipulasi
F_KOLOM = {
    "Agresif": [("MeanDistNearestEnemy", "nilai", -1, "lebih kecil"),
                ("FracManeuver", "nilai", -1, "lebih kecil")],
    "Lincah": [("FracManeuver", "nilai", +1, "lebih besar"),
               ("TargetSwitches", "menit", +1, "lebih besar"),
               ("Dashes", "menit", 0, "dilaporkan")],
    "HatiHati": [("Attacks", "menit", -1, "tidak lebih tinggi"),
                 ("FracStriking", "nilai", -1, "tidak lebih tinggi"),
                 ("MeanDistNearestEnemyLowHP", "nilai", +1, "lebih besar")],
}


def _kolom(rows, nama, jenis):
    out = []
    for r in rows:
        q = r["pl"]
        v = q.get(nama)
        if v is None:
            continue
        if jenis == "menit":
            d = q.get("DurationSeconds")
            if not d or d <= 0:
                continue
            v = v / d * 60.0
        out.append(v)
    return np.array(out, float)


def _gabungan_menit(rows, nama):
    tot = sum(r["pl"][nama] for r in rows)
    dur = sum(r["pl"]["DurationSeconds"] for r in rows)
    return tot / dur * 60.0 if dur > 0 else float("nan")


def cek_manipulasi(ref_rows, gaya_rows, sens_rows, nama):
    """Kembalian list baris tabel + cek fungsi untuk HatiHati."""
    out = []
    for kol, jenis, s, arah in F_KOLOM[nama]:
        g, rf = _kolom(gaya_rows, kol, jenis), _kolom(ref_rows, kol, jenis)
        sn = _kolom(sens_rows, kol, jenis) if sens_rows else np.array([])
        if not len(g) or not len(rf):
            out.append({"kolom": kol, "arah": arah, "tak_ada_data": True})
            continue
        dg = cliff(g, rf)
        ds = cliff(sn, rf) if len(sn) else float("nan")
        row = {"kolom": kol, "arah": arah, "s": s, "delta_gaya": dg, "delta_sens": ds,
               "rerata_ref": float(rf.mean()), "rerata_gaya": float(g.mean()),
               "rerata_sens": float(sn.mean()) if len(sn) else float("nan")}
        if jenis == "menit":
            row.update(gab_ref=_gabungan_menit(ref_rows, kol), gab_gaya=_gabungan_menit(gaya_rows, kol),
                       gab_sens=_gabungan_menit(sens_rows, kol) if sens_rows else float("nan"))
        if s == 0:
            row["label"] = "dilaporkan"
        else:
            da = s * dg
            dsa = s * ds if not math.isnan(ds) else 0.0
            row["delta_arah_gaya"], row["delta_arah_sens"] = da, s * ds if not math.isnan(ds) else float("nan")
            if da <= 0:
                row["label"] = "gagal"
            elif da > max(0.0, dsa):
                row["label"] = "jelas"
            else:
                row["label"] = "lemah"
        out.append(row)
    fungsi = None
    if nama == "HatiHati":
        fungsi = any((r["pl"].get("FracDefensiveMode") or 0) > 0 for r in gaya_rows)
    return out, fungsi


# ---------------------------------------------------------------- pembantu laporan
def fx(x, n=3):
    if x is None or (isinstance(x, float) and (math.isnan(x))):
        return "n/a"
    if isinstance(x, float) and math.isinf(x):
        return "inf"
    return f"{x:.{n}f}"


def yt(b):
    return "ya" if b else "tidak"


def tabel(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return out


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_blob(path):
    """Sama dengan `git hash-object <path>`. Memanggil git (memakai filter akhir baris repo) bila ada;
    bila tidak, hash byte mentah."""
    try:
        r = subprocess.run(["git", "hash-object", path], capture_output=True, text=True, timeout=20)
        if r.returncode == 0 and len(r.stdout.strip()) == 40:
            return r.stdout.strip()
    except Exception:
        pass
    with open(path, "rb") as fh:
        data = fh.read()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def git_head(folder):
    try:
        return subprocess.run(["git", "-C", folder, "rev-parse", "HEAD"], capture_output=True, text=True,
                              timeout=20).stdout.strip() or "n/a"
    except Exception:
        return "n/a"


# ---------------------------------------------------------------- mode --cek-teknis
def laporan_cek_teknis(manifest, base):
    L = ["# Cek teknis G1 (format buta)", "",
         "Hanya Langkah C dan kolom yang diizinkan Laporan 1. Tidak ada DamageDealt (selain cek > 150), "
         "Outcome/EnemyWon, durasi, kolom perilaku, atau jumlah anomali.", ""]
    ada_galat = False
    for sel in SELL:
        if sel not in manifest["sel"]:
            continue
        res = pilih_baris(manifest["sel"][sel], base, aturan=True)
        L += [f"## {sel}", ""]
        rows_t = []
        for p in res["plays"]:
            if not p.get("sejajar", False):
                rows_t.append([p["run_id"], p["sesi"], "-", "tidak", "-", "-", "-", "-", "-", "-"])
                continue
            d = p["dibuang"]
            rows_t.append([p["run_id"], p["sesi"], p["mentah"], "ya",
                           f"{d['episode_1_2']}/{d['hantu']}/{d['sesudah_hantu']}/{d['serap_timeout']}", p["sah"],
                           p["cek"]["dmg_gt150_dengan_timeout"] + len(p["cek"]["dmg_gt150_tanpa_timeout"]),
                           yt(not p["cek"]["timeout_tak_berimpit"]),
                           f"{fx(p['steps_per_detik'], 2)} ({yt(TOL_LO <= p['steps_per_detik'] <= TOL_HI)})",
                           p["baris_luar_toleransi"]])
        L += tabel(["Play", "Sesi", "Baris mentah", "Kunci sejajar", "Dibuang (awal/hantu/sesudah hantu/Timeout)",
                    "Baris sah", "Baris DamageDealt > 150", "TimeoutSuspect dan Spawns>1 berimpit",
                    "Steps/detik (dalam 49,5-50,5)", "Baris Steps>=500 di luar toleransi"], rows_t)
        L.append("")
        cons = all(p.get("cek", {}).get("enemywon_beda_outcome", 0) == 0 for p in res["plays"] if p.get("sejajar"))
        anom = all(p.get("cek", {}).get("anomali_beda_flag", 0) == 0 for p in res["plays"] if p.get("sejajar"))
        L.append(f"- EnemyWon konsisten dengan Outcome: {yt(cons)}; tanda anomali hitungan skrip selaras dengan "
                 f"AnomalyFlag: {yt(anom)}.")
        per_sesi = {}
        for r in res["terpakai"]:
            per_sesi[r["blok"]] = per_sesi.get(r["blok"], 0) + 1
        sah_sesi = {}
        for p in res["plays"]:
            if p.get("sejajar"):
                sah_sesi[p["sesi"]] = sah_sesi.get(p["sesi"], 0) + p["sah"]
        for sesi in sorted(sah_sesi):
            if sesi in res["kurang"]:
                k = res["kurang"][sesi]
                L.append(f"- Sesi {sesi}: baris sah {sah_sesi[sesi]} (< {BARIS_PER_SESI}); Play susulan di sesi yang sama "
                         f"dengan targetEpisodes = {k} + 2 + 3 = {k + 5}.")
            else:
                L.append(f"- Sesi {sesi}: baris sah {sah_sesi[sesi]} (>= {BARIS_PER_SESI}); dipakai {per_sesi.get(sesi, 0)}.")
        if res["galat"]:
            ada_galat = True
            L += ["", "**GAGAL TEKNIS:**"] + [f"- {g}" for g in res["galat"]]
        L.append("")
    L.append("Hasil keseluruhan: " + ("**GAGAL TEKNIS, hentikan dan laporkan**" if ada_galat else "tidak ada gagal teknis"))
    return "\n".join(L) + "\n", ada_galat


# ---------------------------------------------------------------- mode --analisis
def periksa_manifest(manifest, base, tahap):
    """Kelengkapan manifest (hanya bila aturan menyala). Tahap 1: kelima sel dengan sesi {1, 2}. Tahap 2: Referensi
    dan 3 gaya dengan sesi {1, 2, 3, 4}, Sensitivitas {1, 2}. Satu CSV tidak boleh tercantum dua kali."""
    perlu = {s: {1, 2} for s in SELL}
    if tahap == 2:
        for s in ["Referensi"] + GAYA:
            perlu[s] = {1, 2, 3, 4}
    galat, lihat = [], {}
    sel = manifest.get("sel", {})
    for s in sorted(set(sel) - set(SELL)):
        galat.append(f"sel tidak dikenal di manifest: {s}")
    for s, sesi_perlu in perlu.items():
        if s not in sel:
            galat.append(f"sel {s} tidak ada di manifest (tahap {tahap} mewajibkan sesi {sorted(sesi_perlu)})")
            continue
        ada = {e["sesi"] for e in sel[s]}
        if ada != sesi_perlu:
            galat.append(f"sel {s}: sesi di manifest {sorted(ada)}, tahap {tahap} mewajibkan {sorted(sesi_perlu)}")
    for s, lst in sel.items():
        for e in lst:
            for k in ("eval", "metrics", "player"):
                pth = e[k] if os.path.isabs(e[k]) else os.path.join(base, e[k])
                key = os.path.normcase(os.path.realpath(pth))
                if key in lihat:
                    galat.append(f"berkas {k} tercantum dua kali di manifest: {s}/{e.get('run_id', '?')} dan {lihat[key]}")
                lihat[key] = f"{s}/{e.get('run_id', '?')}"
    if galat:
        raise GagalTeknis("manifest tidak lengkap: " + "; ".join(galat))


def analisis(manifest, base, tahap, aturan=True, meta=None, n_boot=BOOT_N, reps=SIM_REPS):
    """Kembalian (teks_utama, teks_tersegel_atau_None, keputusan, galat)."""
    meta = meta or {}
    if aturan:
        periksa_manifest(manifest, base, tahap)
    pilih = {s: pilih_baris(manifest["sel"][s], base, aturan) for s in SELL if s in manifest["sel"]}
    galat = [g for r in pilih.values() for g in r["galat"]]
    if aturan:
        galat += [f"{s}: sesi {k} kurang {v} baris sah" for s, r in pilih.items() for k, v in r["kurang"].items()]
    if "Referensi" not in pilih:
        galat.append("sel Referensi tidak ada di manifest")
    if galat:
        raise GagalTeknis("; ".join(galat))

    L = ["# Laporan analisis G1", ""]
    seg = ["# Berkas tersegel: kriteria gaya G1 (tidak dibuka sampai peneliti memutuskan)", ""]

    # 1. setup
    L += ["## 1. Setup", ""]
    here = os.path.dirname(os.path.abspath(__file__))
    setup = [["Hash commit code (HEAD)", git_head(here)],
             ["Hash berkas skrip (git hash-object)", git_blob(os.path.abspath(__file__))],
             ["Python / numpy", f"{platform.python_version()} / {np.__version__}"],
             ["Seed RNG (bootstrap, cek X)", f"{SEED} (bootstrap {n_boot}, cek X {reps} ulangan)"],
             ["Mode", "uji-tanpa-aturan (HANYA UJI)" if not aturan else f"analisis tahap {tahap}"]]
    if meta.get("model"):
        setup.append(["SHA-256 model", sha256_file(meta["model"])])
    for s, pth in (meta.get("preset") or {}).items():
        setup.append([f"Hash preset {s}", git_blob(pth)])
    for s in pilih:
        setup.append([f"Run-id {s}", ", ".join(p["run_id"] for p in pilih[s]["plays"])])
    L += tabel(["Item", "Nilai"], setup) + [""]

    # 2. pemilihan baris
    L += ["## 2. Pemilihan baris (Langkah C)", ""]
    rows2 = []
    for s, r in pilih.items():
        for p in r["plays"]:
            d = p["dibuang"]
            rows2.append([s, p["run_id"], p["sesi"], p["mentah"], d["episode_1_2"], d["hantu"], d["sesudah_hantu"],
                          d["serap_timeout"], p["sah"]])
    L += tabel(["Sel", "Play", "Sesi", "Mentah", "Dibuang: ep 1-2", "hantu", "sesudah hantu", "serap Timeout", "Sah"], rows2)
    L.append("")
    anom_rows = []
    for s, r in pilih.items():
        na = sum(1 for x in r["terpakai"] if x["anomali"])
        anom_rows.append([s, len(r["terpakai"]), na, len(r["terpakai"]) - na])
    L += tabel(["Sel", "Baris sah dipakai", "Anomali", "n utama"], anom_rows) + [""]
    sesudah = []
    for s, r in pilih.items():
        # episode sesudah setiap anomali (C.3): dari baris terpakai berurutan
        urut = r["terpakai"]
        for i, x in enumerate(urut):
            if x["anomali"] and i + 1 < len(urut):
                y = urut[i + 1]
                sesudah.append([s, f"{x['play']} ep {x['ep']}", f"ep {y['ep']}", int(y["pl"]["Steps"]), int(y["pl"]["Spawns"])])
    if sesudah:
        L += ["Episode sesudah setiap anomali (C.3):", ""]
        L += tabel(["Sel", "Anomali", "Episode sesudahnya", "Steps", "Spawns"], sesudah) + [""]

    tahap_list = [1] if tahap == 1 else [1, 2]
    keputusan = {}
    sealed_any = False

    def himp(sel, max_sesi, utama):
        return buat_himpunan(pilih[sel]["terpakai"], max_sesi, utama)

    # D (dihitung sekali dari data tahap 1 untuk Sensitivitas; Referensi mengikuti tahap)
    for t in tahap_list:
        mx = 2 if t == 1 else 4
        L += [f"## Tahap {t}", ""]
        if not aturan:
            mx = 99
        ref_u, ref_s = himp("Referensi", mx, True), himp("Referensi", mx, False)
        d1_u, d1_s = prasyarat_referensi(ref_u), prasyarat_referensi(ref_s)
        sens_ok = None
        sens_c = None
        if "Sensitivitas" in pilih:
            ref1 = himp("Referensi", 2 if aturan else 99, True)
            sens_c = prasyarat_sensitivitas(ref1, himp("Sensitivitas", 2 if aturan else 99, True))
            sens_ok = sens_c["lolos"]
        L += [f"### 3. Prasyarat (Langkah D), tahap {t}", ""]
        rr = []
        for nama, d1 in (("utama (menentukan)", d1_u), ("sensitivitas (dilaporkan)", d1_s)):
            rr.append([nama, f"{d1['k']}/{d1['n']}", f"{fx(d1['wilson'][0])}-{fx(d1['wilson'][1])}", fx(d1["fisher_p"], 4),
                       "tidak terdeteksi beda" if d1["fisher_p"] >= 0.05 else "BEDA (p < 0,05)",
                       " / ".join(f"b{b}={fx(v, 1)}" for b, v in d1["blok_rerata"].items()),
                       fx(d1["stab"]), yt(d1["stabil"]), fx(d1["p0"]), fx(d1["p150"])])
        L += tabel(["Analisis", "EnemyWon", "Wilson 95%", "Fisher p vs 13/100", "Tafsir", "Rerata damage per blok",
                    "Selisih blok / rerata gabungan", "Stabil (<= 20%)", "Damage 0", "Damage 150"], rr) + [""]
        if d1_u["lantai"]:
            L.append(f"- Keterbatasan: proporsi damage 0 Referensi {fx(d1_u['p0'])} > {LANTAI_MAX}.")
        if d1_u["langit"]:
            L.append(f"- Keterbatasan: proporsi damage 150 Referensi {fx(d1_u['p150'])} > {LANGIT_MAX}.")
        L.append(f"- Prasyarat Referensi: **{'lolos' if d1_u['lolos'] else 'perlu dibahas (berkas kriteria gaya tersegel)'}**.")
        if sens_c is not None:
            L.append(f"- Kontrol Sensitivitas (vs Referensi sesi 1-2): penurunan {fx(sens_c['drop'])}, p {fx(sens_c['p'], 5)}, "
                     f"Cliff's delta {fx(sens_c['delta'])} (delta durasi {fx(sens_c['delta_dur'])}, delta laju "
                     f"{fx(sens_c['delta_rate'])}), Cohen's d {fx(sens_c['d'])}: **{'lolos' if sens_ok else 'tidak lolos'}**.")
        L.append("")
        prasyarat_ok = bool(d1_u["lolos"]) and (sens_ok is None or bool(sens_ok))

        target = L if prasyarat_ok else seg
        if not prasyarat_ok:
            L += ["Prasyarat tidak lolos: bagian 4, 5, 7 (cek manipulasi), 8, dan keputusan mekanis tertulis di berkas "
                  "tersegel dan tidak dibuka sampai peneliti memutuskan.", ""]
            sealed_any = True
            seg += [f"## Tahap {t}", ""]

        gaya_ada = [g for g in GAYA if g in pilih]
        ref_s1 = himp("Referensi", 2 if aturan else 99, True)
        sens_h = himp("Sensitivitas", 2 if aturan else 99, True) if "Sensitivitas" in pilih else None
        res_u = res_s = None
        keputusan[t] = "tidak ada sel gaya di manifest"
        if gaya_ada:
            tag = f"t{t}"
            res_u = gerbang_gaya(ref_u, {g: himp(g, mx, True) for g in gaya_ada}, tag + "|utama")
            res_s = gerbang_gaya(ref_s, {g: himp(g, mx, False) for g in gaya_ada}, tag + "|sens")
            sens_lab = kriteria_gaya(ref_s1, sens_h, "Sensitivitas", tag + "|valid") if sens_h is not None else None
            target += [f"### 4. Kriteria per gaya (Langkah E), tahap {t}", ""]
            for judul, res in (("analisis utama", res_u), ("analisis sensitivitas", res_s)):
                rows4 = []
                for g in gaya_ada:
                    r = res[g]
                    rows4.append([g, f"{fx(r['drop'])} [{fx(r['drop_ik'][0])}, {fx(r['drop_ik'][1])}]", fx(r["p"], 5),
                                  fx(r["holm_ambang"], 4), yt(r["signifikan"]), fx(r["delta"]), fx(r["d"]),
                                  fx(r["delta_dur"]), fx(r["delta_rate"]),
                                  f"{yt(r['a'])}/{yt(r['signifikan'])}/{yt(r['c'])}/{yt(r['d_ok'])}", yt(r["butir1"]),
                                  fx(r["L"]), fx(r["L_D"]), fx(r["L_R"]),
                                  (fx(r["rasio"]) + (f" [{fx(r['rasio_ik'][0])}, {fx(r['rasio_ik'][1])}]" if r["rasio_ik"] else "")
                                   + (f" (replika L>0: {r['rasio_boot_n']})" if r["rasio_ik"] else "")),
                                  r["label"] if r["butir1"] else "-"])
                target += [f"**{judul}**", ""] + tabel(
                    ["Gaya", "Penurunan [IK 95%]", "p MW", "Ambang Holm", "Signifikan", "Cliff delta", "Cohen d", "delta durasi",
                     "delta laju", "(a)/(b)/(c)/(d)", "Memenuhi butir 1", "L", "L_D", "L_R", "L_D/L [IK 95%]", "Label"], rows4) + [""]
            if sens_lab is not None:
                target.append(f"Validasi label (tidak dipakai keputusan): Sensitivitas vs Referensi, L_D/L = {fx(sens_lab['rasio'])}, "
                              f"label {sens_lab['label']}." + ("" if sens_lab["label"].startswith(LABEL_KUAT) else
                                                              " **Tanda bahaya: Sensitivitas tidak berlabel kekuatan.**"))
                target.append("")
            keputusan[t] = keputusan_tahap(res_u, t)

        # 5. deskriptif semua sel (analisis utama)
        target += [f"### 5. Deskriptif sel (analisis utama), tahap {t}", ""]
        rows5 = []
        for s in SELL:
            if s not in pilih:
                continue
            h = himp(s, mx if s != "Sensitivitas" else (2 if aturan else 99), True)
            k = int(h.won.sum())
            lo, hi = wilson(k, h.n)
            menang = h.dur[h.won == 0]
            kalah = h.dur[h.won == 1]
            rows5.append([s, h.n, fx(h.dmg.mean(), 1), fx(float(np.median(h.dmg)), 1), fx(float(h.dmg.std(ddof=1)), 2),
                          fx(float((h.dmg <= 0).mean())), fx(float((h.dmg >= DMG_MAX - 1e-6).mean())),
                          f"{k}/{h.n} [{fx(lo)}, {fx(hi)}]", fx(float(menang.mean()) if len(menang) else float("nan"), 2),
                          fx(float(kalah.mean()) if len(kalah) else float("nan"), 2), fx(float(h.rate.mean()), 3)])
        target += tabel(["Sel", "n", "Rerata", "Median", "SD", "Damage 0", "Damage 150", "EnemyWon [Wilson]",
                         "Durasi PlayerWon (s)", "Durasi EnemyWon (s)", "Laju damage/detik"], rows5) + [""]
        # E.1(d): anomali berdurasi <= 0 dikeluarkan hanya dari laju (analisis sensitivitas); dilaporkan per sel
        tl = [f"{s} {himp(s, mx if s != 'Sensitivitas' else (2 if aturan else 99), False).n_tanpa_laju}" for s in SELL if s in pilih]
        target += ["Anomali berdurasi <= 0 yang dikeluarkan hanya dari laju per detik (syarat (d) dan kolom laju; analisis sensitivitas, "
                   "per sel): " + ", ".join(tl) + ". Analisis utama: 0 (anomali sudah dikeluarkan seluruhnya).", ""]

        # 6. E.7 cek X: hanya baris utama Referensi, tidak bergantung pada sel gaya
        n1 = max(ref_s1.n, 2)
        sim = simulasi_x(ref_u.dmg, ref_u.dur, n1, [0.25, 0.30, 0.35], reps)
        L += [f"### 6. Cek X (Langkah E.7), tahap {t}", "",
              f"Kumpulan resample: {ref_u.n} baris utama Referensi; n per lengan tahap 1 = {n1}, kumulatif tahap 2 = {2 * n1}; "
              f"seed {SEED}; {reps} ulangan; Holm paling ketat 0,0098.", ""]
        L += tabel(["r", "Peluang lolos tahap 1", "Peluang lolos sampai tahap 2", "(tambahan, bukan bagian E.7) dengan syarat label, tahap 1",
                    "(tambahan, bukan bagian E.7) dengan syarat label, sampai tahap 2"],
                   [[f"{int(r * 100)}%", fx(v["tahap1"]), fx(v["sampai_tahap2"]), fx(v["tahap1_label"]),
                     fx(v["sampai_tahap2_label"])] for r, v in sim.items()]) + [""]

        # 7. F cek manipulasi
        if gaya_ada:
            target += [f"### 7. Cek manipulasi (Langkah F), tahap {t}", ""]
            sens_rows = sens_h.rows if sens_h is not None else []
            for g in gaya_ada:
                tab, fungsi = cek_manipulasi(ref_u.rows, himp(g, mx, True).rows, sens_rows, g)
                target += [f"**{g}**", ""]
                rowsf = []
                for x in tab:
                    if x.get("tak_ada_data"):
                        rowsf.append([x["kolom"], x["arah"], "tidak ada data", "", "", "", "", ""])
                        continue
                    rowsf.append([x["kolom"], x["arah"],
                                  fx(x["rerata_ref"]) + (f" (gab {fx(x['gab_ref'], 2)}/mnt)" if "gab_ref" in x else ""),
                                  fx(x["rerata_gaya"]) + (f" (gab {fx(x['gab_gaya'], 2)}/mnt)" if "gab_gaya" in x else ""),
                                  fx(x["rerata_sens"]) + (f" (gab {fx(x['gab_sens'], 2)}/mnt)" if "gab_sens" in x else ""),
                                  fx(x.get("delta_arah_gaya", x["delta_gaya"])), fx(x.get("delta_arah_sens", x["delta_sens"])),
                                  x["label"]])
                target += tabel(["Kolom", "Arah", "Rerata Referensi", "Rerata gaya", "Rerata Sensitivitas", "delta_arah gaya",
                                 "delta_arah Sensitivitas", "Label"], rowsf) + [""]
                if fungsi is not None:
                    target += [f"Cek fungsi mode bertahan HatiHati (FracDefensiveMode > 0 di minimal satu episode): **{yt(fungsi)}**.", ""]

            # 8. G pembahasan wajib
            lolos = [g for g in gaya_ada if res_u[g]["butir1"]]
            if lolos:
                target += [f"### 8. Pembahasan wajib (Langkah G), tahap {t}", ""]
                for g in lolos:
                    target += [f"**{g}** (L_R = {fx(res_u[g]['L_R'])}, L_D = {fx(res_u[g]['L_D'])})", ""]
                    rowsg = []
                    for s in ("Referensi", g, "Sensitivitas"):
                        if s not in pilih:
                            continue
                        h = himp(s, mx if s != "Sensitivitas" else (2 if aturan else 99), True)
                        enc = np.array([r["enc"] for r in h.rows if r["enc"] is not None], float)
                        dist = np.array([r["distp"] for r in h.rows if r["distp"] is not None], float)
                        pw = h.dur[h.won == 0]
                        rowsg.append([s, f"{fx(enc.mean(), 1)} / {fx(enc.std(ddof=1), 1)}", f"{fx(dist.mean(), 2)} / {fx(dist.std(ddof=1), 2)}",
                                      f"{fx(float(pw.mean()) if len(pw) else float('nan'), 2)} / {fx(float(pw.std(ddof=1)) if len(pw) > 1 else float('nan'), 2)}",
                                      fx(_gabungan_menit(h.rows, "EnemyHits"), 2), fx(_gabungan_menit(h.rows, "HitsTaken"), 2),
                                      fx(_gabungan_menit(h.rows, "HitsBlockedInvincible"), 2)])
                    target += tabel(["Sel", "Encirclement (rerata / SD)", "Jarak ke pemain (rerata / SD)", "Durasi PlayerWon (rerata / SD)",
                                     "EnemyHits/mnt", "HitsTaken/mnt", "HitsBlockedInvincible/mnt"], rowsg) + [""]
            target += [f"### 9. Keputusan mekanis, tahap {t}", "", f"**{keputusan[t]}**", ""]
        if not prasyarat_ok:
            keputusan[t] = "prasyarat tidak lolos; keputusan ada di berkas tersegel (" + keputusan[t] + ")"
    L += ["## Keputusan akhir", ""]
    for t in tahap_list:
        k = keputusan[t]
        L.append(f"- Tahap {t}: " + (k if "tersegel" not in k else "tersegel (prasyarat tidak lolos)"))
    return "\n".join(L) + "\n", ("\n".join(seg) + "\n") if sealed_any else None, keputusan, galat


# ---------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--cek-teknis", action="store_true")
    mode.add_argument("--analisis", action="store_true")
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--tahap", type=int, choices=(1, 2), default=1)
    ap.add_argument("--out", help="berkas hasil Markdown (bawaan: cetak ke layar)")
    ap.add_argument("--model", help="path .onnx untuk SHA-256 di bagian setup")
    ap.add_argument("--preset-dir", help="folder berkas PlayerStyle_<Sel>.asset untuk hash di bagian setup")
    ap.add_argument("--uji-tanpa-aturan", action="store_true",
                    help="HANYA UJI: matikan aturan pengeluaran baris; izinkan n < 100; blok = dua separuh baris")
    a = ap.parse_args(argv)
    with open(a.manifest, encoding="utf-8") as fh:
        manifest = json.load(fh)
    base = os.path.dirname(os.path.abspath(a.manifest))
    if a.cek_teknis:
        teks, galat = laporan_cek_teknis(manifest, base)
        sealed = None
        rc = 2 if galat else 0
    else:
        meta = {"model": a.model}
        if a.preset_dir:
            meta["preset"] = {s: os.path.join(a.preset_dir, f"PlayerStyle_{s}.asset") for s in SELL
                              if os.path.exists(os.path.join(a.preset_dir, f"PlayerStyle_{s}.asset"))}
        try:
            teks, sealed, _, _ = analisis(manifest, base, a.tahap, aturan=not a.uji_tanpa_aturan, meta=meta)
            rc = 0
        except GagalTeknis as e:
            teks, sealed, rc = f"# GAGAL TEKNIS\n\n{e}\n\nAnalisis dihentikan (spek Langkah C).\n", None, 2
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(teks)
        print(f"hasil ditulis ke {a.out}")
        if sealed:
            sp = os.path.splitext(a.out)[0] + ".tersegel.md"
            with open(sp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(sealed)
            print(f"PRASYARAT TIDAK LOLOS: berkas kriteria gaya tersegel di {sp} (jangan dibuka)")
    else:
        print(teks)
        if sealed:
            print("PRASYARAT TIDAK LOLOS: berkas tersegel tidak dicetak; jalankan dengan --out")
    return rc


if __name__ == "__main__":
    sys.exit(main())
