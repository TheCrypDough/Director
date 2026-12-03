"""Authored workflows for the private field guide's production topics."""

TOPIC_SKILL_METADATA = {
    'direction': (
        'Dramatic Beats and Blocking',
        'Use when a scene turn, shift in audience point of view, or actor movement needs a staging decision before coverage.',
        'Produce a rehearsal plan that names the turning action, the audience revelation, and each performer’s marks.',
    ),
    'cinematography': (
        'Camera Placement and Focus',
        'Use to select camera distance, height, focal length, framing, and focus for a shot with known subject marks.',
        'Produce a camera plan with start and end frames, sightlines, and focus targets for the delivery crop.',
    ),
    'lighting': (
        'Lighting and Palette Plan',
        'Use to plan a lighting or palette arc before capture or diagnose an on-set white-balance, exposure, or source-direction mismatch.',
        'Produce a lighting plan and reference frames that show the intended palette, contrast, and scene-to-scene changes.',
    ),
    'prompts': (
        'Visual Prompt Design and Testing',
        'Use to draft a still or motion prompt from an approved composition, resolve conflicting clauses, or test one wording change.',
        'Produce a shot prompt or a controlled comparison with the setting and the visible acceptance criterion recorded.',
    ),
    'continuity': (
        'Story State and Cut Continuity',
        'Use when story chronology, wardrobe, props, eyelines, or screen direction may break across adjoining takes.',
        'Produce a continuity record that locates each mismatch at a cut or story beat and identifies the evidence for correction.',
    ),
    'production': (
        'Production Dependencies and Handoffs',
        'Use to turn a brief into a dependency-ordered plan, identify readiness blockers, or prepare an approved handoff.',
        'Produce a handoff plan with the input, outgoing and receiving owners, acceptance evidence, and remaining dependencies.',
    ),
    'sound': (
        'Dialogue, Ambience, and Sound Edits',
        'Use to prepare or review dialogue edits, room tone, ambience, and spot effects against picture and visible sync points.',
        'Produce a timecoded sound edit or cue list with decisions about sync, intelligibility, and acoustic perspective.',
    ),
    'score': (
        'Music Spotting and Cue Review',
        'Use to decide music entrances, exits, motifs, or deliberate silence against dramatic beats and the scene mix.',
        'Produce timed music cues and evidence of what each cue contributes when auditioned in context.',
    ),
    'vfx': (
        'VFX Method and Composite Review',
        'Use to choose an in-camera or compositing method for a shot, specify needed plates, or diagnose an integration defect.',
        'Produce an effect method and plate requirements, or a composite diagnosis tied to a frame and observable defect.',
    ),
    'finishing': (
        'Locked-Picture Conform and Delivery QC',
        'Use to reconcile a locked cut with its approved reference or check a master export and derivatives against delivery specs.',
        'Produce a conform or delivery record that identifies the reviewed output and timecodes any defect that blocks acceptance.',
    ),
    'tools': (
        'Production Tool Capability Verification',
        'Use to verify an input, model control, render limit, or output feature on the exact interface planned for production.',
        'Produce a dated capability record with the model or runtime, source or observed test, and unresolved dependencies.',
    ),
}

