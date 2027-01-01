import Hirsel.Statement

open Hirsel.Model Hirsel.Program

theorem le_no {a b : UInt64} (h : HInt.toInt b < HInt.toInt a) : le a b = false :=
  Bool.eq_false_iff.mpr fun yes => Int.not_le.mpr h (le_iff.mp yes)

theorem Hirsel.Proof.local_notes_1.main.read_count_is_the_exact_sum_within_the_limit :
    Hirsel.Statement.local_notes_1.main.read_count_is_the_exact_sum_within_the_limit := by
  intro spent requested limit
  have spentBound := (inRange_u64 _).mp (LawfulHInt.inRange_toInt spent)
  have requestedBound := (inRange_u64 _).mp (LawfulHInt.inRange_toInt requested)
  have limitBound := (inRange_u64 _).mp (LawfulHInt.inRange_toInt limit)
  simp only [fn_local_notes_1_main_read_count_is_the_exact_sum_within_the_limit,
    fn_local_notes_1_main_next_read_count]
  by_cases sumFits : HInt.inRange UInt64 (HInt.toInt spent + HInt.toInt requested) = true
  · obtain ⟨total, totalIs, totalValue⟩ := checkedAdd_some sumFits
    by_cases spentFits : HInt.toInt spent ≤ HInt.toInt limit
    · obtain ⟨room, roomIs, roomValue⟩ := sub_ok (a := limit) (b := spent)
        (by rw [inRange_u64]; omega)
      by_cases fits : HInt.toInt requested ≤ HInt.toInt room
      · obtain ⟨rest, restIs, restValue⟩ := sub_ok (a := total) (b := spent)
          (by rw [inRange_u64]; omega)
        have exact : rest = requested := LawfulHInt.toInt_inj _ _ (by omega)
        have within : le total limit = true := le_iff.mpr (by omega)
        simp [-le_iff, totalIs, le_iff.mpr spentFits, roomIs, le_iff.mpr fits, within, restIs, exact]; rfl
      · have beyond : le total limit = false := le_no (by omega)
        simp [-le_iff, totalIs, le_iff.mpr spentFits, roomIs, le_no (Int.not_le.mp fits), beyond]; rfl
    · have beyond : le total limit = false := le_no (by omega)
      simp [-le_iff, totalIs, le_no (Int.not_le.mp spentFits), beyond]; rfl
  · have overflow := checkedAdd_none (Bool.eq_false_iff.mpr sumFits)
    rw [inRange_u64] at sumFits
    by_cases spentFits : HInt.toInt spent ≤ HInt.toInt limit
    · obtain ⟨room, roomIs, roomValue⟩ := sub_ok (a := limit) (b := spent)
        (by rw [inRange_u64]; omega)
      have beyond : le requested room = false := le_no (by omega)
      simp [-le_iff, overflow, le_iff.mpr spentFits, roomIs, beyond]; rfl
    · simp [-le_iff, overflow, le_no (Int.not_le.mp spentFits)]; rfl
