"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const context = vm.createContext({});
const source = path.join(__dirname, "../afanasy/browser/image_lab/worker_panel.js");
vm.runInContext(fs.readFileSync(source, "utf8"), context);

test("ordinary jobs list only observed workers at each capacity", () => {
    assert.equal(context.observedWorkers({attempts: []}, {}, true).length, 0);
    for (const count of [1, 2, 4, 8]) {
        const attempts = Array.from({length:count}, (_, i) => ({
            worker:"image-render-"+i, job:{key:"job"}, start:{tile:i, pid:i+100},
        })).reverse();
        const rows = context.observedWorkers({attempts}, {}, true);
        assert.deepEqual(Array.from(rows, row => row.pid), Array.from({length:count}, (_, i) => i+100));
    }
});

test("declared trial capacity is preserved for weighted scheduling", () => {
    const rows = context.observedWorkers({attempts:[]}, {trial:"8-weighted"}, false);
    assert.equal(rows.length, 8);
    assert.equal(new Set(rows.map(row => context.workerStyle(row.worker).color)).size, 8);
});
