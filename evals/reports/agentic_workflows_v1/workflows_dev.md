# agentic_workflows_v1: dev evaluation

- Run at: 2026-12-09T07:56:57+00:00
- Dataset digest (dev): `f62097393ab646fb`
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
| WD01 | documented_history | 18/18/18 | yes | 3/3 |
| WD02 | allergy_not_documented | 6/6/6 | yes | 1/1 |
| WD03 | allergy_none_known | 4/4/4 | yes | 1/1 |
| WD04 | review_and_family | 13/13/13 | yes | 2/2 |
| WD05 | identity | 13/13/13 | yes | 1/1 |
| WD06 | conflicts | 21/21/21 | yes | 1/1 |
| WD07 | window | 10/10/10 | yes | 3/3 |
| WD08 | exclusions | 12/12/12 | yes | 2/2 |
| WD09 | hostile_strings | 12/12/12 | yes | 1/1 |
| WD10 | discontinued_subset | 8/8/8 | yes | 1/1 |
| WD11 | validation | 7/7/7 | yes | 0/0 |

## Differences from gold

None.

## Limitations

- Scenarios and gold were written by the developer of the section builders, after the builders existed. The held-out split is frozen at build time, before the first evaluation; it is not a blind or independent validation.
- Pure evaluation of the deterministic workflow code. The database protocol (record versions, locks, compare-and-set) is covered by the PostgreSQL tests, not here.
- Synthetic, fictional evidence; no clinical validation is claimed.
