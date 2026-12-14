"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const zlib = require("node:zlib");
const source = path.join(__dirname, "../afanasy/browser/image_lab/playback.js");
const playback = vm.runInNewContext(fs.readFileSync(source, "utf8")+";Playback");
const matrix = {rows:[{id:1,workload:{operation:"gray"}}],execution:{}};
const events = ["queued","started","committed"].map((state,i)=>({
    time_ms:1010+10*i,state,tile:0,pid:i===1?42:0,attempt:1
}));
const trial = {id:1,rep:1,epochMs:1000,trace:[{ms:40,mib:128}],
    rows:[{user:0,index:0,key:"test",route:{tiles:1},sent_ms:5,done_ms:35,events}]};

test("rewinding across jobs removes completion, PID and committed tiles",()=>{
    const record=playback.prepare({matrix,trials:[trial,{...trial,rep:2}]});
    const job=ms=>playback.at(record,ms).jobs[0];
    assert.equal(job(record.duration).state,"done");
    assert.equal(job(40).state,"waiting");
    assert.equal(job(32).committed,1);
    assert.equal(job(21).pid,42);
    assert.equal(job(21).committed,0);
    assert.equal(job(12).pid,null);
    assert.equal(job(12).state,"queued");
    assert.equal(job(6).state,"sending");
    assert.equal(job(0).events.length,0);
    assert.equal(events[0].time_ms,1010);
});

test("live and recorded trials use the same clock, including rejection and verification",()=>{
    const live={group:1,epochMs:1000,jobs:[...trial.rows,{user:1,index:1,state:"waiting"},
        {user:2,index:2,state:"rejected",rejected:true,sent_ms:5,done_ms:30}],elapsed:0.04};
    const watch={live,status:{rep:1,group:1}};
    const record=playback.prepare({matrix,trials:[]},0,watch);
    assert.equal(playback.at(record,21).jobs[0].state,"running");
    assert.equal(playback.at(record,25).jobs[2].state,"sending");
    assert.equal(playback.at(record,35).jobs[2].state,"rejected");
    assert.equal(playback.at(record,40).jobs[1].state,"waiting");
    const saved=playback.prepare({matrix,trials:[trial],verification:[{ms:250}]},0,watch);
    assert.equal(saved.trials.length,2);
    assert.equal(saved.duration,290);
    assert.equal(playback.at(saved,41).trial.special,true);
});

test("each extension replays only its own evidence after the measured trials",()=>{
    for(const [code,kind] of Object.entries({T10:"paging",T11:"blocks",T12:"snapshot",T13:"restart"})){
        const file=path.join(__dirname,"cases",code+".json.gz");
        const report=JSON.parse(zlib.gunzipSync(fs.readFileSync(file)));
        for(const variant of [undefined,1]){
            const record=playback.prepare(report,variant);
            const {trial,jobs}=playback.at(record,record.duration);
            assert.ok(trial.special);
            assert.equal(jobs.length,0);
            assert.deepEqual(trial.checks.map(c=>c.id),[kind]);
            const data=trial.events.filter(e=>e.evidence).at(-1).evidence;
            assert.equal(data.kind,kind);
            assert.ok(data.samples.length && data.rows.length);
            assert.ok(!playback.at(record,0).trial.special);
        }
    }
});

test("the nine original cases retain trial order and variant selection",()=>{
    for(let i=1;i<=9;i++){
        const file=path.join(__dirname,"cases","T0"+i+".json.gz");
        const report=JSON.parse(zlib.gunzipSync(fs.readFileSync(file)));
        const record=playback.prepare(report);
        assert.equal(record.trials.length,report.trials.length);
        let completed=0;
        for(const t of record.trials){
            const start=playback.at(record,t.start);
            assert.equal(start.trial.rep,t.rep);
            for(const j of t.jobs){
                const job=playback.frame(j,t.end-t.start);
                assert.equal(job.state,"done");
                assert.equal(job.committed,j.tiles);
                completed++;
            }
        }
        assert.equal(completed,report.matrix.jobs);
        const one=playback.prepare(report,report.trials[0].id);
        assert.equal(one.trials.length,report.matrix.execution.repetitions);
        assert.ok(one.trials.every(t=>t.id===report.trials[0].id));
    }
});
