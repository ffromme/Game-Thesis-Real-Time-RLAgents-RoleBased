using UnityEngine;

/// <summary>
/// Satu preset gaya bot pemain (satu berkas .asset per preset).
/// Nilai bawaan = preset "Referensi" (perilaku RL_PlayerController sebelum refaktor).
/// Preset baru (mis. held-out G2) cukup menduplikasi aset ini dan mengubah nilainya, tanpa mengubah kode.
/// Hanya parameter perilaku yang digeser; stat dan kemampuan pemain tidak ada di sini,
/// kecuali attackDamage (dipakai hanya oleh kontrol Sensitivitas).
/// </summary>
[CreateAssetMenu(fileName = "PlayerStyle_New", menuName = "RL/Player Style Preset")]
public class RL_PlayerStylePreset : ScriptableObject
{
    [Tooltip("Label sel yang masuk ke nama berkas keluaran (eval_/metrics_/player_), mis. Referensi.")]
    public string cellLabel = "Referensi";

    [Header("Stat (tetap, kecuali kontrol Sensitivitas)")]
    public float attackDamage = 30f;

    [Header("Perilaku: jarak dan combo")]
    public float stopDistance = 2.0f;
    public int maxComboHits = 2;
    public float maxTargetCommitDuration = 3.5f;

    [Header("Perilaku: sesudah serang")]
    [Range(0f, 1f)] public float postAttackManeuverChance = 0.60f;
    public float postAttackManeuverDuration = 0.8f;
    [Range(0f, 1f)] public float maneuverDashChance = 0.35f;

    [Header("Perilaku: dash")]
    [Range(0f, 1f)] public float reactiveDashChance = 0.4f;
    public bool crowdDashEnabled = true;
    public float crowdDashRadius = 3.2f;
    public int crowdDashMinEnemies = 2;

    [Header("Perilaku: gerak dan target")]
    public float weaveAmplitudeMultiplier = 1.0f;
    public float retargetCloserMargin = 1.0f;
    [Range(0f, 1f)] public float closestTargetChance = 0.75f;

    [Header("Mode bertahan (HatiHati)")]
    public bool defensiveModeEnabled = false;
    [Range(0f, 1f)] public float defensiveHpFraction = 0.8f;
    public float defensiveKeepDistance = 3.2f;
}
