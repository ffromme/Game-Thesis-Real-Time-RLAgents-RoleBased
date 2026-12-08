using System.Collections;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UI;

/// <summary>
/// Natural Dynamic Combat Player Bot for RL Training.
/// 
/// Behaves like a real, unpredictable human player:
/// - Dynamic Multi-Targeting: Switches targets dynamically after 1-2 hits or randomly among active enemies.
/// - Tactical Post-Attack Maneuvers: Retreats, circle-strafes, or dashes away after striking instead of sticking to one NPC.
/// - Fluid Organic Footwork: Moves with dynamic weaving and curved approach vectors instead of rigid lines.
/// - Reactive Evasive Dash: Performs quick dash bursts to escape pressure or reposition.
/// - Anti-Clipping Spacing: Cleanly maintains personal space and never clips into NPCs.
/// 
/// Preserves 100% public interface compatibility with RL_EnemyController,
/// NormalEnemyAgents, and RL_TrainingPlayerSpawner.
/// </summary>
public class RL_PlayerController : MonoBehaviour
{
    public static RL_PlayerController Instance;
    public static event System.Action OnPlayerDestroyed;

    public enum CombatTacticState
    {
        Hunting,            // Approaching current target with dynamic footwork
        Striking,           // Delivering melee attack swing
        PostAttackManeuver, // Tactical disengage / retreat / strafe after attack
        EvasiveDashing      // Fast dash burst
    }

    [Header("Training Configuration")]
    [SerializeField] public bool isRL_TrainingTarget = false;
    [SerializeField] private bool enableDynamicMovement = true;

    [Header("Combat Settings")]
    [SerializeField] private float maxHealth = 150f;
    [SerializeField] private float attackInterval = 0.65f;
    [SerializeField] private float attackDamage = 30f;
    [SerializeField] private float attackRange = 3.0f;
    [SerializeField] private float stopDistance = 2.0f;
    [SerializeField] private float minPersonalSpace = 1.3f;
    [SerializeField] private float sensorDetectionRadius = 40f;
    [SerializeField] private float invincibilityDuration = 0.3f;

    [Header("Movement & Agility Settings")]
    [SerializeField] private float chaseSpeed = 5.2f;
    [SerializeField] private float retreatSpeed = 4.2f;
    [SerializeField] private float dashSpeed = 10.0f;
    [SerializeField] private float rotationSpeed = 18f;
    [SerializeField] private float dashDuration = 0.22f;
    [SerializeField] private float dashCooldown = 2.5f;

    [Header("Dynamic Multi-Targeting")]
    [Tooltip("Max hits on same target before forcing target switch (1-2 hits for fluid hit-and-run)")]
    [SerializeField] private int maxComboHits = 2;
    [SerializeField] private float postAttackManeuverDuration = 0.8f;
    [SerializeField] private float maxTargetCommitDuration = 3.5f;

    [Header("Style Parameters (bawaan = preset Referensi; diisi RL_PlayerStylePreset bila ada)")]
    [SerializeField] private float weaveAmplitudeMultiplier = 1.0f;
    [SerializeField] private float retargetCloserMargin = 1.0f;
    [SerializeField] private bool crowdDashEnabled = true;
    [SerializeField] private float crowdDashRadius = 3.2f;
    [SerializeField] private int crowdDashMinEnemies = 2;
    [SerializeField] private float postAttackManeuverChance = 0.60f;
    [SerializeField] private float maneuverDashChance = 0.35f;
    [SerializeField] private float closestTargetChance = 0.75f;
    [SerializeField] private float reactiveDashChance = 0.4f;

    [Header("Defensive Mode (hanya preset HatiHati)")]
    [SerializeField] private bool defensiveModeEnabled = false;
    [SerializeField] private float defensiveHpFraction = 0.8f;
    [SerializeField] private float defensiveKeepDistance = 3.2f;

    [Header("Obstacle & Wall Avoidance")]
    [SerializeField] private float wallDetectionRange = 2.0f;
    [SerializeField] private LayerMask obstacleLayers;

    [Header("UI Components")]
    [SerializeField] private Slider healthBarSlider;

    [Header("Animation & Effects")]
    [SerializeField] private Animator animator;
    [SerializeField] private ParticleSystem hurtParticle;
    [SerializeField] private ParticleSystem deathParticle;
    [SerializeField] private ParticleSystem dashParticle;

    public float CurrentHealth => currentHealth;
    public bool IsAlive => isAlive;
    public CombatTacticState CurrentState => currentState;

