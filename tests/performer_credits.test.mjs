import test from "node:test";
import assert from "node:assert/strict";
import {readCredits, writeCredits} from "../static/performer-credits.js";

test("only explicit people are separated from subject tags", () => {
  const tags = ["The artist", "Performer: René A.", "Outdoors, dusk", "performer:Jo Park, Jr."];
  const {subjects, performers} = readCredits(tags);
  assert.deepEqual(subjects, ["The artist", "Outdoors, dusk"]);
  assert.deepEqual(performers.map(p => p.name), ["René A.", "Jo Park, Jr."]);
  assert.deepEqual(writeCredits(subjects.join(", "), "René A.\nJo Park, Jr.", tags), tags);
  assert.deepEqual(writeCredits(subjects.join(", "), "Jo Park, Jr.", tags),
    ["The artist", "Outdoors, dusk", "performer:Jo Park, Jr."]);
});

test("line breaks separate appearances, duplicate names and blanks collapse", () => {
  assert.deepEqual(writeCredits("Stage, rainy", "Nina Ray\r\n\nK. Lee \n nina ray\n"),
    ["Stage", "rainy", "Performer: Nina Ray", "Performer: K. Lee"]);
  assert.deepEqual(writeCredits("", "", ["Performer: Nina Ray"]), []);
});

test("the tag storage limits never silently drop a performer", () => {
  assert.throws(() => writeCredits("", "a".repeat(70)), /69 characters/);
  assert.throws(() => writeCredits(Array.from({length:40}, (_, i) => i).join(","), "Jay"), /40 subjects/);
  assert.equal(writeCredits("", "A".repeat(69))[0].length, 80);
});
