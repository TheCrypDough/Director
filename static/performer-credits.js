// Keep named appearances separate from general tags in the editor. The
// existing tag format carries them through import, facets and portable decks.
const prefix = "Performer: ";

function performerName(tag) {
  const match = /^performer:\s*(.+)$/i.exec(tag);
  return match ? match[1].trim() : "";
}

export function readCredits(tags = []) {
  const subjects = [], performers = [], collections = [];
  for (const tag of tags) {
    const name = performerName(tag);
    const collection = /^Collection: (.+)$/i.exec(tag)?.[1].trim();
    if (name) performers.push({name, tag});
    else if (collection) collections.push({name: collection, tag});
    else subjects.push(tag);
  }
  return {subjects, performers, collections};
}

export function writeCredits(subjectText, performerText, previous = [], collectionText) {
  const {subjects, performers, collections} = readCredits(previous);
  const unchanged = subjects.join(", ") === subjectText;
  const tags = unchanged ? subjects : subjectText.split(",").map(tag => tag.trim()).filter(Boolean);
  const lines = text => text.split(/\r?\n/).map(name => name.trim()).filter(Boolean);
  const names = values => values.map(p => p.name).join("\n");
  const groups = [
    [performers, lines(performerText), prefix, "performer"],
    [collections, lines(collectionText ?? names(collections)), "Collection: ", "collection"],
  ];
  if (unchanged && groups.every(([old, values]) => values.join("\n") === names(old))) return previous;
  for (const [old, values, label, kind] of groups) {
    const original = new Map(old.map(({name, tag}) => [name, tag]));
    const unique = new Set();
    for (const name of values) {
      const key = name.toLowerCase();
      if (unique.has(key)) continue;
      unique.add(key);
      const credit = original.get(name) || label + name;
      if (Array.from(credit).length > 80) throw Error(`Use up to ${80 - label.length} characters for each ${kind} name.`);
      tags.push(credit);
    }
  }
  const result = [...new Set(tags)];
  if (result.length > 40) throw Error("Use up to 40 subjects, collections and performers combined.");
  return result;
}