    // Akses baca untuk log nilai efektif dan pencatat player_*.csv
    public float MaxHealth => maxHealth;
    public float AttackRange => attackRange;
    public float AttackInterval => attackInterval;
    public float AttackDamage => attackDamage;
    public bool IsInvincible => isInvincible;
    public bool IsDefensiveMode => defensiveActive;
    public string DescribeStyle() =>
        $"stopDistance={stopDistance}, maxComboHits={maxComboHits}, manuverChance={postAttackManeuverChance}, " +
        $"manuverDur={postAttackManeuverDuration}, dashManuver={maneuverDashChance}, dashReaktif={reactiveDashChance}, " +
        $"dashKerumunan={(crowdDashEnabled ? "on" : "off")}({crowdDashRadius}m,>={crowdDashMinEnemies}), " +
        $"liuk x{weaveAmplitudeMultiplier}, retarget>{retargetCloserMargin}m, terdekat={closestTargetChance}, " +
        $"commit={maxTargetCommitDuration}s, bertahan={(defensiveModeEnabled ? $"HP<={defensiveHpFraction:P0}/{defensiveKeepDistance}m" : "off")}";

    // Runtime state
    private float currentHealth;
    private bool isInvincible = false;
    private bool isAlive = true;
    private bool attackEnabled = true;
    private float lastAttackTime = -10f;
    private float lastDashTime = -10f;
    private Vector3 initialPosition;
    private Collider[] colliders;
    private Rigidbody rb;
    private CharacterController characterController;
    private float initialAttackRange;

    // Dynamic targeting & maneuver state
    private CombatTacticState currentState = CombatTacticState.Hunting;
    private Transform currentTarget = null;
    private int currentComboHits = 0;
    private float targetAcquireTime = 0f;
    private float maneuverStartTime = 0f;
    private Vector3 currentManeuverVector = Vector3.zero;
    private float weaveSeed;
    private bool defensiveActive = false;
    private bool readyRaised = false;

    #region Unity Lifecycle
    private void Awake()
    {
        Instance = this;
        initialPosition = transform.position;
        colliders = GetComponentsInChildren<Collider>();
        animator = GetComponent<Animator>();
        rb = GetComponent<Rigidbody>();
        characterController = GetComponent<CharacterController>();
        initialAttackRange = attackRange;
        weaveSeed = Random.Range(0f, 100f);

        // Pemain dibuat ulang tiap episode: terapkan preset gaya aktif (bila ada) pada instance baru.
        ApplyStylePreset(RL_PlayerStyleSelector.ActivePreset);

        if (obstacleLayers == 0)
        {
            obstacleLayers = LayerMask.GetMask("Wall", "Obstacle", "Environment", "Gate");
        }

        ConfigurePhysicsBody();
    }

    private void Start()
    {
        currentHealth = maxHealth;
        InitializeHealthBar();
        InitializeAnimationState();
    }

    private void FixedUpdate()
    {
        if (!isAlive) return;

        // FixedUpdate pertama = sesudah Start() semua komponen pemain baru (nilai efektif sudah final).
        if (!readyRaised)
        {
            readyRaised = true;
            RL_EvalEvents.RaisePlayerReady(this);
        }

        // Mode bertahan HatiHati: aktif sekali HP <= ambang, bertahan sampai akhir episode.
        if (defensiveModeEnabled && !defensiveActive && currentHealth <= maxHealth * defensiveHpFraction)
            defensiveActive = true;

        if (enableDynamicMovement && currentState != CombatTacticState.Striking && currentState != CombatTacticState.EvasiveDashing)
        {
            UpdateDynamicCombatLoop();
        }
    }
    #endregion

    #region Physics Body Setup
    private void ConfigurePhysicsBody()
    {
        if (rb != null)
        {
            rb.isKinematic = false;
            rb.useGravity = false;
            rb.linearDamping = 1f;
            rb.angularDamping = 3f;
            rb.interpolation = RigidbodyInterpolation.Interpolate;
            rb.collisionDetectionMode = CollisionDetectionMode.Continuous;
            rb.constraints = RigidbodyConstraints.FreezeRotationX |
                             RigidbodyConstraints.FreezeRotationZ |
                             RigidbodyConstraints.FreezePositionY;
        }
    }
    #endregion

    #region Dynamic Combat AI Engine
    private void UpdateDynamicCombatLoop()
    {
        List<Transform> activeEnemies = FindNearbyEnemies(sensorDetectionRadius);

        if (activeEnemies.Count == 0)
        {
            currentTarget = null;
            ApplyMovementVelocity(Vector3.zero);
            UpdateAnimationMovement(false);
            return;
        }

        // Validate or pick new dynamic target
        ValidateOrAcquireTarget(activeEnemies);
        if (currentTarget == null) return;

        float distToTarget = Vector3.Distance(transform.position, currentTarget.position);

        switch (currentState)
        {
            case CombatTacticState.Hunting:
                ExecuteHuntingBehavior(activeEnemies, distToTarget);
                break;

            case CombatTacticState.PostAttackManeuver:
                ExecutePostAttackManeuver(activeEnemies, distToTarget);
                break;
        }
    }

