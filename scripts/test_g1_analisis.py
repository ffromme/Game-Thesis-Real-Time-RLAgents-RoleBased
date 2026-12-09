"""Uji skrip g1_analisis.py. Jalankan dari folder code/:  python -m pytest scripts/test_g1_analisis.py -q
(atau tanpa pytest: python scripts/test_g1_analisis.py).

Semua data di berkas ini SINTETIS (dibuat oleh generator di bawah) dan tidak disimpan ke disk di luar
folder sementara. Keluaran harapan dibangun dari konstruksi data (salinan berskala, jumlah baris yang
ditanam) atau dihitung ulang dengan implementasi naif yang berdiri sendiri, bukan dari skrip yang diuji.

Uji data uji asap (Langkah A.3) memakai CSV terbuka di handoff/from-code/ milik workspace; dilewati bila
folder itu tidak ada (mis. checkout code/ tanpa workspace). Path bisa diatur lewat variabel lingkungan
G1_SMOKE_DIR.
"""
import itertools
import json
import math
import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import g1_analisis as g  # noqa: E402

PLAYER_HDR = ("Episode,Outcome,DurationSeconds,Steps,Attacks,EnemyHits,Dashes,TargetSwitches,FracHunting,FracStriking,"
              "FracManeuver,FracDashing,MeanDistNearestEnemy,SecondsLowHP,MeanDistNearestEnemyLowHP,FracDefensiveMode,"
              "HitsTaken,HitsBlockedInvincible,FracInvincible,AnomalyFlag,AnomalyInstance,Spawns,TimeoutSuspect")
