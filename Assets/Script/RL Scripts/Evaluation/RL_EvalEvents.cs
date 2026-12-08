using System;

/// <summary>
/// Event bus statis untuk komunikasi antar komponen evaluasi.
/// Tidak perlu referensi langsung — agent/controller cukup memanggil static events ini.
/// </summary>
public static class RL_EvalEvents
{
    /// <summary>
    /// Dipanggil setiap kali enemy berhasil mengenai player.
    /// Parameter: damage amount (float)
    /// </summary>
    public static event Action<float> OnEnemyDealtDamage;

    /// <summary>
    /// Dipanggil saat episode berakhir.
    /// Parameter: true jika enemy menang (player mati), false jika enemy kalah (enemy mati)
    /// </summary>
    public static event Action<bool> OnEpisodeResult;

    /// <summary>Panggil dari RL_EnemyController saat serangan enemy mengenai player</summary>
    public static void RaiseEnemyDealtDamage(float damage)
        => OnEnemyDealtDamage?.Invoke(damage);

    /// <summary>Panggil dari NormalEnemyAgent saat episode berakhir</summary>
    public static void RaiseEpisodeResult(bool enemyWon)
        => OnEpisodeResult?.Invoke(enemyWon);

    // --- Pencatatan cek manipulasi gaya pemain (player_*.csv). Tidak mengubah event di atas. ---

    /// <summary>Jenis kejadian bot pemain yang dihitung per episode.</summary>
    public enum PlayerStyleEvent
    {
        Attack,               // serangan dimulai
        EnemyHit,             // pukulan yang benar-benar mengurangi HP musuh
        Dash,                 // dash (semua sebab)
        TargetSwitch,         // ganti target (dari target lama ke target lain)
        HitTaken,             // pukulan musuh yang mengurangi HP pemain
        HitBlockedInvincible  // DamagePlayer saat pemain hidup tetapi kebal
    }

    public static event Action<PlayerStyleEvent> OnPlayerStyleEvent;

    /// <summary>Dipanggil satu kali pada FixedUpdate pertama tiap instance pemain (sesudah semua Start).</summary>
    public static event Action<RL_PlayerController> OnPlayerReady;

    public static void RaisePlayerStyleEvent(PlayerStyleEvent e)
        => OnPlayerStyleEvent?.Invoke(e);

    public static void RaisePlayerReady(RL_PlayerController player)
        => OnPlayerReady?.Invoke(player);
}