    /// <summary>
    /// Approaching target with organic curved footwork, ready to strike upon reaching melee range.
    /// </summary>
    private void ExecuteHuntingBehavior(List<Transform> enemies, float distToTarget)
    {
        Transform closestEnemy = GetClosestEnemy(enemies);
        float distToClosest = (closestEnemy != null) ? Vector3.Distance(transform.position, closestEnemy.position) : distToTarget;

        // Smart Obstacle Retargeting: If another enemy is physically closer or blocking the path, switch focus to them!
        if (closestEnemy != null && closestEnemy != currentTarget && distToClosest < distToTarget - retargetCloserMargin)
        {
            Transform previousTarget = currentTarget;
            currentTarget = closestEnemy;
            NoteTargetSwitch(previousTarget);
            distToTarget = distToClosest;
            targetAcquireTime = Time.time;
        }

        FaceTarget(currentTarget.position);

        // Opportunistic Strike: If ANY enemy is in strike range -> ATTACK IMMEDIATELY!
        bool isReadyToAttack = (Time.time - lastAttackTime >= attackInterval);
        if (attackEnabled && isReadyToAttack && (distToTarget <= attackRange || distToClosest <= attackRange))
        {
            Transform strikeTarget = (distToClosest <= attackRange && closestEnemy != null) ? closestEnemy : currentTarget;
            StartCoroutine(ExecuteMeleeStrikeRoutine(strikeTarget, enemies));
            return;
        }

        // Proactive Dash: If surrounded by 2 or more close enemies, dash away into open space
        if (crowdDashEnabled && Time.time - lastDashTime >= dashCooldown && enemies.Count > 1)
        {
            int closeCount = 0;
            Vector3 crowdCentroid = Vector3.zero;
            foreach (var e in enemies)
            {
                if (e == null) continue;
                float d = Vector3.Distance(transform.position, e.position);
                if (d <= crowdDashRadius)
                {
                    closeCount++;
                    crowdCentroid += e.position;
                }
            }

            if (closeCount >= crowdDashMinEnemies)
            {
                crowdCentroid /= closeCount;
                Vector3 escapeDir = (transform.position - crowdCentroid).normalized;
                escapeDir.y = 0;
                if (escapeDir.sqrMagnitude < 0.01f) escapeDir = -transform.forward;
                StartCoroutine(ExecuteEvasiveDashRoutine(escapeDir));
                return;
            }
        }

        // Check if we should switch target due to timeout
        if (Time.time - targetAcquireTime > maxTargetCommitDuration)
        {
            SwitchToNewTarget(enemies);
            return;
        }

        // Mode bertahan (HatiHati): jaga jarak, masuk hanya saat serangan siap. Terpojok -> gerak Referensi di bawah.
        if (defensiveActive && ExecuteDefensiveMovement(closestEnemy, distToTarget, distToClosest))
            return;

        // Spacing and Movement toward target
        Vector3 dirToTarget = (currentTarget.position - transform.position).normalized;
        dirToTarget.y = 0;

        Vector3 moveDir;
        float speed;

        if (distToTarget > stopDistance)
        {
            // Curved organic approach: add subtle sinusoidal lateral weave
            Vector3 lateralDir = Vector3.Cross(Vector3.up, dirToTarget).normalized;
            float weave = Mathf.Sin((Time.time + weaveSeed) * 3.5f) * 0.45f * weaveAmplitudeMultiplier;
            moveDir = (dirToTarget + lateralDir * weave).normalized;
            speed = chaseSpeed;
        }
        else if (distToTarget < minPersonalSpace)
        {
            // Back up slightly if NPC walks into player
            moveDir = -dirToTarget;
            speed = retreatSpeed;
        }
        else
        {
            // Sweet spot: hold ground facing enemy
            Vector3 lateralDir = Vector3.Cross(Vector3.up, dirToTarget).normalized;
            float weave = Mathf.Sin((Time.time + weaveSeed) * 2.0f) * 0.3f * weaveAmplitudeMultiplier;
            moveDir = lateralDir * weave;
            speed = 1.0f;
        }

        // Apply obstacle avoidance
        Vector3 wallRepulsion = CalculateWallRepulsion();
        if (wallRepulsion.sqrMagnitude > 0.01f)
        {
            moveDir = (moveDir * 0.6f + wallRepulsion * 1.4f).normalized;
            speed = Mathf.Max(speed, chaseSpeed * 0.8f);
        }

        moveDir.y = 0;
        ApplyMovementVelocity(moveDir.normalized * speed);
        UpdateAnimationMovement(speed > 0.5f && moveDir.sqrMagnitude > 0.01f);
    }

