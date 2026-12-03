---
name: director-color-match-review
description: Use when graded clips or rendered shots show an exposure, tint, contrast or saturation jump at an edit.
license: PolyForm-Noncommercial-1.0.0
metadata:
  version: "1.0.1"
  topic: finishing
  author: Director project
  tags: [cinema, production, finishing]
---

# Color Match Review

## Purpose

Diagnose a visible grade discontinuity at an actual cut and give the colorist a correction and a retest.

## Prerequisites

Get the current cut and versioned grading media or review render, timecodes for the suspect transitions, the approved look, and the viewing transform. Screenshots can locate a suspect cut. A scope reading or clipping verdict requires the corresponding footage in a known monitoring setup.

## Instructions

1. Pick a reference frame from a well-balanced angle under comparable light. Mark a stable facial or material region and any intentional source changes around the cut.
2. Compare outgoing and incoming frames under the same transform. Check input tags and transforms before judging the grade. Use a waveform for level and contrast, RGB parade for channel bias, and a vectorscope for hue and saturation when available. Name the region and describe the evidence.
3. Prioritize the largest visible mismatch. Specify the affected clip, region and adjustment direction. Preserve motivated changes such as a face moving out of a practical's light.
4. Play through the recut at speed, then inspect the delivered render for the same transition under its intended display transform.

## Examples

At the cut into C018, the white collar shifts green under unchanged overhead light. Compare the collar in the outgoing shot with C018's RGB parade, verify the input transform, then test a localized tint correction. Keep the hallway spill.

A generated insert has deeper shadows and hotter reds than both live-action neighbors. Compare the same surface and the black floor on all three scopes, adjust the insert, then check the exported cut. For a color plan before capture, use Palette Continuity.

## Validation and handback

For each cut, report version, timecode, affected clip, anchor frame, evidence, proposed fix and retest result. Mark the export check pending if the export is missing.

## Troubleshooting

If the entire clip drifts on a different display, verify tags and display settings before requesting per-shot corrections.

## Limitations

Inspect available media within its access permissions. A revised master or external share needs the applicable approval.
