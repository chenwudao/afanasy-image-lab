"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const context = vm.createContext({});
const source = path.join(__dirname, "../afanasy/browser/image_lab/worker_panel.js");
vm.runInContext(fs.readFileSync(source, "utf8"), context);

test("canvas keeps worker assignments and marks the last completed tile per worker", () => {
    for (const count of [1, 2, 4, 8]) {
        const attempts=Array.from({length:count+1},(_,tile)=>({
            worker:"image-render-"+(tile%count),tile,start:{pid:100+tile},attempt:1,commit:{},
        }));
        const tiles=context.tileWorkers(attempts,null,"job",new Set(attempts.map(a=>a.tile)),false);
        assert.equal(tiles.size,count+1);
        assert(!tiles.get(0).latest);
        assert(tiles.get(count).latest);
        assert.equal(new Set(attempts.map(a=>context.workerStyle(a.worker).color)).size,count);
    }
});

test("canvas shows newly dispatched tiles for the current job only", () => {
    const snapshot=["job","other"].map((key,tile)=>({key,tile,worker:"image-render-1",state:"dispatched",attempt:1}));
    const tiles=context.tileWorkers([],snapshot,"job",new Set(),true);
    assert.equal(tiles.size,1);
    assert.equal(tiles.get(0).worker,"image-render-1");
});
