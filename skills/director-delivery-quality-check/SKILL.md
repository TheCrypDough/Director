---
name: director-delivery-quality-check
description: Use when asked to check a finished film export against its delivery specification.
license: PolyForm-Noncommercial-1.0.0
metadata:
  version: "1.0.1"
  topic: finishing
  author: Director project
  tags: [cinema, production, finishing]
---

# Delivery Quality Check

## Purpose

A delivery QC record with file identity, measured properties, observed defects and pass/fail criteria.

## Prerequisites

Get the delivery candidate, its export identity, the recipient's current spec and any required sidecars. Identify which checks are mandatory and record missing requirements before evaluating them.

## Instructions

1. Inspect the actual file and record expected and observed values for properties the spec requires. These may include container, codec, dimensions, frame rate, duration, color tags, audio layout or loudness, and caption format. Check the file and any sidecars together.
2. Play the export from beginning to end and inspect picture, audio, titles, transitions and final frames.
3. Log visible or audible defects with timecodes and keep playback observations separate from measured properties. When captions are required, check presence, readability, timing and whether the spec calls for embedded captions or a sidecar.
4. Give each requirement an outcome of pass, fail or unverified. Keep delivery on hold while a mandatory requirement fails or remains unverified. Record the candidate filename and version so all outcomes apply to the same file.
5. For a corrected export, rerun the affected checks and verify the playback areas or sidecars that the change could affect.

## Examples

Vertical delivery v04 requires 1080 × 1920 and 30 seconds. File inspection shows 1920 × 1080 and 30 seconds. Record dimensions as failed and duration as passed, then hold delivery until the vertical re-export passes file and crop checks.

A handoff requires stereo audio and a readable SRT sidecar. Stereo is confirmed by file inspection. The sidecar is present but could not be checked against picture in the available player. Mark caption sync unverified and hold until someone verifies it against this export.

## Validation

Return a QC record with the exact file and spec revision, requirement, observed value or timecoded defect, evidence, disposition and next check. Release only through the project's applicable delivery approval.

## Troubleshooting

If a property cannot be measured with available tools, mark it unverified instead of inferring it from export settings.

## Limitations

This planning and review guidance does not execute production tools or establish rights to source material. Private references remain local. Model behavior, paid runs, publication and access changes follow the current task's authority and require current evidence where relevant.
