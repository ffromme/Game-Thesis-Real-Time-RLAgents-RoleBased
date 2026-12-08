using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEngine;
using Unity.MLAgents;
using static System.FormattableString;

/// <summary>
/// Pencatat cek manipulasi gaya bot pemain: satu baris per episode di player_&lt;model&gt;_&lt;sel&gt;_&lt;timestamp&gt;.csv.
/// Kunci Episode sama dengan eval_*.csv dan metrics_*.csv karena memakai event RL_EvalEvents.OnEpisodeResult
/// yang sama (penghitung episode sendiri; pasang di scene bersama RL_EvalLogger sebelum Play).
/// Juga menulis log nilai efektif pemain ke Console satu kali per pemain baru (langkah 1 spek).
/// Berkas ini hanya untuk cek manipulasi dan proksi kekuatan bot, bukan untuk kriteria gerbang.
/// </summary>
public class RL_PlayerStyleLogger : MonoBehaviour
{
    [Tooltip("Ambang HP untuk SecondsLowHP/MeanDistNearestEnemyLowHP (sama dengan ambang mode bertahan HatiHati).")]
    [SerializeField] private float lowHpFraction = 0.8f;
    [Tooltip("Episode EnemyWon lebih pendek dari ini ditandai AnomalyFlag.")]
    [SerializeField] private float anomalySeconds = 2f;
    [Tooltip("Episode dengan langkah >= nilai ini ditandai TimeoutSuspect (MaxStep agen musuh di prefab = 5000).")]
    [SerializeField] private int timeoutStepsHint = 5000;

    private string playerCsvPath;
    private int episodeCount;
    private float episodeStartTime;
    private bool enemyInfoLogged;

    // Penghitung per episode
    private int steps, samples;
    private int attacks, enemyHits, dashes, targetSwitches, hitsTaken, hitsBlocked;
    private int stHunting, stStriking, stManeuver, stDashing;
    private int defSamples, invSamples, lowSamples;
    private double distSum, lowDistSum;
    private int distN, lowDistN;
    private int spawns;
    private bool playerReadySinceBoundary;

    private const string Header =
        "Episode,Outcome,DurationSeconds,Steps,Attacks,EnemyHits,Dashes,TargetSwitches," +
        "FracHunting,FracStriking,FracManeuver,FracDashing,MeanDistNearestEnemy," +
        "SecondsLowHP,MeanDistNearestEnemyLowHP,FracDefensiveMode," +
        "HitsTaken,HitsBlockedInvincible,FracInvincible,AnomalyFlag,AnomalyInstance,Spawns,TimeoutSuspect\n";

    private void OnEnable()
    {
        RL_EvalEvents.OnEpisodeResult += HandleEpisodeResult;
        RL_EvalEvents.OnPlayerStyleEvent += HandleStyleEvent;
        RL_EvalEvents.OnPlayerReady += HandlePlayerReady;
    }

    private void OnDisable()
    {
        RL_EvalEvents.OnEpisodeResult -= HandleEpisodeResult;
        RL_EvalEvents.OnPlayerStyleEvent -= HandleStyleEvent;
        RL_EvalEvents.OnPlayerReady -= HandlePlayerReady;
    }

    private void Start()
    {
        BeginEpisode();
    }

    private void FixedUpdate()
    {
        steps++;

        var p = RL_PlayerController.Instance;
        if (p == null || !p.IsAlive) return;

        samples++;

        switch (p.CurrentState)
        {
            case RL_PlayerController.CombatTacticState.Hunting: stHunting++; break;
            case RL_PlayerController.CombatTacticState.Striking: stStriking++; break;
            case RL_PlayerController.CombatTacticState.PostAttackManeuver: stManeuver++; break;
            case RL_PlayerController.CombatTacticState.EvasiveDashing: stDashing++; break;
        }

        if (p.IsDefensiveMode) defSamples++;
        if (p.IsInvincible) invSamples++;

        float nearest = NearestEnemyDistance(p);
        if (nearest >= 0f)
        {
            distSum += nearest;
            distN++;
        }

        if (p.CurrentHealth <= p.MaxHealth * lowHpFraction)
        {
            lowSamples++;
            if (nearest >= 0f)
            {
                lowDistSum += nearest;
                lowDistN++;
            }
        }
    }

    private static float NearestEnemyDistance(RL_PlayerController p)
    {
        float best = -1f;
        foreach (var e in p.FindNearbyEnemies(1000f))
        {
            if (e == null) continue;
            float d = Vector3.Distance(p.transform.position, e.position);
            if (best < 0f || d < best) best = d;
        }
        return best;
    }

    private void HandleStyleEvent(RL_EvalEvents.PlayerStyleEvent e)
    {
        switch (e)
        {
            case RL_EvalEvents.PlayerStyleEvent.Attack: attacks++; break;
            case RL_EvalEvents.PlayerStyleEvent.EnemyHit: enemyHits++; break;
            case RL_EvalEvents.PlayerStyleEvent.Dash: dashes++; break;
            case RL_EvalEvents.PlayerStyleEvent.TargetSwitch: targetSwitches++; break;
            case RL_EvalEvents.PlayerStyleEvent.HitTaken: hitsTaken++; break;
            case RL_EvalEvents.PlayerStyleEvent.HitBlockedInvincible: hitsBlocked++; break;
        }
    }

