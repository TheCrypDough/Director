// Keep named appearances separate from general tags in the editor. The
// existing tag format carries them through import, facets and portable decks.
const prefix = "Performer: ";

function performerName(tag) {
  const match = /^performer:\s*(.+)$/i.exec(tag);
  return match ? match[1].trim() : "";
}

export function readCredits(tags = []) {
  const subjects = [], performers = [];
  for (const tag of tags) {
    const name = performerName(tag);
    if (name) performers.push({name, tag});
    else subjects.push(tag);
  }
  return {subjects, performers};
}

export function writeCredits(subjectText, performerText, previous = []) {
  const {subjects, performers} = readCredits(previous);
  const unchanged = subjects.join(", ") === subjectText;
  const tags = unchanged ? subjects : subjectText.split(",").map(tag => tag.trim()).filter(Boolean);
  const original = new Map(performers.map(({name, tag}) => [name, tag]));
  const names = performerText.split(/\r?\n/).map(name => name.trim()).filter(Boolean);
  if (unchanged && names.join("\n") === performers.map(p => p.name).join("\n")) return previous;
  const unique = new Set();
  for (const name of names) {
    const key = name.toLowerCase();
    if (unique.has(key)) continue;
    unique.add(key);
    const credit = original.get(name) || prefix + name;
    if (Array.from(credit).length > 80) throw Error("Use up to 69 characters for each performer name.");
    tags.push(credit);
  }
  const result = [...new Set(tags)];
  if (result.length > 40) throw Error("Use up to 40 subjects and performers combined.");
  return result;
}