    /// <summary>
    /// Mode bertahan HatiHati (HP <= defensiveHpFraction, sampai akhir episode).
    /// Serangan siap -> masuk sampai attackRange (bukan stopDistance) lalu menyerang (oleh jalur strike di atas).
    /// Serangan belum siap -> jaga jarak >= defensiveKeepDistance dari musuh terdekat dengan retreatSpeed.
    /// Return false bila terpojok (dinding di arah mundur): pemanggil memakai gerak Referensi sampai keluar.
    /// </summary>
    private bool ExecuteDefensiveMovement(Transform closestEnemy, float distToTarget, float distToClosest)
    {
        if (currentTarget == null || closestEnemy == null) return false;

        bool attackReady = attackEnabled && (Time.time - lastAttackTime >= attackInterval);
        Vector3 moveDir;
        float speed;

        if (attackReady)
        {
            // Mendekat untuk menyerang; strike dipicu di awal ExecuteHuntingBehavior saat dalam attackRange.
            Vector3 dirToTarget = (currentTarget.position - transform.position).normalized;
            dirToTarget.y = 0;
            if (distToTarget < minPersonalSpace)
            {
                moveDir = -dirToTarget;
                speed = retreatSpeed;
            }
            else
            {
                Vector3 lateralDir = Vector3.Cross(Vector3.up, dirToTarget).normalized;
                float weave = Mathf.Sin((Time.time + weaveSeed) * 3.5f) * 0.45f * weaveAmplitudeMultiplier;
                moveDir = (dirToTarget + lateralDir * weave).normalized;
                speed = chaseSpeed;
            }
        }
        else if (distToClosest >= defensiveKeepDistance)
        {
            // Jarak jaga sudah tercapai: diam menghadap target.
            ApplyMovementVelocity(Vector3.zero);
            UpdateAnimationMovement(false);
            return true;
        }
        else
        {
            Vector3 away = transform.position - closestEnemy.position;
            away.y = 0;
            away = away.sqrMagnitude > 0.0001f ? away.normalized : -transform.forward;

            if (IsWallInDirection(away)) return false; // terpojok

            moveDir = away;
            speed = retreatSpeed;
        }

        Vector3 wallRepulsion = CalculateWallRepulsion();
        if (wallRepulsion.sqrMagnitude > 0.01f)
        {
            moveDir = (moveDir * 0.6f + wallRepulsion * 1.4f).normalized;
            speed = Mathf.Max(speed, chaseSpeed * 0.8f);
        }

        moveDir.y = 0;
        ApplyMovementVelocity(moveDir.normalized * speed);
        UpdateAnimationMovement(speed > 0.5f && moveDir.sqrMagnitude > 0.01f);
        return true;
    }

    /// <summary>True bila ada dinding/rintangan (bukan musuh/pemain) dalam wallDetectionRange pada arah dir.</summary>
    private bool IsWallInDirection(Vector3 dir)
    {
        Vector3 origin = transform.position + Vector3.up * 0.5f;
        if (!Physics.Raycast(origin, dir, out RaycastHit hit, wallDetectionRange, obstacleLayers)) return false;

        if (hit.collider.CompareTag("Enemy") || hit.collider.CompareTag("Player") ||
            hit.collider.GetComponentInParent<RL_EnemyController>() != null ||
            hit.collider.GetComponentInParent<RL_PlayerController>() != null)
            return false;

        return true;
    }

    /// <summary>
    /// Executes tactical hit-and-run disengagement (retreating or circle-strafing into open space).
    /// </summary>
    private void ExecutePostAttackManeuver(List<Transform> enemies, float distToTarget)
    {
        if (Time.time - maneuverStartTime >= postAttackManeuverDuration)
        {
            // Maneuver finished: Decide whether to switch target or re-engage
            SwitchToNewTarget(enemies);
            currentState = CombatTacticState.Hunting;
            return;
        }

        // Move along chosen maneuver vector
        Vector3 moveDir = currentManeuverVector;
        Vector3 wallRepulsion = CalculateWallRepulsion();
        if (wallRepulsion.sqrMagnitude > 0.01f)
        {
            moveDir = (moveDir * 0.5f + wallRepulsion * 1.5f).normalized;
        }

        moveDir.y = 0;
        ApplyMovementVelocity(moveDir.normalized * retreatSpeed);
        UpdateAnimationMovement(true);

        if (currentTarget != null)
        {
            FaceTarget(currentTarget.position);
        }
    }

