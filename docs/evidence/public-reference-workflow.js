// Authored requirement model, NOT ShotDeck source code or a captured application.
// Source: https://community.shotdeck.com/introducing-the-all-new-shotdeck/
// Published 2026-11-18; read 2026-12-01 UTC. No account or catalog access.
export const publishedWorkflow = Object.freeze({
  search: ['natural language', 'filmmaking filters'],
  clips: ['thumbnail preview', 'detail trim', 'MP4 and GIF export', 'camera movement filters'],
  discover: ['curated collections', 'titles and filmmakers', 'recent additions'],
  organize: ['favorites', 'deck folders', 'multi-select', 'PDF formatting'],
  share: ['public view-only deck links'],
  mobile: ['iOS and Android access']
});

export function referenceWorkflow() {
  return ['discover', 'search', 'inspect', 'collect', 'organize', 'export or share'];
}
