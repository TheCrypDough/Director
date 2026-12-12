// Browser links carry movie, sort and search state. Keep only the exact shot identity.
export function shotLinksFromText(text) {
  if (typeof text !== "string" || !text.trim()) throw Error("Paste a ShotDeck shot link first.");
  if (text.length > 256 * 1024) throw Error("Paste fewer links or remove long search filters.");
  const lines = text.trim().split(/\s+/);
  if (lines.length > 200) throw Error("Save up to 200 shot links at a time.");
  return [...new Set(lines.map((line, index) => {
    const invalid = () => Error("Link " + (index + 1) + " needs the address of an open ShotDeck shot.");
    if (!/^https:\/\/shotdeck\.com\/shots\/?\?/i.test(line) || /[\\\x00-\x1f]/.test(line)) throw invalid();
    const url = new URL(line);
    const ids = url.searchParams.getAll("shotId");
    if (url.pathname.replace(/\/$/, "") !== "/shots" || ids.length !== 1 ||
        !/^[A-Za-z0-9]{8,32}$/.test(ids[0])) throw invalid();
    return "https://shotdeck.com/shots?shotId=" + ids[0];
  }))];
}

export function droppedShotLinks(transfer) {
  const uris = transfer.getData("text/uri-list").split(/\r?\n/).filter(line => !line.startsWith("#")).join("\n");
  return shotLinksFromText(uris.trim() || transfer.getData("text/plain"));
}