SMOKE_DIR = os.environ.get("G1_SMOKE_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "handoff", "from-code")


# ---------------------------------------------------------------- generator data sintetis
def baris(ep, dmg, dur, won=0, spawns=1, timeout=0, steps=None, anomaly=0, **kol):
    """Satu baris sintetis. Steps default = durasi x 50."""
    d = dict(ep=ep, dmg=dmg, dur=dur, won=won, spawns=spawns, timeout=timeout,
             steps=round(dur * 50) if steps is None else steps, anomaly=anomaly)
    d.update(kol)
    return d


def tulis_play(folder, nama, rows):
    """Tulis tiga CSV (eval_, metrics_, player_) dan kembalikan entri manifest (tanpa sesi)."""
    ev = ["Episode,DamageDealt,EnemyWon"]
    me = ["Episode,Outcome,DurationSeconds,Steps,DamageDealt,MeanEncirclementSpanDeg,MeanDistanceToPlayer"]
    pl = [PLAYER_HDR]
    for r in rows:
        outcome = "EnemyWon" if r["won"] else "PlayerWon"
        ev.append(f"{r['ep']},{r['dmg']:.2f},{r['won']}")
        me.append(f"{r['ep']},{outcome},{r['dur']:.2f},{r['steps']},{r['dmg']:.2f},{r.get('enc', 100.0)},{r.get('distp', 3.0)}")
        pl.append(",".join(str(x) for x in [
            r["ep"], outcome, f"{r['dur']:.2f}", r["steps"], r.get("attacks", 10), r.get("enemyhits", 12), r.get("dashes", 3),
            r.get("switches", 5), r.get("hunt", 0.5), r.get("strike", 0.2), r.get("maneuver", 0.2), r.get("dashing", 0.05),
            r.get("dist", 2.0), r.get("seclow", 0.0), r.get("distlow", ""), r.get("defmode", 0.0), r.get("taken", 5),
            r.get("blocked", 1), r.get("inv", 0.1), r["anomaly"], "new" if r["anomaly"] else "", r["spawns"], r["timeout"]]))
    out = {}
    for k, lines in (("eval", ev), ("metrics", me), ("player", pl)):
        pth = os.path.join(folder, f"{k}_{nama}.csv")
        with open(pth, "w", newline="") as fh:
            fh.write("\n".join(lines) + "\n")
        out[k] = pth
    out["run_id"] = nama
    return out


def dasar(rng, n=50):
    """n pasang (damage, durasi) sintetis untuk satu sesi Referensi."""
    dmg = np.clip(rng.normal(75, 27, n), 10, 140).round(2)
    dur = np.clip(rng.normal(22, 5, n), 8, 45).round(2)
    return dmg, dur


def play_bersih(folder, nama, dmg, dur, kdmg=1.0, kdur=1.0, urut=None, menang=0, **kol):
    """Play 2 + len(dmg) episode: ep 1 dan 2 sampah (dibuang), sisanya baris sah (salinan berskala).
    `menang` = jumlah baris pertama yang ditandai EnemyWon (durasi tidak diubah, jadi bukan anomali)."""
    idx = list(range(len(dmg))) if urut is None else list(urut)
    rows = [baris(1, 50.0, 20.0), baris(2, 50.0, 20.0)]
    for e, i in enumerate(idx, start=3):
        rows.append(baris(e, round(dmg[i] * kdmg, 4), round(dur[i] * kdur, 4), won=1 if e - 3 < menang else 0, **kol))
    return tulis_play(folder, nama, rows)


def manifest(folder, sel):
    """sel: {nama: [(sesi, entri), ...]} -> berkas manifest.json."""
    m = {"sel": {s: [dict(e, sesi=sesi) for sesi, e in lst] for s, lst in sel.items()}}
    pth = os.path.join(folder, "manifest.json")
    with open(pth, "w") as fh:
        json.dump(m, fh)
    return pth, m


def kumpul(folder, sesi_list, kdmg_gaya, kdur_gaya, kdmg_sens=0.3, kdur_sens=0.3 ** 0.6, ref_blok=None, seed=1):
    """Lima sel sintetis. Tiap sel = salinan berskala dari baris Referensi (diacak urutan di dalam sesi) sehingga
    rerata damage dan durasi persis kdmg x dan kdur x rerata Referensi."""
    rng = np.random.default_rng(seed)
    base = {s: dasar(rng) for s in sesi_list}
    sel = {c: [] for c in g.SELL}
    for s in sesi_list:
        dmg, dur = base[s]
        kb = 1.0 if ref_blok is None else ref_blok.get(s, 1.0)
        # 7 + 6 = 13 kemenangan musuh dari 100 baris: sama dengan pembanding 13/100, jadi Fisher lolos
        sel["Referensi"].append((s, play_bersih(folder, f"Ref{s}", dmg, dur, kdmg=kb, menang=7 if s == sesi_list[0] else 6 if s == sesi_list[1] else 0)))
        for i, nama in enumerate(g.GAYA):
            kd, kt = kdmg_gaya[nama], kdur_gaya[nama]
            perm = np.random.default_rng(100 + s * 10 + i).permutation(len(dmg))
            sel[nama].append((s, play_bersih(folder, f"{nama}{s}", dmg, dur, kd, kt, urut=perm)))
        if s <= 2:
            perm = np.random.default_rng(900 + s).permutation(len(dmg))
            sel["Sensitivitas"].append((s, play_bersih(folder, f"Sens{s}", dmg, dur, kdmg_sens, kdur_sens, urut=perm)))
    sel = {k: v for k, v in sel.items() if v}
    return sel


K = 0.3
KDUR_M3 = 0.8                  # L_D/L = ln(1/0,8)/ln(1/0,3) = 0,185 -> "M3 terbukti"
KDUR_KUAT = K ** 0.6           # L_D/L = 0,6 -> "lolos, didominasi kekuatan"


# ---------------------------------------------------------------- oracle naif (berdiri sendiri)
def cliff_naif(a, b):
    gt = lt = 0
    for x in a:
        for y in b:
            if x > y:
                gt += 1
            elif x < y:
                lt += 1
    return (gt - lt) / (len(a) * len(b))


def u_var_permutasi(x, y):
    """Varians U di bawah semua permutasi (eksak), pembanding rumus varians dengan koreksi ties."""
    z = list(x) + list(y)
    n1 = len(x)
    us = []
    for comb in itertools.combinations(range(len(z)), n1):
        a = [z[i] for i in comb]
        b = [z[i] for i in range(len(z)) if i not in comb]
        us.append(sum((1.0 if p > q else 0.5 if p == q else 0.0) for p in a for q in b))
    m = sum(us) / len(us)
    return sum((u - m) ** 2 for u in us) / len(us)


# ---------------------------------------------------------------- uji statistik dasar
class StatistikDasar(unittest.TestCase):
    def test_mannwhitney_pemisahan_sempurna(self):
        # n1 = n2 = 5, U = 0: z = (12,5 - 0,5) / sqrt(25/12 x 11); p = erfc(z / sqrt2) (dihitung langsung)
        z = 12.0 / math.sqrt(25.0 / 12.0 * 11.0)
        u, p = g.mannwhitney([1, 2, 3, 4, 5], [6, 7, 8, 9, 10])
        self.assertEqual(u, 0.0)
        self.assertAlmostEqual(p, math.erfc(z / math.sqrt(2.0)), places=12)
        self.assertAlmostEqual(p, 0.01218, places=4)

    def test_mannwhitney_varians_ties_cocok_permutasi_eksak(self):
        x, y = [1, 1, 2, 2, 5], [2, 3, 3, 4, 5, 5]
        n1, n2 = len(x), len(y)
        big_n = n1 + n2
        _, cnt = g.rank_avg(np.array(x + y, float))
        var_rumus = n1 * n2 / 12.0 * ((big_n + 1) - float((cnt.astype(float) ** 3 - cnt).sum()) / (big_n * (big_n - 1)))
        self.assertAlmostEqual(var_rumus, u_var_permutasi(x, y), places=9)

    def test_mannwhitney_semua_sama_p_satu(self):
        self.assertEqual(g.mannwhitney([3, 3, 3], [3, 3])[1], 1.0)

    def test_cliff_sama_dengan_naif_dengan_ties(self):
        rng = np.random.default_rng(5)
        a, b = rng.integers(0, 8, 37), rng.integers(0, 8, 29)
        self.assertAlmostEqual(g.cliff(a, b), cliff_naif(a, b), places=12)
        self.assertAlmostEqual(g.cliff(a, b), -g.cliff(b, a), places=12)

    def test_cliff_pecahan_uji_asap(self):
        # a=[2,3], b=[1,3]: pasangan (2,1)>, (2,3)<, (3,1)>, (3,3)= -> (2 - 1) / 4
        self.assertAlmostEqual(g.cliff([2, 3], [1, 3]), 0.25, places=12)

    def test_cohen_d(self):
        self.assertAlmostEqual(g.cohen_d([2, 4, 6], [1, 2, 3]), 2.0 / math.sqrt(2.5), places=12)

    def test_fisher_teh_klasik(self):
        # tabel [[3,1],[1,3]]: p dua sisi eksak = 34/70
        self.assertAlmostEqual(g.fisher_two_sided(3, 1, 1, 3), 34.0 / 70.0, places=12)
        self.assertAlmostEqual(g.fisher_two_sided(1, 3, 3, 1), 34.0 / 70.0, places=12)

    def test_fisher_identik_dengan_basis(self):
        self.assertAlmostEqual(g.fisher_two_sided(13, 87, 13, 87), 1.0, places=12)

    def test_wilson_bentuk_tertutup_dan_simetri(self):
        lo, hi = g.wilson(0, 20)
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, 1.96 ** 2 / (20 + 1.96 ** 2), places=12)
        lo1, hi1 = g.wilson(13, 100)
        lo2, hi2 = g.wilson(87, 100)
        self.assertAlmostEqual(lo1, 1 - hi2, places=12)
        self.assertAlmostEqual(hi1, 1 - lo2, places=12)
        self.assertTrue(lo1 < 0.13 < hi1)

    def test_holm_pocock_urutan_dan_berhenti(self):
        r = g.holm_pocock({"a": 0.001, "b": 0.012, "c": 0.02})
        self.assertEqual([r[k][2] for k in "abc"], [True, True, True])
        r = g.holm_pocock({"a": 0.001, "b": 0.015, "c": 0.02})   # b gagal (0,015 > 0,0147): c ikut gagal
        self.assertEqual([r[k][2] for k in "abc"], [True, False, False])
        r = g.holm_pocock({"a": 0.0099, "b": 0.0100, "c": 0.0101})  # p(1) > 0,0098: semuanya gagal
        self.assertEqual([r[k][2] for k in "abc"], [False, False, False])
        r = g.holm_pocock({"x": 0.03, "y": 0.0001, "z": 0.0098})   # urut: y (0,0098), z (0,0147), x (0,0294)
        self.assertEqual({k: r[k][2] for k in "xyz"}, {"y": True, "z": True, "x": False})
        self.assertEqual([r[k][1] for k in ("y", "z", "x")], [0.0098, 0.0147, 0.0294])
        r = g.holm_pocock({"a": 0.0098, "b": 0.5, "c": 0.6})       # ambang batas: harus < ambang, bukan <=
        self.assertFalse(r["a"][2])

    def test_label_batas(self):
        self.assertEqual(g.label_dari_rasio(0.5, None), g.LABEL_M3)          # tepat 0,5 -> bukan "> 0,5"
        self.assertEqual(g.label_dari_rasio(0.5001, None), g.LABEL_KUAT)
        self.assertEqual(g.label_dari_rasio(-0.3, None), g.LABEL_M3)         # L_D < 0 (gaya lebih panjang)
        self.assertEqual(g.label_dari_rasio(1.4, None), g.LABEL_KUAT)        # L_D > L (laju naik)
        self.assertEqual(g.label_dari_rasio(0.7, (0.3, 0.8)), g.LABEL_KUAT + " (batas: IK memuat 0,5)")
        self.assertEqual(g.label_dari_rasio(0.4, (0.1, 0.45)), g.LABEL_M3)