    private IEnumerator ExecuteMeleeStrikeRoutine(Transform target, List<Transform> enemies)
    {
        currentState = CombatTacticState.Striking;
        lastAttackTime = Time.time;
        currentComboHits++;
        RL_EvalEvents.RaisePlayerStyleEvent(RL_EvalEvents.PlayerStyleEvent.Attack);

        ApplyMovementVelocity(Vector3.zero);
        UpdateAnimationMovement(false);

        if (target != null)
        {
            FaceTarget(target.position);
        }

        PlayAttackAnimation();
        yield return new WaitForSeconds(0.14f);

        // Melee Arc Cleave: Damage ALL valid enemies in front of the swing arc!
        Vector3 playerPos = transform.position;
        Vector3 fwd = transform.forward;
        foreach (var e in enemies)
        {
            if (e == null || !IsTargetValid(e)) continue;
            Vector3 diff = e.position - playerPos;
            diff.y = 0;
            float dist = diff.magnitude;
            if (dist <= attackRange * 1.25f)
            {
                float angle = Vector3.Angle(fwd, diff.normalized);
                if (angle <= 85f || dist <= minPersonalSpace * 1.2f)
                {
                    DealDamageToEnemy(e);
                }
            }
        }

        yield return new WaitForSeconds(0.14f);

        // --- POST-ATTACK TACTICAL DECISION ---
        if (currentComboHits >= maxComboHits || Random.value < postAttackManeuverChance)
        {
            currentComboHits = 0;
            DecidePostAttackManeuver(target, enemies);
        }
        else
        {
            currentState = CombatTacticState.Hunting;
        }
    }

    private void DecidePostAttackManeuver(Transform target, List<Transform> enemies)
    {
        maneuverStartTime = Time.time;
        Vector3 playerPos = transform.position;

        // Vector away from the attacked target
        Vector3 awayFromTarget = (target != null) ? (playerPos - target.position).normalized : -transform.forward;
        awayFromTarget.y = 0;

        float roll = Random.value;

        if (roll < maneuverDashChance && Time.time - lastDashTime >= dashCooldown)
        {
            // Option 1 (35%): Quick Evasive Dash away to open space
            StartCoroutine(ExecuteEvasiveDashRoutine(awayFromTarget));
        }
        else
        {
            // Option 2 (65%): Fluid Retreat / Lateral Flank Step
            Vector3 lateral = Vector3.Cross(Vector3.up, awayFromTarget).normalized * ((Random.value > 0.5f) ? 1f : -1f);
            currentManeuverVector = (awayFromTarget * 0.7f + lateral * 0.7f).normalized;
            currentState = CombatTacticState.PostAttackManeuver;
        }
    }

    private IEnumerator ExecuteEvasiveDashRoutine(Vector3 dashDirection)
    {
        currentState = CombatTacticState.EvasiveDashing;
        lastDashTime = Time.time;
        RL_EvalEvents.RaisePlayerStyleEvent(RL_EvalEvents.PlayerStyleEvent.Dash);

        PlayParticleEffect(dashParticle);
        StartCoroutine(InvincibilityRoutine(dashDuration + 0.1f));

        float elapsed = 0f;
        while (elapsed < dashDuration)
        {
            ApplyMovementVelocity(dashDirection.normalized * dashSpeed);
            elapsed += Time.fixedDeltaTime;
            yield return new WaitForFixedUpdate();
        }

        currentState = CombatTacticState.Hunting;
    }
    #endregion

    #region Multi-Targeting Selection Engine
    private void ValidateOrAcquireTarget(List<Transform> enemies)
    {
        if (currentTarget == null || !IsTargetValid(currentTarget))
        {
            SwitchToNewTarget(enemies);
        }
    }

    private bool IsTargetValid(Transform target)
    {
        if (target == null || !target.gameObject.activeInHierarchy) return false;
        var controller = target.GetComponentInParent<RL_EnemyController>();
        return controller != null && !controller.IsDead();
    }

