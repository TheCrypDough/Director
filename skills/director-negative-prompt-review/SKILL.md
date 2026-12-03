---
name: director-negative-prompt-review
description: Use to correct repeatable visible defects with a targeted positive-prompt revision and, when supported, a negative-field test.
license: PolyForm-Noncommercial-1.0.0
metadata:
  version: "1.0.1"
  topic: prompts
  author: Director project
  tags: [cinema, production, prompts]
---

# Negative Prompt Review

## Purpose

A defect diagnosis and comparison record for choosing between the original prompt, a positive revision, and an optional negative-field variant.

## Prerequisites

Collect the problem output, exact original prompt and settings, approved visual details to preserve, and the selected interface's negative-field support. Set a small comparison size within the approved test allowance. If repeat controls are unavailable, label the comparison exploratory and keep the sample count equal.

## Instructions

1. Select one visible defect and describe where to check it. Record at least one approved detail that must survive the revision.
2. Keep the original prompt and output as the baseline. Fix its positive wording about position, action or contact while keeping the negative field unchanged. Compare both versions under the same model, references, duration or crop, settings, and repeat controls when available.
3. If the defect persists and the interface supports a negative field, keep the revised positive prompt and change only that field. Compare the positive-only and negative-field variants using the same check.
4. Keep the simplest version that improves the defect and preserves the required detail. Stop at the planned sample count or when a variant passes both checks. Record each prompt change, the settings, the observed result, and the version selected or the next repair route.

## Examples

- "The baker has a second hand on the same edge." Hold the source still, model, framing and available seed fixed. Compare the current prompt against a revision specifying one hand resting on the counter and the other behind the bowl. If duplication persists and the field is supported, keep that wording and test only a short duplicated-hand exclusion. Score both hand count and the intended occlusion.
- "The curtains flicker and this interface has no negative field." Compare the baseline against a positive revision that calls for a still curtain and a single pass of the actor. Keep the camera and duration fixed. If flicker recurs at the planned limit, keep the evidence for a shorter-shot or model-capability check.
- "Suppressing duplicate reflections removed the required shop window." Reject that variant even if it fixed the duplicate. Restore the positive-only version and note which reflection remains unresolved before deciding whether to repair it in the composite.

## Validation

Inspect the same area or frame interval for every version. Mark the targeted defect and the protected detail separately. State which settings could be repeated and include the specific frames or timecodes supporting the result.

## Troubleshooting

- When the negative field is unavailable, stop after the positive-only comparison. Route unknown support or a suspected model limit to Platform Capability Check.
- If the defect recurs at the test limit, retain the baseline and evidence. Choose a smaller shot, a different authorized tool, or a compositing repair according to the fault.
- If a variant damages a required detail, revert it and record the regression before considering another change.

## Limitations

Use Token Experiment for an exploratory wording comparison without a known defect, Dialogue Sync Review for timing against speech, and Delivery Quality Check for export specifications. Prompt revisions govern shot appearance and motion. Rights and any authorized test spend are established separately.
