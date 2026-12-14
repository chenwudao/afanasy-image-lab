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
        if(events.length&&trials.length){
            const start=duration;
            duration+=Math.max(1,Math.ceil(events.at(-1).ms));
            trials.push({special:true,start,end:duration,events,checks:verification?.checks||matrix.checks});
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
            if(e.state==="committed")committed.add(e.tile);
            if(e.pid)pid=e.pid;
            attempt=Math.max(attempt,e.attempt||0);
            if(state==="sending")state="queued";
            if(e.state==="started")state="running";
        }
        if(ms>=job.sent_ms&&job.rejected&&ms>=(job.done_ms??job.sent_ms))state="rejected";
        else if(ms>=job.done_ms)state=job.pixelErrors?"error":"done";
        return {...job,events,committed:committed.size,state,pid,attempt};
    }
    function at(record,time){
        const index=record.trials.findIndex(t=>time<t.end||t.end===record.duration);
        const trial=record.trials[index], offset=time-trial.start;
        const jobs=trial.special?[]:trial.jobs.map(j=>frame(j,offset));
        return {index,trial,offset,jobs};
    }
    return {prepare,frame,at};
})();
