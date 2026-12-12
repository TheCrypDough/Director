# Community Reference Feed

Director checks [the public feed](https://raw.githubusercontent.com/TheCrypDough/Director/main/reference-feed/index.json) on each scheduled refresh once you add it in **Sources**. The library displays the frames under **All references** with the **Community reference feed** tag. The feed is opt-in and its frames carry their individual reuse terms.

## December 2026 selection

- *The Escapement* pairs the first and last frames of an 85 mm macro rack focus. Follow the two ruby bearings through the [five-second Blender animation](https://github.com/TheCrypDough/Director/releases/tag/v0.3.45).
- *Nine Lanterns* and *Where the Roads Meet* compare lateral tracking and a crane reveal. [Open the two-shot project](https://github.com/TheCrypDough/Director/releases/tag/v0.3.44) in Director to see the original movement. These four JPEGs are full-frame extractions from Director's published 24 fps animations. The lens settings are virtual, and the timecodes refer to the individual clips. They carry the projects' [PolyForm Noncommercial 1.0.0 license](../LICENSE).

- *Overgrown* contributes six 4K references from Blender Studio’s September 2026 teaser. The release covers the forest arch, pond insert, fishing two-shot, hedgehog reaction, wagon two-shot and meadow reveal. Director converted the six licensed press PNGs to JPEG without cropping or resizing. Credit is Blender Studio, CC BY 4.0. [Press frames and license](https://studio.blender.org/projects/overgrown/3f91a56b7515ca/?asset=8795) · [Teaser premiere](https://studio.blender.org/blog/overgrown-teaser-premiere/)
- *Singularity*, directed by Andy Goralczyk, contributes 4K stills from Blender Studio's original 2026 animated short. The JPEGs are unchanged from the press frame selection. Credit is `(CC) Blender Foundation | studio.blender.org`, CC BY 4.0. [Original press frames](https://studio.blender.org/projects/singularity/3f2aa6386d7788/?asset=8657) · [Project license](https://studio.blender.org/projects/singularity/pages/licensing/)
- The Artemis II selection includes capsule recovery frames from *First Contact*, the U.S. Navy documentary credited to Mass Communication Specialist 2nd Class August Clawson, and launch photography credited to NASA and the U.S. Space Force. Each frame records the credited source and exact playback position. The appearance of U.S. Department of War (DoW) visual information does not imply or constitute DoW endorsement. [Navy documentary](https://www.dvidshub.net/video/1010803/first-contact) · [DVIDS terms](https://www.dvidshub.net/about/copyright) · [NASA image use](https://www.nasa.gov/nasa-brand-center/images-and-media/)
- *Aerial View of McCloud Falls* contributes two frames showing backlight and high-angle geographic coverage. The U.S. Forest Service footage is credited to Andrew Avitt and Bob Doucette. [Original footage and rights](https://www.dvidshub.net/video/998732/aerial-view-mccloud-falls)

## Curating a release

Review the actual frames and use the name of their production. Pick cuts with distinct framing, light, subject placement or movement cues. Record the creator, official source, license, and shot type. Source approval covers each individual asset. A work-specific restriction can exclude logos or other content even when the production is openly licensed.

Add any new distribution JPEGs to `media/<production>/`. Preserve the source frame's aspect and record any JPEG conversion, tone mapping, or crop in the credit. Use a stable `community:<production>:<frame>` origin and record the file's SHA-256. Credit and reuse terms belong to the referenced frame. Director's software license applies to its code.

Put the newest records first in `index.json`. Once there are more than 100 records, move the older records into adjacent archive JSON pages and link each page using `next`. Keep stable origins and image paths, including when moving old records to a new page. Use the Pillow version pinned in `.github/workflows/reference-feed.yml` and run `python scripts/verify_reference_feed.py` after visual and source review. Connected libraries receive the new head during their usual scheduled refresh.
