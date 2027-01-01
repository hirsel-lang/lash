import Hirsel.Statement

open Hirsel.Model Hirsel.Program

theorem le_no {a b : UInt64} (h : HInt.toInt b < HInt.toInt a) : le a b = false :=
  Bool.eq_false_iff.mpr fun yes => Int.not_le.mpr h (le_iff.mp yes)

/-- `add_charge` returns the exact sum, or nothing when the sum is not a `UInt64`. -/
theorem add_charge_eq (previous input output : UInt64) :
    (∃ total, fn_hirsel_ai_lash_2_lash_add_charge previous input output = pure (some total) ∧
      HInt.toInt total = HInt.toInt previous + HInt.toInt input + HInt.toInt output) ∨
    (fn_hirsel_ai_lash_2_lash_add_charge previous input output = pure none ∧
      2 ^ 64 ≤ HInt.toInt previous + HInt.toInt input + HInt.toInt output) := by
  have previousBound := (inRange_u64 _).mp (LawfulHInt.inRange_toInt previous)
  have inputBound := (inRange_u64 _).mp (LawfulHInt.inRange_toInt input)
  have outputBound := (inRange_u64 _).mp (LawfulHInt.inRange_toInt output)
  simp only [fn_hirsel_ai_lash_2_lash_add_charge]
  by_cases sumFits : HInt.inRange UInt64 (HInt.toInt input + HInt.toInt output) = true
  · obtain ⟨delta, deltaIs, deltaValue⟩ := checkedAdd_some sumFits
    by_cases allFits : HInt.inRange UInt64 (HInt.toInt previous + HInt.toInt delta) = true
    · obtain ⟨total, totalIs, totalValue⟩ := checkedAdd_some allFits
      exact .inl ⟨total, by simp [deltaIs, totalIs], by omega⟩
    · have overflow := checkedAdd_none (Bool.eq_false_iff.mpr allFits)
      rw [inRange_u64] at allFits
      exact .inr ⟨by simp [deltaIs, overflow], by omega⟩
  · have overflow := checkedAdd_none (Bool.eq_false_iff.mpr sumFits)
    rw [inRange_u64] at sumFits
    exact .inr ⟨by simp [overflow], by omega⟩

theorem Hirsel.Proof.hirsel_ai_lash_2.lash.charge_is_the_exact_sum :
    Hirsel.Statement.hirsel_ai_lash_2.lash.charge_is_the_exact_sum := by
  intro previous input output
  have previousBound := (inRange_u64 _).mp (LawfulHInt.inRange_toInt previous)
  have inputBound := (inRange_u64 _).mp (LawfulHInt.inRange_toInt input)
  have outputBound := (inRange_u64 _).mp (LawfulHInt.inRange_toInt output)
  have most : HInt.toInt (18446744073709551615 : UInt64) = 18446744073709551615 := rfl
  obtain ⟨room, roomIs, roomValue⟩ := sub_ok (a := (18446744073709551615 : UInt64)) (b := previous)
    (by rw [inRange_u64, most]; omega)
  rw [most] at roomValue
  simp only [fn_hirsel_ai_lash_2_lash_charge_is_the_exact_sum]
  rcases add_charge_eq previous input output with ⟨total, sum, totalValue⟩ | ⟨sum, overflow⟩
  · have totalBound := (inRange_u64 _).mp (LawfulHInt.inRange_toInt total)
    obtain ⟨left, leftIs, leftValue⟩ := sub_ok (a := room) (b := input)
      (by rw [inRange_u64]; omega)
    obtain ⟨more, moreIs, moreValue⟩ := sub_ok (a := total) (b := previous)
      (by rw [inRange_u64]; omega)
    obtain ⟨rest, restIs, restValue⟩ := sub_ok (a := more) (b := input)
      (by rw [inRange_u64]; omega)
    have exact : rest = output := LawfulHInt.toInt_inj _ _ (by omega)
    have inputFits : le input room = true := le_iff.mpr (by omega)
    have outputFits : le output left = true := le_iff.mpr (by omega)
    simp [-le_iff, sum, roomIs, inputFits, leftIs, outputFits, moreIs, restIs, exact]; rfl
  · by_cases inputFits : HInt.toInt input ≤ HInt.toInt room
    · obtain ⟨left, leftIs, leftValue⟩ := sub_ok (a := room) (b := input)
        (by rw [inRange_u64]; omega)
      have beyond : le output left = false := le_no (by omega)
      simp [-le_iff, sum, roomIs, le_iff.mpr inputFits, leftIs, beyond]; rfl
    · simp [-le_iff, sum, roomIs, le_no (Int.not_le.mp inputFits)]; rfl