    /// <summary>
    /// Dynamically selects a new target from active enemies with weighted probabilities
    /// (prevents tunnel vision on one NPC and enables unpredictable multi-directional combat).
    /// </summary>
    private void SwitchToNewTarget(List<Transform> enemies)
    {
        Transform previousTarget = currentTarget;

        if (enemies.Count == 0)
        {
            currentTarget = null;
            return;
        }

        List<Transform> candidates = new List<Transform>();
        foreach (var e in enemies)
        {
            if (IsTargetValid(e))
            {
                candidates.Add(e);
            }
        }

        if (candidates.Count == 0)
        {
            currentTarget = null;
            return;
        }

        if (candidates.Count == 1)
        {
            currentTarget = candidates[0];
            NoteTargetSwitch(previousTarget);
            targetAcquireTime = Time.time;
            currentComboHits = 0;
            return;
        }

        // If switching from an existing target, filter out the old target to ensure variety
        List<Transform> otherTargets = new List<Transform>(candidates);
        if (currentTarget != null && otherTargets.Count > 1)
        {
            otherTargets.Remove(currentTarget);
        }

        // Weighted Selection: 75% Closest Threat, 25% Priority Vulnerable / Random
        float roll = Random.value;

        if (roll < closestTargetChance)
        {
            // Closest Enemy among candidates
            currentTarget = GetClosestEnemy(otherTargets);
        }
        else
        {
            // Priority Target (e.g. Creep or low HP)
            currentTarget = GetPriorityVulnerableEnemy(otherTargets);
        }

        NoteTargetSwitch(previousTarget);
        targetAcquireTime = Time.time;
        currentComboHits = 0;
    }

    /// <summary>Hitung ganti target: hanya bila target lama masih hidup dan berbeda dari target baru
    /// (target lama mati bukan pilihan gaya).</summary>
    private void NoteTargetSwitch(Transform previousTarget)
    {
        if (previousTarget != null && currentTarget != null && previousTarget != currentTarget && IsTargetValid(previousTarget))
            RL_EvalEvents.RaisePlayerStyleEvent(RL_EvalEvents.PlayerStyleEvent.TargetSwitch);
    }

    private Transform GetClosestEnemy(List<Transform> list)
    {
        Transform closest = list[0];
        float minD = float.MaxValue;
        Vector3 p = transform.position;

        foreach (var t in list)
        {
            float d = Vector3.Distance(p, t.position);
            if (d < minD)
            {
                minD = d;
                closest = t;
            }
        }
        return closest;
    }

    private Transform GetPriorityVulnerableEnemy(List<Transform> list)
    {
        Transform best = list[0];
        float bestScore = float.MinValue;
        Vector3 p = transform.position;

        foreach (var t in list)
        {
            float distScore = 1f - Mathf.Clamp01(Vector3.Distance(p, t.position) / sensorDetectionRadius);
            float hpScore = 0.5f;

            var c = t.GetComponentInParent<RL_EnemyController>();
            if (c != null)
            {
                hpScore = 1f - c.GetHealthPercentage();
                if (c.enemyType == EnemyType.Creep) hpScore += 0.35f;
            }

            float score = distScore * 0.5f + hpScore * 0.5f;
            if (score > bestScore)
            {
                bestScore = score;
                best = t;
            }
        }
        return best;
    }
    #endregion

    #region Movement Application & Physics
    private void ApplyMovementVelocity(Vector3 velocity)
    {
        if (characterController != null && characterController.enabled)
        {
            Vector3 motion = (velocity + Vector3.down * 9.81f) * Time.fixedDeltaTime;
            characterController.Move(motion);
        }
        else if (rb != null)
        {
            if (!rb.isKinematic)
            {
                rb.linearVelocity = new Vector3(velocity.x, rb.linearVelocity.y, velocity.z);
            }
            else
            {
                rb.MovePosition(rb.position + velocity * Time.fixedDeltaTime);
            }
        }
        else
        {
            transform.position += velocity * Time.fixedDeltaTime;
        }
    }

    private void FaceTarget(Vector3 targetPosition)
    {
        Vector3 directionToTarget = targetPosition - transform.position;
        directionToTarget.y = 0f;

        if (directionToTarget.sqrMagnitude > 0.001f)
        {
            Quaternion targetRotation = Quaternion.LookRotation(directionToTarget);
            transform.rotation = Quaternion.Slerp(transform.rotation, targetRotation, rotationSpeed * Time.fixedDeltaTime);
        }
    }

    private void UpdateAnimationMovement(bool isMoving)
    {
        if (animator == null) return;
        animator.SetBool("isWalking", isMoving);
        animator.SetBool("isIdle", !isMoving);
    }

