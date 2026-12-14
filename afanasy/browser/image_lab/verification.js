"use strict";
window.Verification=(()=>{
    const node=(tag,text="")=>{const n=document.createElement(tag);n.textContent=text;return n;};
    const names={passed:"通过",failed:"失败",running:"验证中",waiting:"等待执行",cancelled:"已停止",missing:"未验证",skipped:"未启用"};
    function panel(title,scope){
        const box=node("section");
        box.className="verification";
        const header=node("h3",title),tag=node("span",scope);
        tag.className="ui-meta";header.append(tag);box.append(header);
        return box;
    }
    function line(box,title,state,detail=""){
        const p=node("p"),badge=node("strong",names[state]);
        badge.dataset.state=state;
        p.append(badge,document.createTextNode("　"+title));
        if(detail)p.append(node("span","　"+detail));
        box.append(p);
    }
    function workload(jobs,trial,live,options,fault,finished,offset=Infinity){
        const box=panel("功能验证","当前组次");
        const accepted=jobs.filter(j=>["queued","running","done","error"].includes(j.state));
        const done=accepted.filter(j=>j.state==="done"||j.state==="error");
        const rejected=jobs.some(j=>j.state==="rejected");
        const pending=finished?"missing":"running";
        line(box,"作业受理",rejected?"failed":jobs.length&&accepted.length===jobs.length?"passed":pending,accepted.length+" / "+jobs.length);
        const counted=jobs.filter(j=>j.tiles>0&&j.committed===j.tiles);
        line(box,"图块提交",jobs.length&&counted.length===jobs.length?"passed":pending,counted.length+" / "+jobs.length+" 份作业已齐");
        const enabled=options?.verifyPixels??live?.verifyPixels;
        const errors=done.some(j=>j.state==="error");
        line(box,"逐像素比对",enabled===false?"skipped":errors?"failed":
            finished&&trial?.verified>0&&trial.verified===jobs.length&&trial.pixelErrors===0?"passed":
            live&&enabled&&jobs.length&&done.length===jobs.length?"passed":pending,done.length+" 份已完成");
        const count=fault?.count??live?.faultCount;
        if(count){
            const injections=(trial?.injections||live?.faults||[]).filter(inj=>(inj.ms??Infinity)<=offset);
            const recovered=injections.filter(inj=>inj.recoveredMs!=null&&inj.recoveredMs<=offset);
            const passed=finished&&trial?.status==="passed"&&injections.length===count;
            line(box,"中断与重派",passed||recovered.length===count?"passed":
                finished&&trial?.error?.includes("重派")?"failed":pending,injections.length+" / "+count+" 次中断");
            for(const inj of injections){
                const job=jobs.find(j=>j.key===inj.key);
                const owner=job?"client"+job.user+" · ":"";
                box.append(node("p",owner+"图块 "+inj.tile+" · PID "+inj.pid+
                    (passed||recovered.includes(inj)?" · 已重派并提交":" · 已中断，等待重派证据")));
            }
        }
        if(finished&&trial?.error)box.append(node("p",trial.error));
        return box;
    }
    function fixed(checks=[],events=[],time=Infinity,ended=false){
        const box=panel("专项验证","整份计划");
        if(!checks.length){
            box.append(node("p","本次没有专项验证记录。"));
            return box;
        }
        for(const check of checks){
            const history=events.filter(e=>e.id===check.id&&e.ms<=time);
            const last=history.at(-1);
            let state=["step","evidence"].includes(last?.state)?"running":last?.state||"waiting";
            if(ended&&["waiting","running"].includes(state))state="missing";
            line(box,check.title,state,last?.error||check.expected);
            const steps=history.filter(e=>e.state==="step");
            if(steps.length){
                const list=node("ol");
                for(const event of steps)list.append(node("li","+"+(event.ms/1000).toFixed(2)+" s　"+event.text));
                box.append(list);
            }
            const evidence=history.filter(e=>e.evidence).at(-1)?.evidence;
            if(evidence){
                const wrapper=node("div"),table=node("table"),head=table.createTHead().insertRow();
                wrapper.style.overflowX="auto";
                for(const name of evidence.columns)head.append(node("th",name));
                const body=table.createTBody();
                for(const row of evidence.rows){
                    const tr=body.insertRow();
                    for(const value of row.cells||row)tr.append(node("td",value));
                }
                wrapper.append(table);box.append(wrapper);
            }
        }
        return box;
    }
    function trial(t,row,options){
        return workload((t.rows||[]).map(j=>({...j,state:t.partial?j.state:j.rejected?"rejected":j.pixelErrors?"error":"done",
            tiles:j.route?.tiles,committed:j.events?.filter(e=>e.state==="committed").length})),t,null,options,row.fault,true);
    }
    function summary(run,status){
        const box=panel("功能验证","已记录组次");
        const trials=run.trials;
        const verified=trials.reduce((n,t)=>n+(t.verified||0),0);
        box.append(node("p",trials.filter(t=>t.status==="passed").length+" / "+trials.length+" 组次通过 · "+verified+" 份成品逐像素一致"));
        if(run.matrix.checks?.length)box.append(fixed(run.matrix.checks,run.verification,Infinity,status!=="running"));
        else box.append(node("p","本次没有专项验证记录。"));
        return box;
    }
    return {workload,fixed,trial,summary};
})();
