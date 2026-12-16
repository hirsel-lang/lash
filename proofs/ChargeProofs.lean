import Charge
import Lean.Elab.Command

open «hirsel.ai/lash».lash

private theorem checked_add_none_iff (a b : UInt64) :
    Hirsel.int.checked_add a b = none ↔ UInt64.size ≤ a.toNat + b.toNat := by
  unfold Hirsel.int.checked_add
  simp only [Hirsel.Width.toNat, Hirsel.Width.size]
  split
  · rename_i hlt
    simp only [reduceCtorEq, false_iff]
    exact Nat.not_le_of_gt hlt
  · rename_i hge
    simp only [true_iff]
    exact Nat.le_of_not_lt hge

private theorem checked_add_some_iff (a b c : UInt64) :
    Hirsel.int.checked_add a b = some c ↔ c.toNat = a.toNat + b.toNat := by
  constructor
  · exact Hirsel.int.checked_add_u64
  · intro hsum
    have hlt : a.toNat + b.toNat < UInt64.size := hsum ▸ UInt64.toNat_lt_size c
    unfold Hirsel.int.checked_add
    simp only [Hirsel.Width.toNat, Hirsel.Width.ofNat, Hirsel.Width.size, hlt, ↓reduceIte,
      Option.some.injEq]
    apply UInt64.toNat_inj.mp
    rw [UInt64.toNat_ofNat_of_lt' hlt, hsum]

theorem add_charge_exact (previous input output total : UInt64) :
    add_charge previous input output = some total ↔
      total.toNat = previous.toNat + input.toNat + output.toNat := by
  unfold add_charge
  cases hio : Hirsel.int.checked_add input output with
  | none =>
    have hge := (checked_add_none_iff input output).mp hio
    simp only [reduceCtorEq, false_iff]
    intro hsum
    have hgeTotal : UInt64.size ≤ total.toNat := by
      rw [hsum, Nat.add_assoc]
      exact Nat.le_trans hge (Nat.le_add_left _ previous.toNat)
    exact Nat.not_le_of_gt (UInt64.toNat_lt_size total) hgeTotal
  | some delta =>
    have hdelta := (checked_add_some_iff input output delta).mp hio
    rw [checked_add_some_iff, hdelta, Nat.add_assoc]

theorem add_charge_fits (previous input output : UInt64) :
    (∃ total, add_charge previous input output = some total) ↔
      previous.toNat + input.toNat + output.toNat < UInt64.size := by
  constructor
  · rintro ⟨total, h⟩
    exact (add_charge_exact previous input output total).mp h ▸ UInt64.toNat_lt_size total
  · intro hlt
    refine ⟨UInt64.ofNat (previous.toNat + input.toNat + output.toNat), ?_⟩
    exact (add_charge_exact previous input output _).mpr (UInt64.toNat_ofNat_of_lt' hlt)

theorem add_charge_overflow (previous input output : UInt64) :
    add_charge previous input output = none ↔
      UInt64.size ≤ previous.toNat + input.toNat + output.toNat := by
  cases h : add_charge previous input output with
  | none =>
    constructor
    · intro _
      apply Nat.le_of_not_lt
      intro hlt
      obtain ⟨total, hsome⟩ := (add_charge_fits previous input output).mpr hlt
      rw [h] at hsome
      contradiction
    · intro _
      rfl
  | some total =>
    have hsum := (add_charge_exact previous input output total).mp h
    simp only [reduceCtorEq, false_iff]
    exact Nat.not_le_of_gt (hsum ▸ UInt64.toNat_lt_size total)

open Lean in
run_cmd do
  for name in [``add_charge_exact, ``add_charge_fits, ``add_charge_overflow] do
    let axioms ← collectAxioms name
    for ax in axioms do
      unless [``propext, ``Quot.sound, ``Classical.choice].contains ax do
        throwError "unexpected axiom in {name}: {ax}"
    logInfo m!"checked {name} with axioms {axioms}"