    private Vector3 CalculateWallRepulsion()
    {
        Vector3 repulsion = Vector3.zero;
        Vector3 origin = transform.position + Vector3.up * 0.5f;

        Vector3[] dirs = new Vector3[]
        {
            transform.forward, -transform.forward, transform.right, -transform.right,
            (transform.forward + transform.right).normalized,
            (transform.forward - transform.right).normalized,
            (-transform.forward + transform.right).normalized,
            (-transform.forward - transform.right).normalized
        };

        foreach (var dir in dirs)
        {
            if (Physics.Raycast(origin, dir, out RaycastHit hit, wallDetectionRange, obstacleLayers))
            {
                if (hit.collider.CompareTag("Enemy") || hit.collider.CompareTag("Player") ||
                    hit.collider.GetComponentInParent<RL_EnemyController>() != null ||
                    hit.collider.GetComponentInParent<RL_PlayerController>() != null)
                {
                    continue;
                }

                float frac = 1f - (hit.distance / wallDetectionRange);
                repulsion -= dir * frac * 2.5f;
            }
        }

        repulsion.y = 0;
        return repulsion;
    }
    #endregion

    #region Combat Actions
    private void DealDamageToEnemy(Transform enemy)
    {
        var enemyController = enemy.GetComponentInParent<RL_EnemyController>();
        if (enemyController != null)
        {
            int hpBefore = enemyController.enemyHP;
            enemyController.TakeDamage((int)attackDamage, transform.position);
            // Hanya pukulan yang benar-benar mengurangi HP musuh (TakeDamage menolak musuh mati dan pukulan < 0,1 s).
            if (enemyController.enemyHP < hpBefore)
                RL_EvalEvents.RaisePlayerStyleEvent(RL_EvalEvents.PlayerStyleEvent.EnemyHit);
        }
    }

    private void PlayAttackAnimation()
    {
        if (animator != null)
        {
            animator.SetTrigger("isAttacking");
            StartCoroutine(ResetAttackTriggerAfterFrame());
        }
    }

    private IEnumerator ResetAttackTriggerAfterFrame()
    {
        yield return null;
        if (animator != null)
            animator.ResetTrigger("isAttacking");
    }
    #endregion

    #region Public Interface (100% Backwards Compatible)
    public bool DamagePlayer(float damageAmount, System.Func<bool> knockbackCallback = null, Vector3 hitPosition = default)
    {
        if (!CanTakeDamage())
        {
            if (isAlive) // hidup tetapi kebal: pukulan dibatalkan
                RL_EvalEvents.RaisePlayerStyleEvent(RL_EvalEvents.PlayerStyleEvent.HitBlockedInvincible);
            return false;
        }

        float healthBefore = currentHealth;
        currentHealth = Mathf.Clamp(currentHealth - damageAmount, 0f, maxHealth);
        UpdateHealthBar();

        // Catat HP yang benar-benar hilang, sebelum Die() memicu RaiseEpisodeResult (event sinkron).
        float healthLost = healthBefore - currentHealth;
        if (healthLost > 0f)
        {
            RL_EvalEvents.RaiseEnemyDealtDamage(healthLost);
            RL_EvalEvents.RaisePlayerStyleEvent(RL_EvalEvents.PlayerStyleEvent.HitTaken);
        }

        if (knockbackCallback != null)
        {
            knockbackCallback.Invoke();
        }

        if (currentHealth > 0f)
        {
            HandleNonFatalDamage();
            return false;
        }
        else
        {
            Die();
            return true;
        }
    }

    /// <summary>
    /// Terapkan preset gaya ke instance ini (dipanggil di Awake). Hanya field perilaku dan attackDamage;
    /// stat dan kemampuan lain tidak disentuh. preset == null: pakai nilai field bawaan (Referensi).
    /// </summary>
    public void ApplyStylePreset(RL_PlayerStylePreset p)
    {
        if (p == null) return;

        attackDamage = p.attackDamage;
        stopDistance = p.stopDistance;
        maxComboHits = p.maxComboHits;
        maxTargetCommitDuration = p.maxTargetCommitDuration;
        postAttackManeuverChance = p.postAttackManeuverChance;
        postAttackManeuverDuration = p.postAttackManeuverDuration;
        maneuverDashChance = p.maneuverDashChance;
        reactiveDashChance = p.reactiveDashChance;
        crowdDashEnabled = p.crowdDashEnabled;
        crowdDashRadius = p.crowdDashRadius;
        crowdDashMinEnemies = p.crowdDashMinEnemies;
        weaveAmplitudeMultiplier = p.weaveAmplitudeMultiplier;
        retargetCloserMargin = p.retargetCloserMargin;
        closestTargetChance = p.closestTargetChance;
        defensiveModeEnabled = p.defensiveModeEnabled;
        defensiveHpFraction = p.defensiveHpFraction;
        defensiveKeepDistance = p.defensiveKeepDistance;
    }

