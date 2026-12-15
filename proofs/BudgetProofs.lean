import Budget
import Lean.Elab.Command

open «local/notes».main

theorem charge_exact (used batch limit total : UInt64) :
    next_read_count used batch limit = some total ↔
      total.toNat = used.toNat + batch.toNat ∧ total ≤ limit := by
  unfold next_read_count
  cases h : Hirsel.int.checked_add used batch with
  | none =>
    unfold Hirsel.int.checked_add at h
    split at h
    · contradiction
    · rename_i tooLarge
      simp only [Hirsel.Width.toNat, Hirsel.Width.size] at tooLarge
      have bound := UInt64.toNat_lt_size total
      simp only [reduceCtorEq, false_iff]
      intro hsum
      exact tooLarge (hsum.left ▸ bound : used.toNat + batch.toNat < UInt64.size)
  | some value =>
    have exactSum := Hirsel.int.checked_add_u64 h
    simp only [← exactSum, UInt64.toNat_inj]
    by_cases fits : value ≤ limit
    · simp [fits, eq_comm (a := value) (b := total)]
      exact fun he => he.symm ▸ fits
    · simp [fits]
      exact fun he => he.symm ▸ (UInt64.not_le.mp fits)

theorem charge_atomic (used batch limit : UInt64) :
    next_read_count used batch limit = none ↔ used.toNat + batch.toNat > limit.toNat := by
  cases h : next_read_count used batch limit with
  | none =>
    constructor
    · intro _
      apply Nat.lt_of_not_ge
      intro fits
      have small := Nat.lt_of_le_of_lt fits (UInt64.toNat_lt_size limit)
      have eq := UInt64.toNat_ofNat_of_lt' small
      have ok := (charge_exact used batch limit _).mpr ⟨eq, UInt64.le_iff_toNat_le.mpr (eq.symm ▸ fits)⟩
      rw [h] at ok
      contradiction
    · intro _
      rfl
  | some total =>
    have usedTotal := (charge_exact used batch limit total).mp h
    simp only [reduceCtorEq, false_iff, ← usedTotal.left]
    exact Nat.not_lt_of_ge (UInt64.le_iff_toNat_le.mp usedTotal.right)

open Lean in
run_cmd do
  for name in [``charge_exact, ``charge_atomic] do
    let axioms ← collectAxioms name
    for ax in axioms do
      unless [``propext, ``Quot.sound, ``Classical.choice].contains ax do
        throwError "unexpected axiom in {name}: {ax}"
    logInfo m!"checked {name} with axioms {axioms}"