    // Langkah 1 spek: nilai efektif, dicatat sesudah semua Start() pemain baru (FixedUpdate pertama).
    private void HandlePlayerReady(RL_PlayerController p)
    {
        spawns++;
        playerReadySinceBoundary = true;

        string model = RL_EvalLogger.Instance != null ? RL_EvalLogger.Instance.RunLabel : "?";
        string cell = string.IsNullOrEmpty(RL_PlayerStyleSelector.CellLabel) ? "(tanpa sel)" : RL_PlayerStyleSelector.CellLabel;

        string curriculum = "tidak ada";
        var cur = p.GetComponent<RL_CurriculumPlayerController>();
        if (cur != null) curriculum = cur.GetCurrentStage().ToString();

        string academy = "Academy belum aktif";
        if (Academy.IsInitialized)
            academy = Invariant($"player_difficulty={Academy.Instance.EnvironmentParameters.GetWithDefault("player_difficulty", -1f)} (-1 = tidak diatur)");

        Debug.Log(Invariant($"[PlayerStyle] Pemain baru (episode logger #{episodeCount + 1}) | model={model} | sel={cell} | tahap kurikulum={curriculum} | {academy} | attackRange={p.AttackRange} | attackInterval={p.AttackInterval} | attackDamage={p.AttackDamage} | maxHealth={p.MaxHealth} | {p.DescribeStyle()}"));

        if (!enemyInfoLogged)
        {
            // Musuh di-spawn satu per satu sesudah pemain; tunggu sampai ketiganya ada.
            enemyInfoLogged = true;
            Invoke(nameof(LogEnemyInfo), 3f);
        }
    }

    private void LogEnemyInfo()
    {
        var sb = new StringBuilder("[PlayerStyle] Musuh di scene (efektif):");
        foreach (var a in FindObjectsByType<NormalEnemyAgent>(FindObjectsSortMode.None))
        {
            var c = a.GetComponent<RL_EnemyController>();
            string hp = (c != null && c.enemyData != null) ? c.enemyData.enemyHealth.ToString() : "?";
            string type = c != null ? c.enemyType.ToString() : "?";
            sb.Append(Invariant($"\n  - {a.name} | tipe={type} | HP={hp} | moveSpeed={a.moveSpeed} | MaxStep={a.MaxStep}"));
        }
        Debug.Log(sb.ToString());
    }

    private void HandleEpisodeResult(bool enemyWon)
    {
        episodeCount++;
        float duration = Time.time - episodeStartTime;

        double n = Math.Max(1, samples);
        bool anomaly = enemyWon && duration < anomalySeconds;
        string anomalyInstance = anomaly ? (playerReadySinceBoundary ? "new" : "old") : string.Empty;

        string meanDist = distN > 0 ? (distSum / distN).ToString("F2", System.Globalization.CultureInfo.InvariantCulture) : string.Empty;
        string meanDistLow = lowDistN > 0 ? (lowDistSum / lowDistN).ToString("F2", System.Globalization.CultureInfo.InvariantCulture) : string.Empty;
        float secondsLow = lowSamples * Time.fixedDeltaTime;

        string row = Invariant($"{episodeCount},{(enemyWon ? "EnemyWon" : "PlayerWon")},{duration:F2},{steps},{attacks},{enemyHits},{dashes},{targetSwitches},") +
                     Invariant($"{stHunting / n:F3},{stStriking / n:F3},{stManeuver / n:F3},{stDashing / n:F3},") +
                     meanDist + "," +
                     Invariant($"{secondsLow:F2},") + meanDistLow + "," +
                     Invariant($"{defSamples / n:F3},{hitsTaken},{hitsBlocked},{invSamples / n:F3},{(anomaly ? 1 : 0)},") +
                     anomalyInstance +
                     Invariant($",{spawns},{(steps >= timeoutStepsHint ? 1 : 0)}\n");

        EnsureFile();
        if (playerCsvPath != null) File.AppendAllText(playerCsvPath, row);

        BeginEpisode();
    }

    private void BeginEpisode()
    {
        episodeStartTime = Time.time;
        steps = samples = 0;
        attacks = enemyHits = dashes = targetSwitches = hitsTaken = hitsBlocked = 0;
        stHunting = stStriking = stManeuver = stDashing = 0;
        defSamples = invSamples = lowSamples = 0;
        distSum = lowDistSum = 0.0;
        distN = lowDistN = 0;
        spawns = 0;
        playerReadySinceBoundary = false;
    }

    // Berkas dibuat saat baris pertama ditulis, supaya nama (model, sel, timestamp) sudah final
    // dan sama dengan eval_*.csv.
    private void EnsureFile()
    {
        if (playerCsvPath != null) return;

        var ev = RL_EvalLogger.Instance;
        if (ev == null || string.IsNullOrEmpty(ev.EvalCsvPath))
        {
            Debug.LogWarning("[RL_PlayerStyleLogger] RL_EvalLogger tidak ada; player_*.csv tidak ditulis.");
            return;
        }

        string dir = Path.GetDirectoryName(ev.EvalCsvPath);
        playerCsvPath = Path.Combine(dir, $"player_{ev.FileStem}.csv");
        File.WriteAllText(playerCsvPath, Header);
        Debug.Log($"[RL_PlayerStyleLogger] Menulis cek manipulasi ke {playerCsvPath}");
    }
}