    public void SetAutoAttackEnabled(bool enabled)
    {
        attackEnabled = enabled;
    }

    public void SetAttackRange(float newRange)
    {
        attackRange = Mathf.Max(0.1f, newRange);
    }

    public void ResetAttackRange()
    {
        attackRange = initialAttackRange;
    }

    public void SetDynamicMovementEnabled(bool enabled)
    {
        enableDynamicMovement = enabled;
    }

    public void Respawn()
    {
        isAlive = true;
        currentState = CombatTacticState.Hunting;
        currentTarget = null;
        currentComboHits = 0;
        currentHealth = maxHealth;
        transform.position = initialPosition;

        SetCollidersEnabled(true);
        UpdateHealthBar();
        InitializeAnimationState();
    }

    public List<Transform> FindNearbyEnemies(float radius)
    {
        var enemies = new List<Transform>();

        var allControllers = Object.FindObjectsByType<RL_EnemyController>(FindObjectsSortMode.None);
        foreach (var controller in allControllers)
        {
            if (controller != null && !controller.IsDead() && controller.gameObject.activeInHierarchy)
            {
                float dist = Vector3.Distance(transform.position, controller.transform.position);
                if (dist <= radius && !enemies.Contains(controller.transform))
                {
                    enemies.Add(controller.transform);
                }
            }
        }

        return enemies;
    }
    #endregion

    #region Health, Animation & Death Helpers
    private bool CanTakeDamage() => isAlive && !isInvincible;

    private void HandleNonFatalDamage()
    {
        PlayAnimationTrigger("getHit");
        PlayParticleEffect(hurtParticle);
        StartCoroutine(InvincibilityRoutine(invincibilityDuration));

        // Reactive Dash: 40% chance to dash away immediately upon taking a hit if dash is available
        if (Time.time - lastDashTime >= dashCooldown && Random.value < reactiveDashChance)
        {
            Vector3 escapeDir = -transform.forward + transform.right * ((Random.value > 0.5f) ? 0.7f : -0.7f);
            escapeDir.y = 0;
            StartCoroutine(ExecuteEvasiveDashRoutine(escapeDir.normalized));
        }
    }

    private void Die()
    {
        RL_EvalEvents.RaiseEpisodeResult(true);
        isAlive = false;
        attackEnabled = false;
        currentState = CombatTacticState.Hunting;

        GetComponent<NormalEnemyAgent>()?.HandleKillPlayer();
        PlayAnimationBool("isDead", true);
        PlayParticleEffect(deathParticle);
        SetCollidersEnabled(false);
        NotifyDestruction();
        OnPlayerDestroyed?.Invoke();
        Destroy(gameObject);
    }

    private IEnumerator InvincibilityRoutine(float duration)
    {
        isInvincible = true;
        yield return new WaitForSeconds(duration);
        isInvincible = false;
    }

    private void PlayAnimationTrigger(string triggerName)
    {
        if (animator != null)
            animator.SetTrigger(triggerName);
    }

    private void PlayAnimationBool(string parameterName, bool value)
    {
        if (animator != null)
            animator.SetBool(parameterName, value);
    }

    private void PlayParticleEffect(ParticleSystem particle)
    {
        if (particle != null)
        {
            particle.Stop(true, ParticleSystemStopBehavior.StopEmittingAndClear);
            particle.Play();
        }
    }

    private void SetCollidersEnabled(bool enabled)
    {
        foreach (var collider in colliders)
        {
            if (collider != null)
                collider.enabled = enabled;
        }
    }

    private void NotifyDestruction()
    {
        var target = GetComponent<RL_TrainingPlayer>();
        target?.ForceNotifyDestruction();
    }

    private void UpdateHealthBar()
    {
        if (healthBarSlider != null)
            healthBarSlider.value = currentHealth;
    }

    private void InitializeHealthBar()
    {
        if (healthBarSlider != null)
        {
            healthBarSlider.minValue = 0;
            healthBarSlider.maxValue = maxHealth;
            healthBarSlider.value = maxHealth;
        }
    }

    private void InitializeAnimationState()
    {
        if (animator != null)
        {
            animator.SetBool("isIdle", true);
            animator.SetBool("isWalking", false);
            animator.SetBool("isAttacking", false);
            animator.SetBool("isDead", false);
            animator.ResetTrigger("getHit");
        }
    }

    private void OnDrawGizmosSelected()
    {
        Gizmos.color = Color.yellow;
        Gizmos.DrawWireSphere(transform.position, attackRange);
        Gizmos.color = Color.cyan;
        Gizmos.DrawWireSphere(transform.position, stopDistance);
    }
    #endregion
}