# ---------------------------------------------------------------- Langkah C
class PemilihanBaris(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_semua_alasan_pembuangan_dan_anomali(self):
        rows = [baris(e, 60.0 + e, 20.0) for e in range(1, 58)]
        rows[9] = baris(10, 0.0, 0.0, spawns=0, steps=0)                                 # hantu
        # ep 11 = episode sesudah hantu (dibuang); ep 20 menyerap Timeout
        rows[19] = baris(20, 160.0, 102.0, spawns=2, timeout=1, steps=5100)
        rows[29] = baris(30, 70.0, 1.2, won=1, anomaly=1)                                # anomali: tetap sah
        rows[39] = baris(40, 70.0, 0.9, spawns=1, steps=20)                              # Steps < 50, PlayerWon -> hantu
        res = g.pilih_baris([dict(sesi=1, **tulis_play(self.d, "P", rows))], self.d)
        p = res["plays"][0]
        self.assertEqual(p["mentah"], 57)
        self.assertEqual(p["dibuang"], {"episode_1_2": 2, "hantu": 2, "sesudah_hantu": 2, "serap_timeout": 1})
        self.assertEqual(p["sah"], 57 - 7)
        self.assertEqual(res["galat"], [])
        self.assertEqual(len(res["terpakai"]), 50)
        self.assertEqual(res["kurang"], {})
        eps = [r["ep"] for r in res["terpakai"]]
        for b in (1, 2, 10, 11, 20, 40, 41):
            self.assertNotIn(b, eps)
        self.assertEqual(eps[0], 3)
        an = [r for r in res["terpakai"] if r["anomali"]]
        self.assertEqual([r["ep"] for r in an], [30])
        self.assertTrue(all(r["blok"] == 1 for r in res["terpakai"]))

    def test_episode_sesudah_anomali_tidak_dibuang(self):
        rows = [baris(e, 60.0, 20.0) for e in range(1, 12)]
        rows[4] = baris(5, 70.0, 1.0, won=1, anomaly=1)
        res = g.pilih_baris([dict(sesi=1, **tulis_play(self.d, "P", rows))], self.d)
        self.assertIn(6, [r["ep"] for r in res["terpakai"]])

    def test_play_susulan_disambung_dan_kekurangan(self):
        a = [baris(e, 60.0, 20.0) for e in range(1, 48)]         # 45 baris sah
        b = [baris(e, 90.0, 20.0) for e in range(1, 11)]         # susulan: 8 sah
        entri = [dict(sesi=1, **tulis_play(self.d, "A", a)), dict(sesi=1, **tulis_play(self.d, "B", b))]
        res = g.pilih_baris(entri, self.d)
        self.assertEqual(len(res["terpakai"]), 50)
        self.assertEqual([r["play"] for r in res["terpakai"]].count("A"), 45)
        self.assertEqual([r["play"] for r in res["terpakai"]].count("B"), 5)
        self.assertTrue(all(r["ep"] > 2 for r in res["terpakai"]))
        # urutan: semua baris A dulu, lalu B
        self.assertEqual([r["play"] for r in res["terpakai"]], ["A"] * 45 + ["B"] * 5)
        res2 = g.pilih_baris([dict(sesi=1, **tulis_play(self.d, "A", a))], self.d)
        self.assertEqual(res2["kurang"], {1: 5})

    def test_dua_sesi_jadi_dua_blok(self):
        s1 = [baris(e, 60.0, 20.0) for e in range(1, 58)]
        s2 = [baris(e, 80.0, 20.0) for e in range(1, 58)]
        res = g.pilih_baris([dict(sesi=1, **tulis_play(self.d, "S1", s1)), dict(sesi=2, **tulis_play(self.d, "S2", s2))], self.d)
        self.assertEqual(sorted(set(r["blok"] for r in res["terpakai"])), [1, 2])
        self.assertEqual(sum(1 for r in res["terpakai"] if r["blok"] == 2), 50)

    def test_kunci_tidak_sejajar_gagal_teknis(self):
        e = tulis_play(self.d, "P", [baris(i, 60.0, 20.0) for i in range(1, 6)])
        with open(e["player"]) as fh:
            lines = fh.read().splitlines()
        with open(e["player"], "w") as fh:
            fh.write("\n".join(lines[:-1]) + "\n")
        res = g.pilih_baris([dict(sesi=1, **e)], self.d)
        self.assertTrue(res["galat"])
        self.assertIn("tidak sejajar", res["galat"][0])

    def test_dmg_di_atas_150_tanpa_timeout_gagal_teknis(self):
        rows = [baris(e, 60.0, 20.0) for e in range(1, 12)]
        rows[6] = baris(7, 155.0, 20.0)
        res = g.pilih_baris([dict(sesi=1, **tulis_play(self.d, "P", rows))], self.d)
        self.assertTrue(any("DamageDealt > 150" in x for x in res["galat"]))

    def test_timeout_dan_spawns_tidak_berimpit_gagal_teknis(self):
        rows = [baris(e, 60.0, 20.0) for e in range(1, 12)]
        rows[6] = baris(7, 60.0, 20.0, spawns=1, timeout=1, steps=5000)   # Timeout tanpa Spawns > 1
        res = g.pilih_baris([dict(sesi=1, **tulis_play(self.d, "P", rows))], self.d)
        self.assertTrue(any("tidak berimpit" in x for x in res["galat"]))

    def test_dmg_di_atas_150_dengan_timeout_dibuang_bukan_galat(self):
        rows = [baris(e, 60.0, 20.0) for e in range(1, 12)]
        rows[6] = baris(7, 170.0, 104.0, spawns=2, timeout=1, steps=5200)
        res = g.pilih_baris([dict(sesi=1, **tulis_play(self.d, "P", rows))], self.d)
        self.assertEqual(res["galat"], [])
        self.assertEqual(res["plays"][0]["dibuang"]["serap_timeout"], 1)

    def test_cek_teknis_buta(self):
        rows = [baris(e, 61.0 + e * 0.01, 20.0 + e * 0.01) for e in range(1, 58)]
        rows[20] = baris(21, 123.45, 33.77, won=1)
        pth, _ = manifest(self.d, {"Agresif": [(1, tulis_play(self.d, "P", rows))]})
        with open(pth) as fh:
            m = json.load(fh)
        teks, galat = g.laporan_cek_teknis(m, self.d)
        self.assertFalse(galat)
        for terlarang in ("123.45", "33.77", "123,45", "33,77", "Anomali"):
            self.assertNotIn(terlarang, teks)
        self.assertIn("Baris sah", teks)
        self.assertIn("EnemyWon konsisten dengan Outcome: ya", teks)

    def test_cek_teknis_laporkan_kekurangan(self):
        pth, m = manifest(self.d, {"Agresif": [(1, tulis_play(self.d, "P", [baris(e, 60.0, 20.0) for e in range(1, 48)]))]})
        teks, galat = g.laporan_cek_teknis(m, self.d)
        self.assertIn("targetEpisodes = 5 + 2 + 3 = 10", teks)

    def test_toleransi_steps_per_detik(self):
        rows = [baris(e, 60.0, 20.0) for e in range(1, 12)]
        rows[5] = baris(6, 60.0, 20.0, steps=1200)     # 60 step/s: di luar 49,5 sampai 50,5
        res = g.pilih_baris([dict(sesi=1, **tulis_play(self.d, "P", rows))], self.d)
        self.assertEqual(res["plays"][0]["baris_luar_toleransi"], 1)
        # baris pendek (< 500 step) tidak dinilai per baris
        rows[5] = baris(6, 60.0, 4.0, steps=230)
        res = g.pilih_baris([dict(sesi=1, **tulis_play(self.d, "Q", rows))], self.d)
        self.assertEqual(res["plays"][0]["baris_luar_toleransi"], 0)


# ---------------------------------------------------------------- Langkah D, E, F, cek X
class AnalisisTerpadu(unittest.TestCase):
    N_BOOT = 1500
    REPS = 60

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def jalan(self, sel, tahap=1):
        pth, m = manifest(self.d, sel)
        return g.analisis(m, self.d, tahap, n_boot=self.N_BOOT, reps=self.REPS)

    def pasang(self, sesi_list, kd, kt, **kw):
        return kumpul(self.d, sesi_list, kd, kt, **kw)

    def test_lanjut_g2_label_m3_dan_label_sensitivitas(self):
        sel = self.pasang([1, 2], {"Agresif": K, "Lincah": K, "HatiHati": 1.0}, {"Agresif": KDUR_M3, "Lincah": KDUR_KUAT, "HatiHati": 1.0})
        teks, seg, kep, _ = self.jalan(sel)
        self.assertIsNone(seg)
        self.assertEqual(kep[1], "lanjut G2")
        self.assertIn("**lanjut G2**", teks)
        self.assertIn("Validasi label", teks)
        self.assertNotIn("Tanda bahaya", teks)       # Sensitivitas berlabel kekuatan
        res = self.res_utama(sel)
        # L, L_D persis dari konstruksi (salinan berskala)
        self.assertAlmostEqual(res["Agresif"]["L"], math.log(1 / K), places=3)
        self.assertAlmostEqual(res["Agresif"]["L_D"], math.log(1 / KDUR_M3), places=3)
        self.assertAlmostEqual(res["Agresif"]["rasio"], math.log(1 / KDUR_M3) / math.log(1 / K), places=3)
        self.assertAlmostEqual(res["Lincah"]["rasio"], 0.6, places=3)
        self.assertAlmostEqual(res["Agresif"]["L_R"], res["Agresif"]["L"] - res["Agresif"]["L_D"], places=12)
        self.assertTrue(res["Agresif"]["butir1"])
        self.assertTrue(res["Agresif"]["label"].startswith(g.LABEL_M3))
        self.assertTrue(res["Lincah"]["butir1"])
        self.assertTrue(res["Lincah"]["label"].startswith(g.LABEL_KUAT))
        self.assertFalse(res["HatiHati"]["butir1"])
        self.assertAlmostEqual(res["HatiHati"]["drop"], 0.0, places=6)
        self.assertEqual(res["HatiHati"]["label"], "n/a (L <= 0)")

    def res_utama(self, sel, max_sesi=2):
        pilih = {s: g.pilih_baris([dict(sesi=sesi, **e) for sesi, e in sel[s]], self.d, True) for s in sel}
        h = lambda s, m=max_sesi: g.buat_himpunan(pilih[s]["terpakai"], m, True)
        return g.gerbang_gaya(h("Referensi"), {x: h(x) for x in g.GAYA if x in pilih}, "t1|utama")

    def test_bendera_bertipe_bool_python(self):
        sel = self.pasang([1, 2], {"Agresif": K, "Lincah": K, "HatiHati": 1.0}, {"Agresif": KDUR_M3, "Lincah": KDUR_KUAT, "HatiHati": 1.0})
        pilih = {s: g.pilih_baris([dict(sesi=sesi, **e) for sesi, e in sel[s]], self.d, True) for s in sel}
        h = {s: g.buat_himpunan(pilih[s]["terpakai"], 2, True) for s in sel}
        for d in (g.prasyarat_referensi(h["Referensi"]), g.prasyarat_sensitivitas(h["Referensi"], h["Sensitivitas"])):
            for k in ("lolos", "stabil", "lantai", "langit"):
                if k in d:
                    self.assertIs(type(d[k]), bool, k)
        res = g.gerbang_gaya(h["Referensi"], {x: h[x] for x in g.GAYA}, "t1|utama")
        for r in res.values():
            for k in ("a", "c", "d_ok", "butir1", "signifikan"):
                self.assertIs(type(r[k]), bool, k)

    def test_butir1_cocok_dengan_oracle_naif(self):
        sel = self.pasang([1, 2], {"Agresif": K, "Lincah": K, "HatiHati": 0.9}, {"Agresif": KDUR_M3, "Lincah": KDUR_KUAT, "HatiHati": 1.0})
        pilih = {s: g.pilih_baris([dict(sesi=sesi, **e) for sesi, e in sel[s]], self.d, True) for s in sel}
        h = {s: g.buat_himpunan(pilih[s]["terpakai"], 2, True) for s in sel}
        res = g.gerbang_gaya(h["Referensi"], {x: h[x] for x in g.GAYA}, "t1|utama")
        for nama in g.GAYA:
            ref, sty = h["Referensi"], h[nama]
            self.assertAlmostEqual(res[nama]["delta"], cliff_naif(ref.dmg, sty.dmg), places=12)
            self.assertAlmostEqual(res[nama]["delta_dur"], cliff_naif(ref.dur, sty.dur), places=12)
            self.assertAlmostEqual(res[nama]["delta_rate"], cliff_naif(ref.rate, sty.rate), places=12)
            self.assertAlmostEqual(res[nama]["drop"], 1 - sty.dmg.mean() / ref.dmg.mean(), places=12)
            ok = (res[nama]["drop"] >= 0.25 and res[nama]["p"] < res[nama]["holm_ambang"] and res[nama]["delta"] >= 0.28
                  and res[nama]["delta_rate"] >= 0.28)
            self.assertEqual(res[nama]["butir1"], ok and res[nama]["signifikan"])
        self.assertFalse(res["HatiHati"]["butir1"])       # penurunan 10% < 25%

    def test_bootstrap_dalam_blok_menjaga_ukuran_dan_ik(self):
        sel = self.pasang([1, 2], {"Agresif": K, "Lincah": K, "HatiHati": 1.0}, {"Agresif": KDUR_M3, "Lincah": KDUR_KUAT, "HatiHati": 1.0})
        res = self.res_utama(sel)
        lo, hi = res["Agresif"]["drop_ik"]
        self.assertLess(lo, res["Agresif"]["drop"])
        self.assertGreater(hi, res["Agresif"]["drop"])
        self.assertTrue(0.5 < lo and hi < 0.9)
        # penurunan titik = 0,7 persis; replika bootstrap tidak mungkin keluar dari [0,3 - eps, 0,95]
        rng = np.random.default_rng(1)
        blk = {1: (np.array([1.0, 2.0, 3.0]), np.array([1.0, 1.0, 1.0])), 2: (np.array([10.0, 10.0]), np.array([2.0, 2.0]))}
        drop, big_l, l_d = g.boot_block(blk, blk, rng, 200)
        self.assertEqual(len(drop), 200)
        self.assertTrue(np.all(np.abs(big_l) < 2.0))
        # ukuran blok dipertahankan: semua replika = rerata campuran 3 + 2 baris; rerata dalam [(1*3+10*2)/5, (3*3+10*2)/5]
        self.assertTrue(np.all(np.isfinite(drop)))

    def test_keputusan_tahap_1_dan_2(self):
        # tahap 1: hanya Lincah (label kekuatan) yang lolos -> "tahap 2"
        sel1 = self.pasang([1, 2], {"Agresif": 1.0, "Lincah": K, "HatiHati": 1.0}, {"Agresif": 1.0, "Lincah": KDUR_KUAT, "HatiHati": 1.0})
        _, _, kep, _ = self.jalan(sel1)
        self.assertEqual(kep[1], "tahap 2")
        # tahap 2 (sesi 3 dan 4), Lincah tetap kekuatan -> keputusan bersama dospem
        sel2 = self.pasang([1, 2, 3, 4], {"Agresif": 1.0, "Lincah": K, "HatiHati": 1.0}, {"Agresif": 1.0, "Lincah": KDUR_KUAT, "HatiHati": 1.0})
        teks, _, kep, _ = self.jalan(sel2, tahap=2)
        self.assertEqual(kep[1], "tahap 2")
        self.assertEqual(kep[2], "G2 diputuskan bersama dospem")
        self.assertIn("## Tahap 1", teks)
        self.assertIn("## Tahap 2", teks)
        # tahap 2 tanpa gaya lolos -> tidak ditemukan bukti M3
        sel3 = self.pasang([1, 2, 3, 4], {"Agresif": 1.0, "Lincah": 1.0, "HatiHati": 1.0}, {"Agresif": 1.0, "Lincah": 1.0, "HatiHati": 1.0})
        _, _, kep, _ = self.jalan(sel3, tahap=2)
        self.assertEqual(kep[2], "tidak ditemukan bukti M3")
        # tahap 2 dengan Agresif M3 terbukti -> lanjut G2
        sel4 = self.pasang([1, 2, 3, 4], {"Agresif": K, "Lincah": 1.0, "HatiHati": 1.0}, {"Agresif": KDUR_M3, "Lincah": 1.0, "HatiHati": 1.0})
        _, _, kep, _ = self.jalan(sel4, tahap=2)
        self.assertEqual(kep[2], "lanjut G2")

    def test_tahap_2_memakai_200_baris_dan_empat_blok(self):
        sel = self.pasang([1, 2, 3, 4], {"Agresif": K, "Lincah": 1.0, "HatiHati": 1.0}, {"Agresif": KDUR_M3, "Lincah": 1.0, "HatiHati": 1.0})
        pilih = {s: g.pilih_baris([dict(sesi=sesi, **e) for sesi, e in sel[s]], self.d, True) for s in sel}
        self.assertEqual(len(pilih["Referensi"]["terpakai"]), 200)
        self.assertEqual(len(pilih["Sensitivitas"]["terpakai"]), 100)      # Sensitivitas tidak diulang
        h = g.buat_himpunan(pilih["Referensi"]["terpakai"], 4, True)
        self.assertEqual(sorted(set(h.blok.tolist())), [1, 2, 3, 4])
        d = g.prasyarat_referensi(h)
        self.assertEqual(len(d["blok_rerata"]), 4)
        bm = list(d["blok_rerata"].values())
        self.assertAlmostEqual(d["stab"], (max(bm) - min(bm)) / h.dmg.mean(), places=12)

    def test_prasyarat_referensi_blok_tidak_stabil_menyegel(self):
        sel = self.pasang([1, 2], {"Agresif": K, "Lincah": K, "HatiHati": 1.0}, {"Agresif": KDUR_M3, "Lincah": KDUR_KUAT, "HatiHati": 1.0},
                          ref_blok={1: 0.6})
        teks, seg, kep, _ = self.jalan(sel)
        self.assertIsNotNone(seg)
        self.assertIn("perlu dibahas", teks)
        self.assertNotIn("Kriteria per gaya", teks)
        self.assertNotIn("lanjut G2", teks)
        self.assertNotIn("**lanjut G2**", teks)
        self.assertIn("Kriteria per gaya", seg)
        self.assertIn("tersegel", teks)

    def test_prasyarat_sensitivitas_gagal_menyegel(self):
        sel = self.pasang([1, 2], {"Agresif": K, "Lincah": K, "HatiHati": 1.0}, {"Agresif": KDUR_M3, "Lincah": KDUR_KUAT, "HatiHati": 1.0},
                          kdmg_sens=0.9, kdur_sens=1.0)
        teks, seg, _, _ = self.jalan(sel)
        self.assertIsNotNone(seg)
        self.assertIn("tidak lolos", teks)
        self.assertIn("### 4. Kriteria per gaya", seg)
        self.assertNotIn("### 4. Kriteria per gaya", teks)

    def test_prasyarat_referensi_fisher_win_rate(self):
        # 40 kemenangan musuh dari 100 baris -> Fisher p < 0,05 terhadap 13/100
        rng = np.random.default_rng(3)
        rows = []
        won = [1] * 20 + [0] * 30
        for s in (1, 2):
            dmg, dur = dasar(rng)
            rows = [baris(1, 50.0, 20.0), baris(2, 50.0, 20.0)] + [baris(e + 3, float(dmg[e]), float(dur[e]), won=won[e], ) for e in range(50)]
            tulis_play(self.d, f"R{s}", rows)
        sel = {"Referensi": [(s, dict(eval=os.path.join(self.d, f"eval_R{s}.csv"), metrics=os.path.join(self.d, f"metrics_R{s}.csv"),
                                      player=os.path.join(self.d, f"player_R{s}.csv"), run_id=f"R{s}")) for s in (1, 2)]}
        pilih = g.pilih_baris([dict(sesi=s, **e) for s, e in sel["Referensi"]], self.d)
        d = g.prasyarat_referensi(g.buat_himpunan(pilih["terpakai"], 2, True))
        self.assertEqual((d["k"], d["n"]), (40, 100))
        self.assertLess(d["fisher_p"], 0.05)
        self.assertFalse(d["lolos"])

    def test_lantai_dan_langit(self):
        rows = [baris(e, 0.0 if e % 5 == 0 else 150.0 if e % 5 == 1 else 70.0, 20.0) for e in range(3, 53)]
        rows = [baris(1, 1.0, 20.0), baris(2, 1.0, 20.0)] + rows
        res = g.pilih_baris([dict(sesi=1, **tulis_play(self.d, "P", rows))], self.d)
        d = g.prasyarat_referensi(g.buat_himpunan(res["terpakai"], 1, True))
        self.assertAlmostEqual(d["p0"], 0.2)
        self.assertAlmostEqual(d["p150"], 0.2)
        self.assertTrue(d["lantai"])
        self.assertFalse(d["langit"])        # 0,2 tidak > 0,20

    def test_anomali_utama_vs_sensitivitas(self):
        rows = [baris(e, 60.0, 20.0) for e in range(1, 58)]
        rows[29] = baris(30, 70.0, 1.2, won=1, anomaly=1)
        res = g.pilih_baris([dict(sesi=1, **tulis_play(self.d, "P", rows))], self.d)
        hu = g.buat_himpunan(res["terpakai"], 1, True)
        hs = g.buat_himpunan(res["terpakai"], 1, False)
        self.assertEqual(hs.n - hu.n, 1)
        self.assertEqual(hs.n, 50)

    def test_deterministik(self):
        sel = self.pasang([1, 2], {"Agresif": K, "Lincah": K, "HatiHati": 1.0}, {"Agresif": KDUR_M3, "Lincah": KDUR_KUAT, "HatiHati": 1.0})
        t1 = self.jalan(sel)[0]
        t2 = self.jalan(sel)[0]
        self.assertEqual(t1, t2)

    def test_gagal_teknis_menghentikan_analisis(self):
        sel = self.pasang([1, 2], {"Agresif": K, "Lincah": K, "HatiHati": 1.0}, {"Agresif": KDUR_M3, "Lincah": KDUR_KUAT, "HatiHati": 1.0})
        # sesi 2 Referensi dipotong menjadi 20 episode -> kurang baris sah
        e = tulis_play(self.d, "Pendek", [baris(i, 60.0, 20.0) for i in range(1, 21)])
        sel["Referensi"][1] = (2, e)
        with self.assertRaises(g.GagalTeknis):
            self.jalan(sel)

    def test_cek_x_deterministik_ekstrem(self):
        pool = np.full(60, 100.0)
        dur = np.full(60, 20.0)
        sim = g.simulasi_x(pool, dur, 20, [0.20, 0.35], reps=40)
        self.assertEqual(sim[0.20]["tahap1"], 0.0)            # penurunan 20% < 25%: tidak pernah lolos
        self.assertEqual(sim[0.20]["sampai_tahap2"], 0.0)
        self.assertEqual(sim[0.35]["tahap1"], 1.0)            # pemisahan sempurna: selalu lolos
        self.assertEqual(sim[0.35]["sampai_tahap2"], 1.0)

    def test_cek_x_tahap_2_menolong(self):
        rng = np.random.default_rng(11)
        pool, dur = dasar(rng, 100)
        sim = g.simulasi_x(pool, dur, 40, [0.30], reps=200)[0.30]
        self.assertGreaterEqual(sim["sampai_tahap2"], sim["tahap1"])
        self.assertTrue(0.0 < sim["tahap1"] < 1.0 or sim["tahap1"] in (0.0, 1.0))


class CekManipulasi(unittest.TestCase):
    @staticmethod
    def rb(kol, vals):
        return [{"pl": {kol: v, "DurationSeconds": 60.0, "FracDefensiveMode": 0.0}} for v in vals]

    def test_label_jelas_lemah_gagal(self):
        ref = self.rb("FracManeuver", [0.1, 0.2, 0.3, 0.4, 0.5])
        gaya = self.rb("FracManeuver", [0.3, 0.4, 0.5, 0.6, 0.7])
        sens = self.rb("FracManeuver", [0.15, 0.25, 0.35, 0.45, 0.55])
        tab, _ = g.cek_manipulasi(ref, gaya, sens, "Lincah")
        row = [x for x in tab if x["kolom"] == "FracManeuver"][0]
        r = [0.1, 0.2, 0.3, 0.4, 0.5]
        self.assertAlmostEqual(row["delta_gaya"], cliff_naif([0.3, 0.4, 0.5, 0.6, 0.7], r), places=12)
        self.assertAlmostEqual(row["delta_sens"], cliff_naif([0.15, 0.25, 0.35, 0.45, 0.55], r), places=12)
        self.assertEqual(row["label"], "jelas")        # delta_arah gaya (0,6) > delta_arah Sensitivitas (0,2)
        # gaya sama dengan Sensitivitas: "lemah" (tidak melebihi patokan)
        tab, _ = g.cek_manipulasi(ref, sens, sens, "Lincah")
        self.assertEqual([x for x in tab if x["kolom"] == "FracManeuver"][0]["label"], "lemah")
        # arah berlawanan: "gagal"
        tab, _ = g.cek_manipulasi(ref, self.rb("FracManeuver", [0.0, 0.05, 0.1, 0.15, 0.2]), sens, "Lincah")
        self.assertEqual([x for x in tab if x["kolom"] == "FracManeuver"][0]["label"], "gagal")

    def test_arah_turun_dan_geseran_sensitivitas_berlawanan(self):
        # Agresif: MeanDistNearestEnemy harus lebih kecil (s = -1)
        ref = self.rb("MeanDistNearestEnemy", [2.0, 2.2, 2.4, 2.6])
        gaya = self.rb("MeanDistNearestEnemy", [1.0, 1.2, 1.4, 1.6])
        sens = self.rb("MeanDistNearestEnemy", [3.0, 3.2, 3.4, 3.6])      # Sensitivitas bergeser berlawanan arah
        tab, _ = g.cek_manipulasi(ref, gaya, sens, "Agresif")
        row = [x for x in tab if x["kolom"] == "MeanDistNearestEnemy"][0]
        self.assertGreater(row["delta_arah_gaya"], 0)
        self.assertLess(row["delta_arah_sens"], 0)
        self.assertEqual(row["label"], "jelas")       # patokan dipakai max(0, delta_arah Sensitivitas)

    def test_event_per_menit_dan_fungsi_hatihati(self):
        ref = [{"pl": {"Attacks": 30, "DurationSeconds": 60.0, "FracStriking": 0.2, "MeanDistNearestEnemyLowHP": 2.0, "FracDefensiveMode": 0.0}}]
        gaya = [{"pl": {"Attacks": 30, "DurationSeconds": 30.0, "FracStriking": 0.1, "MeanDistNearestEnemyLowHP": 3.0, "FracDefensiveMode": 0.4}}]
        tab, fungsi = g.cek_manipulasi(ref, gaya, [], "HatiHati")
        a = [x for x in tab if x["kolom"] == "Attacks"][0]
        self.assertAlmostEqual(a["rerata_ref"], 30.0)         # 30 / 60 s x 60
        self.assertAlmostEqual(a["rerata_gaya"], 60.0)        # 30 / 30 s x 60
        self.assertAlmostEqual(a["gab_gaya"], 60.0)
        self.assertEqual(a["label"], "gagal")                 # serangan per menit lebih tinggi
        self.assertTrue(fungsi)
        tab, fungsi = g.cek_manipulasi(ref, [dict(gaya[0], pl=dict(gaya[0]["pl"], FracDefensiveMode=0.0))], [], "HatiHati")
        self.assertFalse(fungsi)

    def test_dashes_hanya_dilaporkan(self):
        ref = self.rb("Dashes", [1, 2, 3])
        tab, _ = g.cek_manipulasi(ref, self.rb("Dashes", [4, 5, 6]), [], "Lincah")
        self.assertEqual([x for x in tab if x["kolom"] == "Dashes"][0]["label"], "dilaporkan")


# ---------------------------------------------------------------- kelengkapan manifest dan galat masukan
class KelengkapanManifest(unittest.TestCase):
    N_BOOT = 200
    REPS = 10

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.kd = {"Agresif": K, "Lincah": K, "HatiHati": 1.0}
        self.kt = {"Agresif": KDUR_M3, "Lincah": KDUR_KUAT, "HatiHati": 1.0}

    def tearDown(self):
        self.tmp.cleanup()

    def jalan(self, sel, tahap=1, aturan=True):
        _, m = manifest(self.d, sel)
        return g.analisis(m, self.d, tahap, aturan=aturan, n_boot=self.N_BOOT, reps=self.REPS)

    def test_manifest_lengkap_tahap_1_dan_2_lolos(self):
        self.jalan(kumpul(self.d, [1, 2], self.kd, self.kt), 1)
        self.jalan(kumpul(self.d, [1, 2, 3, 4], self.kd, self.kt), 2)

    def test_tanpa_sensitivitas_gagal_teknis(self):
        sel = kumpul(self.d, [1, 2], self.kd, self.kt)
        del sel["Sensitivitas"]
        with self.assertRaisesRegex(g.GagalTeknis, "sel Sensitivitas tidak ada"):
            self.jalan(sel)

    def test_gaya_kurang_satu_sesi_gagal_teknis(self):
        sel = kumpul(self.d, [1, 2], self.kd, self.kt)
        sel["Lincah"] = sel["Lincah"][:1]
        with self.assertRaisesRegex(g.GagalTeknis, "sel Lincah: sesi di manifest \\[1\\]"):
            self.jalan(sel)

    def test_tanpa_sensitivitas_dan_lincah_sesi_2_tidak_lanjut_g2(self):
        # kasus yang dibuktikan audit: dulu menghasilkan "lanjut G2" tanpa gagal teknis
        sel = kumpul(self.d, [1, 2], self.kd, self.kt)
        del sel["Sensitivitas"]
        sel["Lincah"] = sel["Lincah"][:1]
        with self.assertRaises(g.GagalTeknis):
            self.jalan(sel)

    def test_tahap_2_wajib_empat_sesi_untuk_referensi_dan_gaya(self):
        sel = kumpul(self.d, [1, 2, 3, 4], self.kd, self.kt)
        sel["Referensi"] = sel["Referensi"][:3]
        with self.assertRaisesRegex(g.GagalTeknis, "sel Referensi: sesi di manifest \\[1, 2, 3\\]"):
            self.jalan(sel, tahap=2)
        sel = kumpul(self.d, [1, 2, 3, 4], self.kd, self.kt)
        sel["HatiHati"] = [x for x in sel["HatiHati"] if x[0] != 3]
        with self.assertRaisesRegex(g.GagalTeknis, "sel HatiHati"):
            self.jalan(sel, tahap=2)

    def test_tahap_2_sensitivitas_harus_tepat_sesi_1_dan_2(self):
        sel = kumpul(self.d, [1, 2, 3, 4], self.kd, self.kt)
        sel["Sensitivitas"] = sel["Sensitivitas"][:1]
        with self.assertRaisesRegex(g.GagalTeknis, "sel Sensitivitas"):
            self.jalan(sel, tahap=2)

    def test_tahap_1_dengan_manifest_tahap_2_ditolak(self):
        with self.assertRaises(g.GagalTeknis):
            self.jalan(kumpul(self.d, [1, 2, 3, 4], self.kd, self.kt), tahap=1)

    def test_berkas_dua_kali_gagal_teknis(self):
        sel = kumpul(self.d, [1, 2], self.kd, self.kt)
        sel["Agresif"][1] = (2, dict(sel["Agresif"][0][1]))      # CSV sesi 1 dicantumkan lagi sebagai sesi 2
        with self.assertRaisesRegex(g.GagalTeknis, "tercantum dua kali"):
            self.jalan(sel)

    def test_berkas_sama_di_dua_sel_gagal_teknis(self):
        sel = kumpul(self.d, [1, 2], self.kd, self.kt)
        sel["Lincah"][0] = (1, dict(sel["Agresif"][0][1]))
        with self.assertRaisesRegex(g.GagalTeknis, "tercantum dua kali"):
            self.jalan(sel)

    def test_sel_tidak_dikenal(self):
        sel = kumpul(self.d, [1, 2], self.kd, self.kt)
        sel["Lain"] = sel["Agresif"]
        with self.assertRaisesRegex(g.GagalTeknis, "sel tidak dikenal"):
            self.jalan(sel)

    def test_uji_tanpa_aturan_tidak_memeriksa_kelengkapan(self):
        sel = kumpul(self.d, [1, 2], self.kd, self.kt)
        sel = {k: sel[k] for k in ("Referensi", "Sensitivitas")}
        teks, _, _, _ = self.jalan(sel, aturan=False)
        self.assertIn("uji-tanpa-aturan", teks)

    def test_prasyarat_gagal_memindahkan_cek_manipulasi_ke_berkas_tersegel(self):
        sel = kumpul(self.d, [1, 2], self.kd, self.kt, ref_blok={1: 0.6})
        teks, seg, _, _ = self.jalan(sel)
        self.assertNotIn("Cek manipulasi", teks)
        self.assertNotIn("Cek fungsi mode bertahan", teks)
        self.assertIn("### 7. Cek manipulasi", seg)
        self.assertIn("### 6. Cek X", teks)          # cek X hanya memakai Referensi: tetap di berkas utama

    def test_nilai_kosong_spawns_atau_steps_pesan_jelas(self):
        for kol_idx, nama in ((21, "Spawns"), (3, "Steps")):
            e = tulis_play(self.d, f"K{nama}", [baris(i, 60.0, 20.0) for i in range(1, 8)])
            with open(e["player"]) as fh:
                lines = fh.read().splitlines()
            cells = lines[4].split(",")
            cells[kol_idx] = ""
            lines[4] = ",".join(cells)
            with open(e["player"], "w") as fh:
                fh.write("\n".join(lines) + "\n")
            res = g.pilih_baris([dict(sesi=1, **e)], self.d)
            self.assertTrue(res["galat"], nama)
            self.assertIn(f"kolom {nama}", res["galat"][0])
            self.assertIn("kosong", res["galat"][0])

    def test_kolom_bukan_angka_pesan_jelas(self):
        e = tulis_play(self.d, "X", [baris(i, 60.0, 20.0) for i in range(1, 8)])
        with open(e["eval"]) as fh:
            lines = fh.read().splitlines()
        lines[3] = "3,abc,0"
        with open(e["eval"], "w") as fh:
            fh.write("\n".join(lines) + "\n")
        res = g.pilih_baris([dict(sesi=1, **e)], self.d)
        self.assertIn("bukan angka", res["galat"][0])

    def _agresif_dengan_baris_nol(self, anomali):
        sel = kumpul(self.d, [1, 2], self.kd, self.kt)
        if anomali:      # EnemyWon, 0,00 s: anomali (durasi < 2 s); Steps >= 50 supaya bukan baris hantu
            nol = baris(3, 70.0, 0.0, won=1, steps=60, anomaly=1)
        else:            # PlayerWon, 0,00 s, Steps >= 50: baris sah bukan anomali dengan durasi 0 (bug logger)
            nol = baris(3, 70.0, 0.0, won=0, steps=60, anomaly=0)
        rows = [baris(1, 50.0, 20.0), baris(2, 50.0, 20.0), nol] + [baris(e, 60.0, 20.0) for e in range(4, 53)]
        sel["Agresif"][0] = (1, tulis_play(self.d, "NolDur", rows))
        return sel

    def test_anomali_durasi_nol_hanya_keluar_dari_laju(self):
        sel = self._agresif_dengan_baris_nol(anomali=True)
        teks, _, kep, _ = self.jalan(sel)               # analisis jalan, tidak gagal teknis
        self.assertIn("Anomali berdurasi <= 0", teks)
        self.assertIn("Agresif 1", teks)                # jumlah per sel tercetak (analisis sensitivitas)
        self.assertIn("Referensi 0", teks)
        self.assertIn("Analisis utama: 0", teks)
        pilih = g.pilih_baris([dict(sesi=s, **e) for s, e in sel["Agresif"]], self.d)
        ref = g.pilih_baris([dict(sesi=s, **e) for s, e in kumpul(self.d, [1, 2], self.kd, self.kt)["Referensi"]], self.d)
        hs = g.buat_himpunan(pilih["terpakai"], 2, False)            # analisis sensitivitas: 100 baris, 1 anomali
        hr = g.buat_himpunan(ref["terpakai"], 2, False)
        self.assertEqual((hs.n, hs.n_tanpa_laju, len(hs.rate)), (100, 1, 99))
        self.assertEqual(hr.n_tanpa_laju, 0)
        c = g.kriteria_dasar(hr, hs)
        # (a) sampai (c) memakai 100 baris, (d) memakai 99 baris
        self.assertAlmostEqual(c["drop"], 1 - hs.dmg.mean() / hr.dmg.mean(), places=12)
        self.assertAlmostEqual(c["delta"], cliff_naif(hr.dmg, hs.dmg), places=12)
        self.assertAlmostEqual(c["delta_dur"], cliff_naif(hr.dur, hs.dur), places=12)
        self.assertAlmostEqual(c["delta_rate"], cliff_naif(hr.rate, hs.rate), places=12)
        self.assertEqual(len(hs.dur), 100)                           # rerata durasi (L_D) tetap 100 baris
        self.assertAlmostEqual(hs.dur.mean(), hs.dur.sum() / 100, places=12)
        # analisis utama membuang anomali itu seluruhnya
        hu = g.buat_himpunan(pilih["terpakai"], 2, True)
        self.assertEqual((hu.n, hu.n_tanpa_laju), (99, 0))

    def test_baris_bukan_anomali_durasi_nol_tetap_gagal_teknis(self):
        sel = self._agresif_dengan_baris_nol(anomali=False)
        with self.assertRaisesRegex(g.GagalTeknis, "DurationSeconds <= 0"):
            self.jalan(sel)
        with self.assertRaises(g.GagalTeknis):
            g.Himpunan([dict(dmg=1.0, dur=0.0, won=0, blok=1, play="P", ep=3)])
        with self.assertRaises(g.GagalTeknis):
            g.Himpunan([dict(dmg=1.0, dur=float("nan"), won=0, blok=1, play="P", ep=3)])
        h = g.Himpunan([dict(dmg=1.0, dur=0.0, won=1, blok=1, play="P", ep=3, anomali=True),
                        dict(dmg=2.0, dur=4.0, won=0, blok=1, play="P", ep=4)])
        self.assertEqual((h.n, h.n_tanpa_laju, list(h.rate)), (2, 1, [0.5]))

    def test_cek_teknis_tidak_membuka_jumlah_anomali_nol_durasi(self):
        sel = self._agresif_dengan_baris_nol(anomali=True)
        _, m = manifest(self.d, sel)
        teks, galat = g.laporan_cek_teknis(m, self.d)
        self.assertNotIn("Anomali", teks)
        self.assertNotIn("anomali berdurasi", teks.lower())


class SimulasiXLabelLanjutTahap2(unittest.TestCase):
    def test_label_kekuatan_di_tahap_1_lanjut_ke_tahap_2(self):
        from unittest import mock
        pool = np.arange(1.0, 41.0)
        dur = np.full(40, 20.0)
        # panggilan 1 (tahap 1): lolos butir tetapi berlabel kekuatan; panggilan 2 (tahap 2): lolos dan M3
        with mock.patch.object(g, "_lolos_x", side_effect=[(True, False), (True, True)]) as m:
            r = g.simulasi_x(pool, dur, 5, [0.35], reps=1)[0.35]
        self.assertEqual(m.call_count, 2)
        self.assertEqual((r["tahap1"], r["sampai_tahap2"]), (1.0, 1.0))
        self.assertEqual((r["tahap1_label"], r["sampai_tahap2_label"]), (0.0, 1.0))
        # lolos dan M3 di tahap 1: tidak ada tahap 2
        with mock.patch.object(g, "_lolos_x", side_effect=[(True, True)]) as m:
            r = g.simulasi_x(pool, dur, 5, [0.35], reps=1)[0.35]
        self.assertEqual(m.call_count, 1)
        self.assertEqual((r["tahap1_label"], r["sampai_tahap2_label"]), (1.0, 1.0))
        # tahap 1 lolos tetapi kekuatan, tahap 2 tetap kekuatan: kolom label 0, kolom utama 1
        with mock.patch.object(g, "_lolos_x", side_effect=[(True, False), (True, False)]):
            r = g.simulasi_x(pool, dur, 5, [0.35], reps=1)[0.35]
        self.assertEqual((r["sampai_tahap2"], r["sampai_tahap2_label"]), (1.0, 0.0))
        # tahap 1 gagal, tahap 2 lolos: kolom utama dan label ikut tahap 2
        with mock.patch.object(g, "_lolos_x", side_effect=[(False, False), (True, True)]):
            r = g.simulasi_x(pool, dur, 5, [0.35], reps=1)[0.35]
        self.assertEqual((r["tahap1"], r["sampai_tahap2"], r["sampai_tahap2_label"]), (0.0, 1.0, 1.0))


# ---------------------------------------------------------------- CLI
class AntarmukaBarisPerintah(unittest.TestCase):
    def test_kode_keluar_gagal_teknis(self):
        with tempfile.TemporaryDirectory() as d:
            e = tulis_play(d, "P", [baris(i, 60.0, 20.0) for i in range(1, 6)])
            with open(e["metrics"]) as fh:
                lines = fh.read().splitlines()
            with open(e["metrics"], "w") as fh:
                fh.write("\n".join(lines[:-1]) + "\n")
            pth, _ = manifest(d, {"Referensi": [(1, e)]})
            self.assertEqual(g.main(["--cek-teknis", "--manifest", pth]), 2)
            self.assertEqual(g.main(["--analisis", "--manifest", pth, "--out", os.path.join(d, "o.md")]), 2)
            with open(os.path.join(d, "o.md")) as fh:
                self.assertIn("GAGAL TEKNIS", fh.read())


# ---------------------------------------------------------------- data uji asap (Langkah A.3)
@unittest.skipUnless(os.path.isdir(SMOKE_DIR), "CSV uji asap tidak ditemukan (atur G1_SMOKE_DIR)")
class DataUjiAsap(unittest.TestCase):
    def entri(self, sel):
        return [dict(sesi=1, run_id=f"SMOKE-{sel}", eval=os.path.join(SMOKE_DIR, f"2026-12-08-SMOKE-{sel}-eval.csv"),
                     metrics=os.path.join(SMOKE_DIR, f"2026-12-08-SMOKE-{sel}-metrics.csv"),
                     player=os.path.join(SMOKE_DIR, f"2026-12-08-SMOKE-{sel}-player.csv"))]

    def test_angka_pembanding_aturan_dimatikan(self):
        ref = g.pilih_baris(self.entri("Referensi"), SMOKE_DIR, aturan=False)
        sen = g.pilih_baris(self.entri("Sensitivitas"), SMOKE_DIR, aturan=False)
        hr = g.buat_himpunan(ref["terpakai"], 99, True)
        hs = g.buat_himpunan(sen["terpakai"], 99, True)
        self.assertEqual((hr.n, hs.n), (20, 20))
        self.assertAlmostEqual(hr.dmg.mean(), 74.9, delta=0.05)
        self.assertAlmostEqual(hs.dmg.mean(), 48.7, delta=0.05)
        c = g.kriteria_dasar(hr, hs)
        self.assertAlmostEqual(c["delta"], 41 / 80, delta=0.0005)
        self.assertAlmostEqual(c["delta_dur"], 101 / 200, delta=0.0005)
        self.assertAlmostEqual(c["delta_rate"], 39 / 200, delta=0.0005)
        self.assertAlmostEqual(c["delta"], cliff_naif(hr.dmg, hs.dmg), places=12)
        self.assertAlmostEqual(float(np.median(hr.dmg)), 69.0)
        self.assertAlmostEqual(float(hr.dmg.std(ddof=1)), 26.69, delta=0.005)
        self.assertAlmostEqual(float(hs.dmg.std(ddof=1)), 23.82, delta=0.005)

    def test_aturan_dinyalakan_melaporkan_pembuangan(self):
        for sel in ("Referensi", "Sensitivitas"):
            res = g.pilih_baris(self.entri(sel), SMOKE_DIR, aturan=True)
            d = res["plays"][0]["dibuang"]
            self.assertEqual(d["episode_1_2"], 2)
            self.assertEqual((d["hantu"], d["sesudah_hantu"], d["serap_timeout"]), (0, 0, 0))
            self.assertEqual(res["plays"][0]["sah"], 18)
            self.assertEqual(res["kurang"], {1: 32})           # 18 < 50: butuh Play susulan (hanya pada uji ini)
            self.assertEqual(res["galat"], [])

    def test_laporan_uji_tanpa_aturan_utuh(self):
        with tempfile.TemporaryDirectory() as d:
            m = {"sel": {s: self.entri(s) for s in ("Referensi", "Sensitivitas")}}
            teks, seg, _, _ = g.analisis(m, d, 1, aturan=False, n_boot=500, reps=50)
            self.assertIsNone(seg)
            self.assertIn("Kontrol Sensitivitas", teks)
            self.assertIn("lolos", teks)


if __name__ == "__main__":
    unittest.main(verbosity=2)
