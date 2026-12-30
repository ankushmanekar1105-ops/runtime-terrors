# 04 — E4: Field Verification and Anti-Spoofing Test Report

## Summary
- **Methodology:** Built a real **19-pair labeled synthetic image benchmark** saved directly in `reports/image-test-results/` and evaluated via the live `POST /api/grievances/{id}/images` → `POST /api/attachments/{id}/scan` → `POST /api/officer/tickets/{id}/evidence` pipeline with `EVIDENCE_ENABLE_AI=false` (measuring genuine deterministic CV checks, NOT mocked AI answers).
- **Important Note:** All 19 benchmark pairs are **synthetic street-scene transformations** (distinct multi-building skyline, road horizon, angle, and pothole geometry per site), clearly distinguished from independently captured real-world photographs. Live Gemini Vision verification was previously tested via `demo_ext04_verification.py`.

## Real Bugs Discovered & Fixed in E4
1. **Python falsy `0 or 99` bug on exact rotation match:** `(hamming_distance_hex(r, after_dhash) or 99) <= 4` evaluated an **exact 0-bit match** to `99 <= 4` (`False`), silently missing `90°`/`180°`/`270°` rotated duplicates! Fixed with explicit `is not None` checks in both rotation and cross-ticket crop checks.
2. **False positive on genuine repairs (`NEAR_DUPLICATE_BEFORE_AFTER`):** Unchanged sky/road background dominated whole-frame `pHash`/`dHash`, flagging honest repairs as duplicates. Added mean/std-normalized grayscale MAE (`structural_nmae`, threshold `0.070`).
3. **Brightness-adjusted copies slipping past `dHash`:** Clipping sky pixels at `255` pushed `dHash` slightly above `4`. Added lighting-invariant check (`pHash <= 4 and structural_corr >= 0.992 and structural_nmae < 0.070`).
4. **Missing very-dark image detection & crop gaps:** Added `compute_brightness_score()` (`< 28/255` → `AFTER_VERY_DARK` in `uncertain[]`, never fraud!) and center `66%`/`75%` crop boxes.
5. **5-attempt escalation workflow:** Added `evidence_attempt_count`, `max_evidence_attempts=5`, `evidence_locked_for_user_id`, `blocked_duty_officer_ids`, auto-escalation to department `SUPERVISOR` with `E4_MAX_EVIDENCE_ATTEMPTS_EXCEEDED`, `E4_EVIDENCE_MAX_ATTEMPTS_ESCALATED` audit log, and `403` blocking reassignment back to the blocked duty officer.

## Measured Confusion Matrix & Metrics (`reports/image-test-results/metrics.json`)

| Metric | Value |
|--------|-------|
| **Total labeled pairs** | **19** |
| **Exact verdict matches** | **18 / 19 (94.74%)** |
| **True Positives (TP)** | **12** |
| **False Positives (FP)** | **1** (`E4-T11` synthetic 0.44%-change partial repair) |
| **True Negatives (TN)** | **6** |
| **False Negatives (FN)** | **0** |
| **Accuracy (Suspicious vs Non-Suspicious)** | **94.74%** |
| **Precision** | **92.31%** |
| **Recall** | **100.00%** |
| **Inconclusive / Human-Review Rate** | **21.05%** (`4 / 19`) |

## Per-Pair Results

*(See full machine-readable output in `reports/image-test-results/metrics.json` and generated images in `reports/image-test-results/`.)*

- **A. Genuine repair (`E4-T01`)**: `diff=0.0101` → `PLAUSIBLE` (**PASS**)
- **B. Exact identical / renamed (`E4-T02`, `E4-T03`)**: `diff=0.0` → `SUSPICIOUS` (`IDENTICAL_BEFORE_AFTER`) (**PASS**)
- **C. Cropped copy (`E4-T04`)**: `diff=0.1135` → `SUSPICIOUS` (`CROPPED_COPY_BEFORE_AFTER`) (**PASS**)
- **D. Resized copy (`E4-T05`)**: `diff=0.0019` → `SUSPICIOUS` (`NEAR_DUPLICATE_BEFORE_AFTER`, `NEAR_IDENTICAL_NO_CHANGE`) (**PASS**)
- **E. Compressed q15 (`E4-T06`)**: `diff=0.0141` → `SUSPICIOUS` (`NEAR_DUPLICATE_BEFORE_AFTER`) (**PASS**)
- **F. Rotated 90° (`E4-T07`)**: `diff=0.1698` → `SUSPICIOUS` (`ROTATED_COPY_BEFORE_AFTER`) (**PASS** — fixed `0 or 99` bug!)
- **G. Brightness 1.45× (`E4-T08`)**: `diff=0.1722` → `SUSPICIOUS` (lighting-invariant check) (**PASS**)
- **H. Different GPS location (`E4-T09`)**: `diff=0.0118` → `SUSPICIOUS` (`GPS_PAIR_MISMATCH`, `GPS_TALUKA_MISMATCH`) (**PASS**)
- **I. Same location, no repair (`E4-T10`)**: `diff=0.0` → `SUSPICIOUS` (`NEAR_IDENTICAL_NO_CHANGE`) (**PASS**)
- **J. Partial repair (`E4-T11`)**: `diff=0.0044` → `SUSPICIOUS` *(honest limitation: only 0.44% of synthetic pixels changed; safely routes to human review rather than auto-approving)*
- **K. Unrelated scene (`E4-T12`)**: `diff=0.2973` → `SUSPICIOUS` (`UNRELATED_SCENE_MISMATCH`) (**PASS**)
- **L. Blurry (`E4-T13`) / Very dark (`E4-T14`)**: → `NEEDS_MORE_EVIDENCE` (`AFTER_BLURRY`, `AFTER_VERY_DARK`, **never fraud**) (**PASS**)
- **M. Missing GPS (`E4-T15`) / Missing timestamp (`E4-T16`)**: → `NEEDS_MORE_EVIDENCE` (**never fraud**) (**PASS**)
- **N. Reversed timestamp (`E4-T18`)**: → `SUSPICIOUS` (`AFTER_BEFORE_TIME_REVERSED`) (**PASS**)
- **O. Cross-ticket reuse (`E4-T26a` seed → `E4-T26` reuse)**: → `PLAUSIBLE` then `SUSPICIOUS` (`EXACT_REUSE_AFTER`) (**PASS**)
- **Negative uploads (`E4-T19`–`E4-T22`)**: corrupt→`400/415/422`, SVG→`415`, empty→`400`, >5MB→`413` (**PASS**)
- **5-attempt escalation & blocked reassignment**: Verified in `test_api_contract.py::test_e4_verification_five_attempt_escalation_and_blocked_reassign` (**PASS**).

## Honest Limitations
- No AI detector can guarantee 100% fake-image detection; every doubtful, suspicious, or uncertain submission requires independent human review and never auto-closes a grievance.
- Real-world multi-angle repair photos with heavy occlusion or shadows remain best verified with human review + live Gemini Vision (when online).
