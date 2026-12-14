"use strict";

const workerPalette = ["#17659e", "#6942a6", "#177765", "#9b5a12", "#96516f", "#41632c", "#74543c", "#405385"];
const workerLabels = {
    idle:"空闲", paused:"已暂停派发", offline:"离线", busy:"占用中", dispatched:"等待启动", running:"计算中",
    finishing:"等待提交", done:"已提交", failed:"异常退出", recorded:"已记录", unobserved:"未参与",
};

function workerStyle(name) {
    const numbered = /^image-render-(\d+)$/.exec(name);
    if (!numbered) return {label:name, color:"#536575", badge:""};
    const number = Number(numbered[1]) + 1;
    return {label:"执行端 " + number, color:workerPalette[(number-1)%workerPalette.length], badge:"W"+number};
}

function attemptPhase(item, live) {
    if (item.commit) return "done";
    if (item.failure || (item.end && item.end.state !== "exit-0")) return "failed";
    if (!live) return "recorded";
    return item.end ? "finishing" : "running";
}

function tileWorkers(attempts, snapshot, jobKey, done, live) {
    const tiles = new Map();
    const latest = new Map();
    for (const item of attempts) {
        if (item.commit && done.has(item.tile)) latest.set(item.worker,item.tile);
        tiles.set(item.tile,{worker:item.worker, state:attemptPhase(item,live), pid:item.start.pid, attempt:item.attempt});
    }
    for (const row of snapshot || []) {
        if (row.key === jobKey && row.state === "dispatched" && !done.has(row.tile)) {
            const known = tiles.get(row.tile);
            if (!known || known.attempt < row.attempt) tiles.set(row.tile,row);
        }
    }
    for (const tile of latest.values()) {
        if (tiles.get(tile)?.state === "done") tiles.get(tile).latest = true;
    }
    return tiles;
}
