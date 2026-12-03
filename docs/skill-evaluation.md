# Director skill evaluation

The bundled skills were evaluated on 2026-12-01. The current private skills were re-evaluated on 2026-12-03 after new field-guide references were added. Both runs used [NVIDIA SkillEvaluator](https://github.com/NVIDIA/SkillEvaluator) **1.3.0** at upstream revision `ad4a12f0e17fe42e8f6839e41b6799ab8990bcf3` in an isolated Python 3.12.11 environment. Director runs without the evaluator installed.

## Actual results

| Scope | Skills | Selected Tier 1 gate | Static quality | Critical / high / medium |
| --- | ---: | --- | --- | --- |
| Bundled public resources | 27 | 27 passed, exit 0 | 99.2–100 / A | 0 / 0 / 0 |
| Private source-linked resources | 37 | 37 passed, exit 0 | 100 / A | 0 / 0 / 0 |

The public coordinator has one advisory low finding about prose instructions rather than a numbered list. Its instructions remain readable and intentional. No finding was suppressed or waived.

All 444 validator results for the 37 private skills passed in the December 3 run. All 37 evaluator source digests matched the current private files. The 111 nonblocking messages cover optional author contact and Python fixture metadata, PolyForm Noncommercial entries outside the default license allowlist, and private topic guides without an explicit license declaration.

Selected checks were schema, quality, version, PII, license, Unicode, script lint, security, code integrity and Codex harness compatibility. Security used NVIDIA SkillSpector **2.13.7**; code integrity used Gitleaks **8.30.0** and Bandit **1.9.4**. The official Gitleaks Windows archive checksum was verified against its release checksums (`54fe94f644b832dd08e8c3a5915efb3bfa862386d59fb27ca0792cb687a83573`). Optional Semgrep was not installed. A dependency audit was not selected for the instruction-only skill folders. The Codex profile, verified upstream for CLI 0.166.0 on 2026-11-01, reports every skill loads with no harness findings; this is compatibility analysis, not proof of activation in every future runtime.

The first real quality-only run scored the initial public coordinator **82.0/B** and the initial 11 private topic guides **87.2/B**. Findings led to useful prerequisites, examples, validation, troubleshooting and bounded scope, plus 26 distinct task skills. These are static quality improvements; the collection also changed, so the score difference is not a controlled behavioral comparison.

**Tier 2 and Tier 3 did not run.** No NVIDIA, OpenAI, Anthropic or custom evaluator provider key was present under the documented environment variable names. No provider credentials were read from files, no model spending was authorized, and no private source content was sent to an evaluation provider. There is **no measured skill lift, behavioral success rate or model-based deduplication score**. Upstream publication status correctly remains **incomplete** because the required model-tier evidence is absent. Static PASS does not imply NVIDIA verification or publication eligibility.

## Reproduce locally

After separately installing the upstream evaluator and its scanners in an appropriate isolated environment, run:

```powershell
python scripts/evaluate_skills.py --evaluator 'C:/path/to/skillevaluator.exe' --gitleaks 'C:/path/to/gitleaks.exe'
python scripts/evaluate_skills.py --evaluator 'C:/path/to/skillevaluator.exe' --gitleaks 'C:/path/to/gitleaks.exe' --private
python scripts/audit_skill_corpus.py
```

The runner executes the upstream CLI with `--tiers 1 --no-llm`. Install the evaluator and scanners separately. Default output stays under ignored `userdata/knowledge/evaluation/`. Each run records its command, version, revision and exit status. Raw per-skill reports and catalog summaries are retained locally. The original results are in `tier1-public/` and `tier1-private-current/`. The current private results are in `tier1-private-20261203/`.

For direct use, the equivalent command is:

```text
skillevaluator validate skills --tiers 1 --no-llm --workers 2 --checks schema,quality,version,pii,license,unicode,lint,security,code-integrity,harness --harness codex -r json -o userdata/knowledge/evaluation/recheck-public
```

## Private-corpus similarity check

The reproducible local audit compared the 27 public `SKILL.md` bodies against all **28 imported text documents**, totaling **175,814 normalized private words**. It found **zero matching contiguous phrases at 8, 12 or 20 words**, after ignoring case and punctuation. The report records public skill hashes and source IDs, without source text excerpts. The four unique visual maps were also inspected locally, and their summaries/corrections remain private.

This checks for copied wording; it does not prove absence of semantic overlap or decide copyright ownership. The public skills are original operational guidance, while the private full texts, source paths, visual inspection notes, improved companions and source-linked skill copies remain ignored user data.
