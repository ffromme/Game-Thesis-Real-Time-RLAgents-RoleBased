using UnityEngine;

/// <summary>
/// Satu pengaturan di scene yang memilih preset gaya bot pemain (sel G1).
/// Pemain dibuat ulang tiap episode, jadi RL_PlayerController membaca preset aktif dari sini
/// di Awake instance barunya. Bila tidak ada selector di scene, pemain memakai nilai field-nya sendiri
/// (sama dengan preset Referensi) dan nama berkas keluaran tidak diberi label sel.
/// </summary>
[DefaultExecutionOrder(-1000)]
public class RL_PlayerStyleSelector : MonoBehaviour
{
    [Tooltip("Preset aktif untuk run ini. Ganti di sini, bukan di prefab RL_Player.")]
    [SerializeField] private RL_PlayerStylePreset activePreset;

    public static RL_PlayerStylePreset ActivePreset { get; private set; }

    /// <summary>Label sel untuk nama berkas; kosong bila tidak ada preset aktif.</summary>
    public static string CellLabel => ActivePreset != null ? ActivePreset.cellLabel : string.Empty;

    private void Awake()
    {
        ActivePreset = activePreset;
        if (activePreset == null)
            Debug.LogWarning("[RL_PlayerStyleSelector] Tidak ada preset aktif. Pemain memakai nilai bawaan prefab (Referensi).");
        else
            Debug.Log($"[RL_PlayerStyleSelector] Sel aktif: {activePreset.cellLabel} (aset '{activePreset.name}')");
    }

    private void OnDestroy()
    {
        if (ActivePreset == activePreset) ActivePreset = null;
    }
}
