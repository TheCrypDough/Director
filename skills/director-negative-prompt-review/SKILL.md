---
name: director-negative-prompt-review
description: Use when asked to target observed generation defects without relying on magic exclusion lists.
license: PolyForm-Noncommercial-1.0.0
metadata:
  version: "1.0.0"
  topic: prompts
  author: Director project
  tags: [cinema, production, prompts]
---

# Negative Prompt Review

## Purpose

A defect diagnosis, revised positive prompt, bounded exclusions and comparison criteria.

## Prerequisites

Use the current approved sample output, concrete defects and the selected model’s current negative-prompt support. Preserve settled creative decisions. If a required input is missing, state the assumption or identify the exact missing reference before depending on it.

## Instructions

1. Identify visible defects individually and separate prompt ambiguity from model or settings limitations.
2. Fix positive spatial and action instructions before adding exclusions.
3. Use a short defect-specific negative list only where the chosen model supports it.
4. Compare an otherwise identical revision and record whether the defect actually improves.
5. Keep source shot IDs and relevant private knowledge references attached to the decision. Validate the result against the scene purpose and the deliverable above.

## Examples

For a duplicated hand, first clarify the hand position and occlusion; then test an anatomy exclusion if the model supports negatives.

## Validation

Check that the deliverable is specific enough for another production step to use, that continuity constraints are explicit, and that the proposed result can be judged from observable evidence. Record uncertainty and failed checks rather than inventing measurements.

## Troubleshooting

Negative prompts do not establish rights or consent and cannot guarantee anatomical or temporal correctness.

## Limitations

This planning and review guidance does not execute production tools or establish rights to source material. Private references remain local. Model behavior, paid runs, publication and access changes follow the current task's authority and require current evidence where relevant.
