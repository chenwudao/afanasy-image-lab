"use strict";

// A single clock spans all trials and the optional plan-wide verification.
// Keep source records immutable: seeking backwards must also undo completions and retries.
const Playback=(()=>{
    function job(row,trial,work){
        const original=row.events||[];
        const sent=row.sent_ms??(row.state==="waiting"?Infinity:0);
        const origin=trial.epochMs??((original[0]?.time_ms||0)-sent);
        const events=original.map(e=>({...e,time_ms:Math.max(sent,e.time_ms-origin)}))
            .sort((a,b)=>a.time_ms-b.time_ms);
        return {...row,owner:"client"+row.user,id:row.index+1,key:row.key||"pending-"+row.index,
            priority:row.urgent?"high":"normal",operation:row.operation||work.operation,
            sent_ms:sent,tiles:row.route?.tiles||row.tiles||0,events};
    }
    // Check workers send incremental tile events. Map native wall time onto the
    // verification clock once, then reuse the same seek/rewind logic as matrix jobs.
    function checkTrial(events,checks,start,end){
        const byKey=new Map(),trace=[],starts=new Map();
        for(const event of events){
            if(event.state==="running")starts.set(event.id,event);
            const initial=starts.get(event.id);
            for(const sample of event.samples||[])trace.push({...sample,ms:(initial?.ms||0)+sample.ms});
            for(const update of event.updates||[]){
                const key=event.id+"/"+update.key;
                const {width,height,side,cols,rows}=update;
                const tiles=(cols||Math.ceil(width/side))*(rows||Math.ceil(height/side));
                if(!byKey.has(key)){
                    byKey.set(key,{key,nativeKey:update.key,check:event.id,id:update.nativeId??byKey.size+1,
                        filename:update.name,owner:update.owner||"测试实例",operation:update.operation,
                        urgent:update.high,priority:update.high?"high":"normal",resolution:[width,height],
                        dataset:update.dataset,companion:!!update.companion,route:{side,cols,rows,tiles},tiles,events:[],
                        sent_ms:event.ms,epoch:initial?.epochMs??((update.events.at(-1)?.time_ms||0)-event.ms)});
                }
                const job=byKey.get(key);
                if(update.original)job.original=update.original;
                if(update.preview)job.preview=update.preview;
                for(const e of update.events){
                    const ms=Math.max(initial?.ms||0,Math.min(event.ms,e.time_ms-job.epoch));
                    job.sent_ms=Math.min(job.sent_ms,ms);
                    job.events.push({...e,time_ms:ms});
                }
            }
        }
        for(const e of events){
            if(!e.control)continue;
            const job=byKey.get(e.id+"/"+e.control.key);
            if(job)(job.controls??=[]).push({action:e.control.action,ms:Math.min(e.ms,e.control.time_ms-job.epoch)});
        }
        const jobs=[...byKey.values()];
        for(const job of jobs){
            const done=new Set();
            job.events.sort((a,b)=>a.time_ms-b.time_ms);
            for(const e of job.events){
                if(e.state==="committed"||e.state==="recovered")done.add(e.tile);
                if(done.size===job.tiles){job.done_ms=e.time_ms;break;}
            }
        }
        return {special:true,start,end,events,checks,jobs,trace,input:{dataset:"验证作业"}};
    }
    function prepare(report,variant,watch){
        const matrix=report.matrix;
        const rows=new Map(matrix.rows.map(r=>[r.id,r]));
        const raw=report.trials.filter(t=>!variant||t.id===variant);
        const live=watch?.live, status=watch?.status;
        if(live&&status.phase!=="verification"&&live.group===status.group&&
                !raw.some(t=>t.rep===status.rep&&t.id===live.group)){
            raw.push({id:live.group,rep:status.rep,rows:live.jobs,trace:live.trace||[],epochMs:live.epochMs,
                effective:live.effective,injections:live.faults,elapsed:live.elapsed,live});
        }
        const trials=[];
        let duration=0;
        for(const t of raw){
            const row=rows.get(t.id);
            if(!row)continue;
            const jobs=(t.rows||[]).map(r=>job(r,t,row.workload));
            let span=Math.max(1,Math.round((t.elapsed||0)*1000),t.trace?.at(-1)?.ms||0);
            for(const j of jobs){
                if(Number.isFinite(j.sent_ms))span=Math.max(span,j.sent_ms);
                span=Math.max(span,j.done_ms||0,j.events.at(-1)?.time_ms||0);
            }
            for(const f of t.injections||[])span=Math.max(span,f.recoveredMs||f.ms||0);
            const start=duration;
            duration+=Math.ceil(span);
            trials.push({...t,jobs,start,end:duration,input:row.workload,fault:row.fault,
                options:matrix.execution,trace:t.trace||[]});
        }
        const verification=watch?.verification;
        const events=verification?.events||report.verification||[];
        if(events.length&&(trials.length||report.plan?.special||matrix.core)){
            const start=duration;
            duration+=Math.max(1,Math.ceil(events.at(-1).ms),verification?.elapsedMs||0);
            trials.push(checkTrial(events,verification?.checks||matrix.checks,start,duration));
        }
        return {trials,duration};
    }
    function frame(job,ms){
        const events=[];
        const committed=new Set();
        let state=ms<job.sent_ms?"waiting":"sending",pid=null,attempt=0;
        for(const e of job.events){
            if(e.time_ms>ms)break;
            events.push(e);
            if(e.state==="committed"||e.state==="recovered")committed.add(e.tile);
            if(e.pid)pid=e.pid;
            attempt=Math.max(attempt,e.attempt||0);
            if(state==="sending")state="queued";
            if(e.state==="started")state="running";
        }
        if(ms>=job.sent_ms&&job.rejected&&ms>=(job.done_ms??job.sent_ms))state="rejected";
        else if(job.done_ms!=null&&ms>=job.done_ms)state=job.pixelErrors?"error":"done";
        const control=job.controls?.findLast(c=>c.ms<=ms);
        if(control?.action==="cancel")state="cancelled";
        else if(control?.action==="pause"&&state!=="done")state="paused";
        return {...job,events,committed:committed.size,state,pid,attempt};
    }
    function at(record,time){
        const index=record.trials.findIndex(t=>time<t.end||t.end===record.duration);
        const trial=record.trials[index], offset=time-trial.start;
        const jobs=trial.jobs.filter(j=>!trial.special||j.sent_ms<=offset).map(j=>frame(j,offset));
        return {index,trial,offset,jobs};
    }
    return {prepare,frame,at};
})();
