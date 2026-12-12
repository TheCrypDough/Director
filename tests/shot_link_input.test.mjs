import test from "node:test";
import assert from "node:assert/strict";
import {shotLinksFromText, droppedShotLinks} from "../static/shot-link-input.js";

const root = "https://shotdeck.com/shots?";
const link = root + "shotId=AB12cd34";
const second = root + "shotId=AB12CD34";

test("filtered shot addresses drop search details and retain case-sensitive ID order", () => {
  const filtered = root + "movie=1234~Test+Film&shotId=AB12cd34&other=private#fragment";
  assert.deepEqual(shotLinksFromText(filtered + "\r\n" + second + " " + link), [link, second]);
  const transfer = {"text/uri-list": "# public comment\r\n" + filtered + "\r\n" + second, "text/plain":"ignore"};
  const drop = () => droppedShotLinks({getData: key => transfer[key]});
  assert.deepEqual(drop(), [link, second]);
  transfer["text/uri-list"] = "";
  transfer["text/plain"] = second;
  assert.deepEqual(drop(), [second]);
});

test("refuse an invalid batch as a whole and never echo private values in errors", () => {
  for (const bad of ["", "http://shotdeck.com/shots?shotId=AB12CD34", "https://shotdeck.com@other.test/shots?shotId=AB12CD34",
    "https://shotdeck.com/other/../shots?shotId=AB12CD34", root + "movie=1234", root + "shotId=short",
    link + "&shotId=AB12cd34", link + "&shot%49d=AB12cd34", link + "%2F", link + "%00", link + "\\private",
    "javascript:private", link.replace(".com", ".com.example.com")]) {
    assert.throws(() => shotLinksFromText(bad ? link + "\n" + bad : bad), error => !error.message.includes("private"));
  }
  assert.throws(() => shotLinksFromText((link + "\n").repeat(201)), /200/);
  assert.throws(() => shotLinksFromText(link + "&note=" + "x".repeat(262144)), /fewer/);
});
