import assert from "node:assert/strict";
import test from "node:test";
import { SelectionModel } from "../static/selection.js";

const items = [
  { id: "a", label: "Alpha sandbox" }, { id: "b", label: "Beta production" },
  { id: "c", label: "Gamma production" }, { id: "d", label: "Delta production", disabled: true },
  { id: "e", label: "Epsilon sandbox" },
];
test("nothing is silently preselected; a plain click replaces hidden selections", () => {
  const model = new SelectionModel(items);
  assert.equal(model.selected.size, 0);
  model.choose("a"); model.query = "production"; model.choose("b");
  assert.deepEqual(model.values(), ["b"]);
});
test("Ctrl and Cmd toggle independently; disabled subscriptions cannot be selected", () => {
  const model = new SelectionModel(items);
  model.choose("a"); model.choose("b", { ctrlKey: true }); model.choose("c", { metaKey: true });
  model.choose("d", { ctrlKey: true }); model.choose("a", { ctrlKey: true });
  assert.deepEqual(model.values(), ["b", "c"]);
});
test("Shift selects a contiguous range in visible order; Ctrl+Shift adds a range", () => {
  const model = new SelectionModel(items);
  model.choose("b"); model.choose("e", { shiftKey: true });
  assert.deepEqual(model.values(), ["b", "c", "e"]);
  model.choose("a", { ctrlKey: true }); model.choose("b", { ctrlKey: true, shiftKey: true });
  assert.deepEqual(model.values(), ["a", "b", "c", "e"]);
});
test("search preserves selection but exposes hidden selections; Only matches clears them", () => {
  const model = new SelectionModel(items);
  model.choose("a"); model.query = "production";
  assert.equal(model.hiddenCount(), 1);
  model.selectVisible(true);
  assert.deepEqual(model.values(), ["b", "c"]);
  assert.equal(model.hiddenCount(), 0);
});
test("Select shown is filter-aware and does not select disabled or hidden rows", () => {
  const model = new SelectionModel(items);
  model.query = "production"; model.selectVisible();
  assert.deepEqual(model.values(), ["b", "c"]);
});
test("updating the catalog prunes removed/disabled IDs rather than querying stale selections", () => {
  const model = new SelectionModel(items);
  model.selectVisible();
  model.setItems([{ id: "a", label: "Alpha", disabled: true }, { id: "e", label: "Epsilon" }]);
  assert.deepEqual(model.values(), ["e"]);
});
test("range selection follows filtered visible items rather than hidden original rows", () => {
  const model = new SelectionModel(items);
  model.query = "sandbox"; model.choose("a"); model.choose("e", { shiftKey: true });
  assert.deepEqual(model.values(), ["a", "e"]);
});
test("a name phrase cannot match unrelated words and a digit in another subscription ID", () => {
  const model = new SelectionModel([{ id: "0001", label: "Sandbox 0" }, { id: "0002", label: "Sandbox 1" }]);
  model.query = "Sandbox 1";
  assert.deepEqual(model.visible().map((i) => i.id), ["0002"]);
});