TOPIC_SKILL_GUIDES = {
    'direction': """## Prerequisites

Use the current scene pages, character relationships, and any approved blocking or performance decisions.

## Instructions

1. Write the objective, obstacle, and turning action as three observable beats. Identify who knows what at each beat.
2. Choose whose experience leads the scene. Assign one audience revelation to each staging change, such as an entrance, a withheld reaction, or a transfer of attention.
3. Give each performer a playable action. Mark the starting position, the move that changes the relationship, and the final positions.
4. Rehearse the turning action in a wide view. Add coverage for a revelation or decision that the wide leaves unreadable.

## Examples

- "Where does the apprentice take charge?" In the bakery scene, move the keys into her reach after she explains why she arrived early. Hold on her hesitation before revealing that the owner has let go.
- "We learn the inspector has been listening too early." Place the inspector just outside the entrance and stage a short reveal after the confidential remark.
- "The farewell scene feels static." Have the traveler begin near the door and step back toward the table only when the other person uses the old nickname.

## Validation

A viewer can identify who gained control and name the gesture that signaled the change.

## Troubleshooting

If independent viewers place the turn at different moments, rehearse the decisive gesture with fewer competing movements and compare the readings.

## Limitations

Treat the staging as a rehearsal proposal until the director and performers settle it. Use Camera Placement and Focus when the actor marks are set and the question is how to frame them.""",
    'cinematography': """## Prerequisites

Collect the delivery aspect ratio, camera format, available lenses, floor dimensions, and planned actor marks.

## Instructions

1. Sketch camera and subject positions. Choose distance and height for the intended foreground-to-background relationship, then pick a focal length for the frame size.
2. Mark start and end compositions for moving coverage. Record focus targets and whether each one holds, racks, or leaves the usable range.
3. Check subject clearance and background alignment at both marks. Keep a frame grab from the actual viewing crop.

## Examples

- "The customer's shoulder hides the tailor's hands." Shift the camera sideways, then choose the lens that keeps both hands and the work surface in frame.
- "Can the wide still show the door in the vertical cut?" Check the actual crop from the start and end marks and move the camera if the door leaves the frame.
- "The opening rack loses both subjects." Measure the two focus marks, rehearse one pull, and check the first and last sharp frames.

## Validation

The reference frames preserve the required sightline, hold the intended focus subject, and fit the delivery crop at both ends of any move.

## Troubleshooting

If a wider lens overstates foreground scale, shift the camera position and adjust focal length to recover framing.

## Limitations

Publish focal length and focus measurements only when the camera format, lens and physical setup are known. Use Dramatic Beats and Blocking when the actor marks or audience revelation still need a decision.""",
    'lighting': """## Prerequisites

Identify the practical sources, scene time, exposure baseline, camera profile, and surfaces whose color must remain recognizable.

## Instructions

1. Sketch where the dominant light comes from and what interrupts or reflects it. Choose the side of the face or object that needs detail.
2. Capture a reference with the white balance and exposure settings recorded. Use the intended viewing transform to compare highlights and shadow detail.
3. For a palette transition, choose reference frames at its start and end. Record the surface that should stay consistent and the beat where the color change starts.
4. For reverse coverage, match source direction and highlight behavior. Adjust local fill or flagging if the subject moves into a different reflectance or background.

## Examples

- "The skylight obscures the porcelain glaze." Use a pale bounce for the shaded side and flag the reflection covering the surface.
- "Plan a cool-to-warm palette for the end of the night shift." Set the blue window as the anchor before dawn. Introduce warm table light when the crew sits down and keep the blue work jackets recognizable in both states.
- "The reverse makes white paper look green." Compare the neutral reference and white-balance settings in both angles under the same viewing transform, then check for a nearby green bounce.

## Validation

Matching shots are consistent with the mapped source position, and the protected surface retains useful detail in both angles.

## Troubleshooting

If lamps shift hue while dimming, compare a stable lamp level with diffusion or distance adjustments under the same camera settings.

## Limitations

Treat color temperature and exposure values from a visual reference as estimates unless the capture settings or measurements are supplied. Use Color Match Review for a discontinuity between already graded shots. Use Locked-Picture Conform and Delivery QC to check whether the exported master preserves an approved grade.""",
    'prompts': """## Prerequisites

Start with an approved composition, reference constraints, the target output format, and a visible defect or behavior to test.

## Instructions

1. Describe a still by its subject, pose, camera position, frame geometry, and light. For motion, add the starting state, one primary action, and the ending state.
2. Resolve conflicting clauses before submitting. Write a defect-specific exclusion only when the chosen interface supports it.
3. Create a baseline and change one instruction at a time. Keep references and available sampling controls fixed and evaluate the visible change against the same criterion.

## Examples

- "The lid floats off the rim in the final frame." Compare the current prompt with a variant that specifies where the lid makes contact, using the same input image.
- "Write a still prompt for a square bakery portrait." Describe the baker's pose, counter geometry, camera height, and one window light before specifying the square frame.
- "The instructions say locked camera and dolly in." Match the shot to the approved stationary frame and express movement through the baker's approach.

## Validation

Keep the baseline and revision, their settings, and the frames showing whether the stated change occurred.

## Troubleshooting

If results vary widely with identical inputs, compare several paired runs and record how often the defect recurs.

## Limitations

Treat a successful prompt as evidence for the tested shot and settings. Recheck it when the behavior matters in a different setup. Use Production Tool Capability Verification when the format, supported controls, or reference limits are still unknown.""",
    'continuity': """## Prerequisites

Use the approved story chronology, chosen takes, geography sketch, and wardrobe or prop reference frames.

## Instructions

1. Create a state row for each beat. Record who is present, what has changed since the previous beat, and which identifiers carry forward.
2. Inspect adjoining frames across the cut for actor positions, direction of travel, prop state, and eyelines. Compare only the state relevant to the story moment.
3. Mark each difference as a recorded change, a mismatch to repair, or a missing view. Log the exact shot boundary and the smallest correction.

## Examples

- "Did the florist's coat change between shots?" Locate the stairwell and landing takes and check for a recorded unbuttoning action before proposing an insert.
- "The entrance reads like the opposite end of the hall." Compare the exit direction and the next eyeline against the geography sketch and flag the exact cut.
- "Which version of the tabletop belongs in the flashback?" Use story chronology and the reference still for that beat to identify where the framed photograph first appears.

## Validation

Each flagged mismatch cites both shots or a locked reference, and each intentional change has a point in the chronology where it occurs.

## Troubleshooting

When shooting order and story order differ, sort by story beat and inspect the cut boundaries in that order.

## Limitations

Assign unverified status to unseen transitions until an adjacent frame or approved continuity record resolves them. Use Dramatic Beats and Blocking to decide the character's intended movement before there are takes to compare.""",
    'production': """## Prerequisites

Gather the current brief and its approval status, available resources, decision owners, delivery milestone, and the current shot list if one exists.

## Instructions

1. Break the sequence into handoffs. For each one, name its required input and output. Queue execution only after the brief and required approvals are recorded.
2. Order the work by dependency. Mark approvals and access or asset needs at the first step that depends on them.
3. Define a receipt for each handoff, such as approved boards with shot IDs, reviewed plates, or a dated export with its delivery check.
4. Name who delivers the artifact and who accepts it. Move the active blocker into the handoff summary and keep any approved fallback beside the affected task.

## Examples

- "What can editorial start while packaging artwork is pending?" Assign the graphic approval to the art owner and assemble the shots that have no label dependency.
- "Turn this draft brief into a work queue." Record dependencies and acceptance evidence in the plan. Hold execution at the pending scope approval and queue only eligible work after approval.
- "Who takes the window replacement next?" Send the reviewed plate and frame range from editorial to the compositor, with a reviewed render as the return receipt.

## Validation

Each next owner can identify what to open, which version is current, and what evidence will mark their task complete.

## Troubleshooting

When a handoff is stuck, find the earliest missing receipt in the dependency chain and assign its owner and next decision.

## Limitations

Track third-party bookings and approvals as open until their owners confirm them. Use the craft guide for decisions still owed by a department, such as choosing the source treatment for a VFX shot.""",
    'sound': """## Prerequisites

Work from the current picture version, approved dialogue, any existing location recordings, and the intended listening environment.

## Instructions

1. Map spoken lines, foreground actions, and background beds to picture time. Mark syllables or movements with a visible sync point.
2. Create an intelligible dialogue pass first. Preserve breaths and room perspective around edits, and use matching tone over gaps.
3. Place spot effects and ambience by distance and camera perspective. Audition transitions and dialogue passages at normal playback level.

## Examples

- "The ratchet arrives before the wrist moves." Place it at the visible click, reduce the compressor under the line, and carry matched workshop tone across the cut.
- "Patch a clipped word in the empty library." Replace the syllable with a matching alternate take and retain the breath and room perspective at the join.
- "The lobby feels abruptly dead after the reverse." Carry the room bed under both angles and lower the reception bell as the camera moves away.

## Validation

Dialogue remains intelligible in context, key effects align at their visible points, and cuts preserve believable space.

## Troubleshooting

When a line drifts over a take, compare sync at the first and last words and check for a frame-rate or timing mismatch before moving individual clips.

## Limitations

Confirm audible balance by reviewing the actual mix. A cue list records placement intent. Use Music Spotting and Cue Review to choose a motif, and Locked-Picture Conform and Delivery QC for delivered channel or loudness checks.""",
    'score': """## Prerequisites

Use the approved cut, dramatic turns, spoken passages, and any established music palette or motif.

## Instructions

1. Mark cue entry, exit, and one internal event that music should support. Note intervals where dialogue, sound effects, or silence carry the beat.
2. Assign each cue a job, such as anticipating a decision, holding tension through a pause, or releasing it after the reveal. Choose instrumentation and movement for that job.
3. Spot-check one cue in the scene mix, then mute only the score while keeping dialogue and effects at the same levels. Record which beat becomes clearer or less readable with music.

## Examples

- "When should the piano scene first get music?" Enter a repeating low note after the student recognizes the handwriting. Let the lid click carry the transition alone.
- "The departure motif swallows the last line." Move the fuller entrance past the final word and compare the cue with only the music muted.
- "Connect the solo walk and first rehearsal musically." Retain the phrase from the walk in the rehearsal cue and give it a new rhythm when the rest of the group enters.

## Validation

The cue aligns with the marked event, leaves speech clear, and serves a stated dramatic purpose when auditioned in context.

## Troubleshooting

If the music telegraphs a turn too early, move its entrance past the first visible reaction and compare the cut.

## Limitations

Record music that is still a temporary reference and confirm clearance before final use. Use Dialogue, Ambience, and Sound Edits for speech cleanup, room tone, and spot effect placement.""",
    'vfx': """## Prerequisites

Collect the shot design, target frame range, object dimensions or reference scale, and any camera or lighting references. Use the source plate when footage exists and a rehearsal frame when planning before capture.

## Instructions

1. Identify which geometry, motion, and occluding edges need integration. Choose an in-camera element when the set can provide the necessary appearance and contact, or a composite when the element must be created or replaced after capture.
2. Specify what the method needs. Request a clean plate or tracking reference before capture when perspective or occlusions are hard to reconstruct.
3. Use a representative frame to align perspective, contact shadow, foreground overlap, defocus, and grain with the plate.
4. Review the composite over the full visible range. Check tracking at the beginning, end, and the frame where foreground overlap is most demanding.

## Examples

- "Can we make the painted shop sign in camera?" Use the physical sign when the shape and position are approved and the window reflection is important.
- "The cafe branding changed after the shoot." Replace the sign in the plate, preserve the window reflection, and use a foreground matte for the hanging plant.
- "The added poster follows the wall until the corner." Compare the frames where the drift starts with the original plate and check tracker points and lens-distortion treatment.

## Validation

The element stays attached to its surface, falls behind the correct foreground objects, and matches the plate's sharpness and lighting.

## Troubleshooting

If corners swim at the shot edge, check that the tracking process and final render use a consistent lens-distortion treatment.

## Limitations

A successful reference frame establishes appearance at one instant. Moving shots require sequence review. Use Lighting and Palette Plan when the target is a shot-wide exposure, white-balance, or source-direction adjustment.""",
    'finishing': """## Prerequisites

For conform, collect the locked timeline and approved reference cut. For delivery QC, collect the exported master, delivery sheet, and applicable final picture, mix, and caption references.

## Instructions

1. For conform, compare the locked timeline with the approved reference. Inspect frame boundaries around transitions, speed effects, trims, and graphics, then log or resolve discrepancies.
2. For delivery QC, inspect the available master for the specified frame size, frame rate, duration, channel layout, and required captions. Play it through to the final frame. If the export is missing, mark delivery QC pending and report any conform work independently.
3. Record the reviewed timeline or output version, test conditions, and any timecoded defect. Give conform, delivery picture, sound, metadata, and captions separate dispositions where applicable.

## Examples

- "Conform the locked festival cut. The final mix arrives tomorrow." Compare the approved reference and current timeline at dissolves and speed changes. Record the conform result and leave delivery QC pending the master.
- "The vertical ad's title overlaps the caption." Log the time range from the small-screen preview, fix the title placement, and replay the replacement export.
- "The stereo file plays with missing dialogue." Check the delivered channels against the mix layout and listen to each channel at the flagged section before approving a replacement.

## Validation

Confirm the conform against the locked reference. Approve delivery only when the reviewed export matches its delivery sheet, has no open delivery-blocking defects, and can be identified by its version and checksum.

## Troubleshooting

If exports disagree with the approved reference near an effect, isolate the affected range on the timeline and compare the rendered and approved frames.

## Limitations

Approval covers the specific reviewed master. Check each derivative for its destination's requirements. Use Edit Rhythm for rough-cut pacing or cut points while editorial can still change timing.""",
    'tools': """## Prerequisites

Record the task's required inputs, output constraints, usage allowance, and the exact provider surface or local runtime available.

## Instructions

1. List the controls that the workflow depends on, including reference handling, duration, export format, and repeat controls. Check each against current documentation or the authorized live interface.
2. Mark each control supported, unavailable, or unconfirmed. Keep the interface, model version, and observation date with the result.
3. For a behavior that matters to delivery, define a bounded acceptance trial and record its settings and inspected output. Use the operator's existing authorization for spending and reference transfers.

## Examples

- "Can we use wardrobe and location images on the same request?" Check how many images the selected interface accepts and whether an authorized test retains both visual anchors.
- "Will this export contain editable audio tracks?" Confirm the actual export option and inspect a test deliverable for separate dialogue and effects tracks.
- "The help page lists a longer output than our screen." Compare the model version, account surface, and observed controls. Mark the longer duration unconfirmed for the route in use.

## Validation

Each required capability has a source or observed test result tied to the actual surface and model. Unresolved dependencies appear in the plan.

## Troubleshooting

When the interface and documentation differ, identify the version and surface for each observation and retest the exact route intended for production.

## Limitations

Keep vendor availability, limits, and costs dated. Revalidate them before committing a later production run. Use Visual Prompt Design and Testing when the relevant control is already verified and the question is which wording works for the shot.""",
}
