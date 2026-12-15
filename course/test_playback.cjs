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

test("core cases show real jobs and measured verification on a single clock",()=>{
    for(const [code,kind] of Object.entries({T10:"paging",T11:"blocks",T12:"snapshot",T13:"restart",T14:"contention"})){
        const report=JSON.parse(zlib.gunzipSync(fs.readFileSync(path.join(__dirname,"cases",code+".json.gz"))));
        const record=playback.prepare(report);
        assert.equal(record.trials.length,1);
        const {trial,jobs}=playback.at(record,record.duration);
        assert.ok(trial.special);
        assert.ok(jobs.length>0);
        if(kind==="restart"){
            assert.ok(jobs.some(j=>j.events.some(e=>e.state==="recovered")));
            assert.ok(jobs.every(j=>j.committed===9&&j.state==="done"&&j.preview&&j.original));
        }
        assert.ok(trial.checks.every(c=>c.source===kind));
        assert.equal(trial.events.filter(e=>e.state==="passed").length,trial.checks.length);
        for(const c of trial.checks){
            assert.ok(jobs.some(j=>j.check===c.id&&j.events.some(e=>e.state==="started")));
            const evidence=trial.events.findLast(e=>e.id===c.id&&e.evidence)?.evidence;
            assert.equal(evidence.kind,kind);
            assert.ok(evidence.rows.length);
        }
        assert.equal(playback.at(record,0).jobs.length,0);
    }
});

test("single-check cases distinguish cancelled jobs from completed images",()=>{
    for(const id of ["memory","images","shares","ownership"]){
        const report=JSON.parse(zlib.gunzipSync(fs.readFileSync(path.join(__dirname,"cases","check-"+id+".json.gz"))));
        const record=playback.prepare(report);
        const {jobs}=playback.at(record,record.duration);
        assert.ok(jobs.length>0);
        assert.equal(jobs.filter(j=>j.state==="cancelled").length,{memory:1,images:0,shares:2,ownership:1}[id]);
        for(const j of jobs){
            if(j.state==="cancelled")continue;
            assert.equal(j.state,"done");
            assert.equal(j.committed,j.tiles);
            assert.ok(report._previews[j.preview]);
        }
    }
});

test("the nine load cases retain trial order and variant selection",()=>{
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

test("standalone verification replays without a workload and seeks backwards",()=>{
    const checks=[{id:"virtual"}];
    const events=[{ms:0,id:"virtual",state:"running"},{ms:320,id:"virtual",state:"passed"}];
    const report={matrix:{rows:[],checks},plan:{special:"virtual"},trials:[],verification:events};
    const live=playback.prepare(report,undefined,{verification:{checks,events:events.slice(0,1),elapsedMs:240}});
    assert.equal(live.duration,240);
    assert.equal(live.trials[0].events.length,1);
    for(const watch of [undefined,{verification:{checks,events}}]){
        const record=playback.prepare(report,undefined,watch);
        assert.equal(record.duration,320);
        assert.equal(playback.at(record,320).trial.special,true);
        assert.equal(playback.at(record,0).offset,0);
        assert.equal(playback.at(record,80).jobs.length,0);
        assert.equal(playback.at(record,80).trial.checks[0].id,"virtual");
    }
});

test("check jobs use native timestamps, isolating duplicate IDs and reversing controls",()=>{
    const checks=[{id:"a"},{id:"b"}];
    const update={key:"photo",owner:"alice",nativeId:8,width:65,height:63,side:64,name:"edge.png"};
    const events=[
        {id:"a",ms:5,state:"running",epochMs:1000},
        {id:"a",ms:35,state:"tiles",updates:[{...update,events:eventsFor(0)}]},
        {id:"a",ms:39,state:"step",control:{key:"photo",action:"pause",time_ms:1036}},
        {id:"a",ms:49,state:"step",control:{key:"photo",action:"resume",time_ms:1040}},
        {id:"a",ms:70,state:"tiles",updates:[{...update,preview:"result",events:eventsFor(1)}]},
        {id:"b",ms:80,state:"running",epochMs:1000},
        {id:"b",ms:100,state:"tiles",updates:[{...update,events:[{state:"started",time_ms:1090,tile:0}]}]},
        {id:"b",ms:102,state:"step",control:{key:"photo",action:"cancel",time_ms:1101}}
    ];
    function eventsFor(tile){
        return ["queued","started","committed"].map((state,i)=>({state,tile,time_ms:1010+30*tile+10*i}));
    }
    const input={plan:{special:"a"},matrix:{rows:[],checks},trials:[],verification:events};
    for(const watch of [undefined,{verification:{checks,events}}]){
        const record=playback.prepare(input,undefined,watch);
        const jobs=t=>playback.at(record,t).jobs;
        assert.equal(jobs(102)[1].state,"cancelled");
        assert.equal(jobs(95)[1].state,"running");
        assert.equal(jobs(65).length,1);
        assert.equal(jobs(65)[0].committed,2);
        assert.equal(jobs(65)[0].state,"done");
        assert.equal(jobs(65)[0].preview,"result");
        assert.equal(jobs(38)[0].state,"paused");
        assert.equal(jobs(33)[0].committed,1);
        assert.equal(jobs(25)[0].state,"running");
        assert.equal(jobs(5).length,0);
    }
    assert.equal(events[1].updates[0].events[0].time_ms,1010);
});
