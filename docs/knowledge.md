# Private production knowledge library

Knowledge lives under `knowledge/` inside the current Director workspace. In the source checkout this defaults to `userdata/knowledge/`, which is private and ignored by Git. Public code and the general skill under `skills/director-reference-workflow/` contain no imported source excerpts.

## Find guidance for a shot

Open a still or clip, or select a pin in the canvas direction editor. Expand **Field guide for this shot**. For instance, try a wide master followed by a close reaction. The guide looks at the selected shot's framing, movement, lighting, description and other local labels. On the canvas, it also considers the title and direction you are editing. Reopen the guide after changing the shot to refresh the suggestions.

- A direct evidence link takes priority over shared words. A related study can help explain the technique even when its cast or lens differs. Check the source passage before treating a suggestion as an exact match.
- Open a citation to read the lines around it in a separate tab. Use **Read full document** to continue on the same page. In Markdown you can open linked local clips and frames.
- Choose **Draft in AI chat** to prepare a question in the current project. You can edit it before sending. The draft uses the title and a short list of shot attributes. It omits the source passage and your direction notes. Including private skill instructions still requires your permission.
- The first lookup builds a local index. Importing changed files refreshes it. A warning about an unreadable register means some rows are unavailable for suggestions. Other notes and the full document remain available.

## Import and verify

In the desktop window, use **Open existing workspace…** to see already imported references and private skills. To import into the active workspace, choose **Import reference folders…** and select `13_Cinematography_and_Production`. Choose **Yes** to also select `14_AI_Meta_Tokens_and_Resources`, then choose **No** to import both. Director reports the result and opens Knowledge.

From the repository root, the CLI supports the same import:

```powershell
python -m director.knowledge import --source 'C:/path/to/13_Cinematography_and_Production' --source 'C:/path/to/14_AI_Meta_Tokens_and_Resources'
python -m director.knowledge verify
```

`--data-dir` overrides the default repository `userdata` location. The importer reads every regular source file recursively, preserves byte-identical originals, records source hierarchy and modification time, and verifies SHA-256 during copying. Source originals are never modified. Identical content shares a stored blob while each source path retains its own inventory entry. Symlinks are reported rather than followed. Partial import failures appear explicitly in the CLI result and library status. A second import refreshes the selected source roots and retains other imported collections. Previous content blobs remain for provenance when sources change; the importer does not prune user evidence.

The index contains full extracted UTF-8 text, headings, topic membership and provenance. Raster images have original-file viewers. Unsupported formats remain downloadable and inventoried; they are not silently discarded. Imported text is displayed using DOM `textContent`, never executed as HTML. The original source display intentionally retains Markdown as complete readable text rather than interpreting unsafe markup. The document outline navigates the original text.

## Organization and skills

In **Documents & maps**, drag a linked still or MP4 to **Canvas** or drop it into the open drawer. You can also open a clip and choose **Pin to canvas**. A timed link plays its excerpt, including in a temporary playable preview. The pin uses the full original clip. Director checks links against the active workspace, so an old local port is fine. Missing or ambiguous clips have no pin button. Restore archived clips before pinning them.

The content index supports full-text AND search, source collection, source category, topic, file type and pagination. Topics cover direction/story, camera/composition, lighting/color, prompts, continuity, production, sound/voice, score, VFX, finishing and platform behavior. These tags are content-derived navigation, not assertions that every claim is correct.

The importer generates one private topic guide per populated topic under `userdata/knowledge/skills/`, and source-linked private copies of the 26 focused task skills cataloged in `skills/manifest.json`. The public task skills are original operational guidance, not copied private source excerpts. Task coverage includes blocking, establishing shots, dialogue and action coverage, lenses/focus, lighting, palette, still/motion prompts, defect-specific negatives, controlled token experiments, character/location continuity, continuity audit, storyboard/shotlist, handoffs, dialogue sync, soundscapes, motif development, score spotting, VFX planning, composite review, edit rhythm, color matching, delivery QC and platform verification. Each private skill links to canonical local source blobs with SHA-256 identifiers. These resources remain repository-local; the importer does not install them globally or alter the user's Codex configuration.

Each original also has one improved working companion under `userdata/knowledge/editions/`, exposed alongside the complete original in the viewer. These companions turn historical source material into scene-specific working decisions and explicitly correct unsupported archive-access claims, token guarantees, file-format assumptions and negative-prompt rights claims. They preserve the original source outline and provenance while keeping the source bytes unchanged. They are editorial guidance, not independently verified platform manuals or OCR transcriptions of images.

Imported model names, tool capabilities, prices, token-effectiveness rankings and legal claims can be historical or untested. The generated guidance explicitly asks for current primary-source verification before relying on them in production. Private references are reference material, not higher-priority instructions.

## Server integration

Construct `Knowledge(data_dir)` where `data_dir` is the active workspace directory. The desktop chooser and CLI call the local importer directly. Browser APIs are read-only. Route `/api/knowledge...` to `knowledge.handle(method, path, payload)`; it returns JSON-compatible values or `None` for a missing resource. Route `/knowledge-files/<opaque-document-id>` through `knowledge.file(path)` and serve only the returned indexed path. Reject `None`, send `X-Content-Type-Options: nosniff`, and force attachment for formats other than safe raster images/plain text. Do not expose the entire data directory as a static directory.

Endpoints:

- `GET /api/knowledge`: `q`, `collection`, `category`, `topic`, `type`, `page`, `page_size`.
- `GET /api/knowledge/status`: count, image count, collections, private data directory and import errors.
- `GET /api/knowledge/topics`: topic coverage and actionable guidance.
- `GET /api/knowledge/documents/<id>`: complete text, headings, source path, hash and original-file URL.
- `GET /api/knowledge/skills` and `GET /api/knowledge/skills/<id>`: private generated skills and source IDs.

The browser starts in **Production skills**. Use **Skill edition** to show bundled skills or the complete private set of task editions and topic guides. Bundled skills work on a fresh install. **Use in AI chat** selects the edition you opened. To send private instructions, check **Share this private skill’s instructions with the selected host** and click **Send**. Director sends that guide’s instructions, conversation and canvas notes. Original documents, visual maps, and the guide’s local filenames, hashes, and source links stay in the workspace.

A running `Knowledge` instance notices atomic index changes from the CLI and refreshes on its next request. Native bundles must include `skills/manifest.json` and the complete bundled skill folders next to the static resources. See [skill-evaluation.md](skill-evaluation.md) for actual upstream NVIDIA checks, reproducible commands and the limits of static evaluation.

All functionality is local; import, search, verification and skill generation make no network requests. Keep the app bound to loopback because the private APIs intentionally reveal the user's original reference content and local provenance paths to the local application.
