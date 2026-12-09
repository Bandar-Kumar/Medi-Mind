# agentic_workflows_v1: heldout evaluation

- Run at: 2026-12-09T07:57:14+00:00
- Dataset digest (heldout): `be3001dc31e8856b`
- Code digest: `41f0cf554459741f`
- Scenarios: 11; mutations: 16

## Targets (pre-registered at build)

| Metric | Target | Measured | Met |
|---|---|---|---|
| conflict_citation_errors | <= 0 | 0 | yes |
| determinism_rate | >= 1.0 | 1.0 | yes |
| evidence_state_accuracy | >= 1.0 | 1.0 | yes |
| export_structure_violations | <= 0 | 0 | yes |
| hash_change_accuracy | >= 1.0 | 1.0 | yes |
| hidden_leaks | <= 0 | 0 | yes |
| identity_label_errors | <= 0 | 0 | yes |
| line_precision | >= 0.98 | 1.0 | yes |
| line_recall | >= 0.98 | 1.0 | yes |
| own_wording_violations | <= 0 | 0 | yes |
| param_accuracy | >= 0.98 | 1.0 | yes |
| scenario_exact_rate | >= 0.9 | 1.0 | yes |
| validation_accuracy | >= 1.0 | 1.0 | yes |

## Scenarios

| Id | Category | Lines (matched/expected/produced) | Valid as expected | Mutations ok |
|---|---|---|---|---|
| WH01 | documented_history | 18/18/18 | yes | 3/3 |
| WH02 | allergy_not_documented | 6/6/6 | yes | 1/1 |
| WH03 | allergy_none_known | 4/4/4 | yes | 1/1 |
| WH04 | review_and_family | 12/12/12 | yes | 2/2 |
| WH05 | identity | 13/13/13 | yes | 1/1 |
| WH06 | conflicts | 21/21/21 | yes | 1/1 |
| WH07 | window | 10/10/10 | yes | 3/3 |
| WH08 | exclusions | 12/12/12 | yes | 2/2 |
| WH09 | hostile_strings | 12/12/12 | yes | 1/1 |
| WH10 | discontinued_subset | 8/8/8 | yes | 1/1 |
| WH11 | validation | 7/7/7 | yes | 0/0 |

## Differences from gold

None.

## Limitations

- Scenarios and gold were written by the developer of the section builders, after the builders existed. The held-out split is frozen at build time, before the first evaluation; it is not a blind or independent validation.
- Pure evaluation of the deterministic workflow code. The database protocol (record versions, locks, compare-and-set) is covered by the PostgreSQL tests, not here.
- Synthetic, fictional evidence; no clinical validation is claimed.
