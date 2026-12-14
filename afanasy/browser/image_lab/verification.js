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
    function experiment(data){
        const box=node("section"), rows=data.rows;
        box.className="experiment-view";
        const samples=data.samples||[];
        const chart=node("div");
        chart.className="experiment-chart";
        const values=samples.map(p=>p.mib),peak=Math.max(0,...values);
        box.append(node("h3","专项资源监视器"));
        if(samples.length){
            const readout=node("output");
            const update=p=>readout.textContent="+"+(p.ms/1000).toFixed(2)+" s · 进程树 PSS "+p.mib+" MiB · 峰值 "+peak+" MiB";
            update(samples.at(-1));
            for(const point of samples){
                const mark=node("i");
                mark.style.height=Math.max(2,100*point.mib/(peak||1))+"%";
                mark.onmouseenter=()=>update(point);chart.append(mark);
            }
            box.append(chart,readout);
        }else box.append(node("p","实验进程 RSS 峰值 "+rows.at(-1).rss+" MiB · 完整采样随实验结束保存"));
        const stage=node("div");stage.className="experiment-stage";
        function tile(text,tone){
            const cell=node("span",text);cell.className=tone;stage.append(cell);
        }
        if(data.kind==="paging"){
            const select=node("select"),seek=node("input"),label=node("output"),play=node("button","逐页播放");
            select.setAttribute("aria-label","页置换策略");
            rows.forEach((row,i)=>select.append(new Option(row.cells[0],i)));
            seek.type="range";seek.min=0;seek.value=0;seek.max=rows[0].steps.length-1;
            seek.setAttribute("aria-label","访问序号");
            let timer;
            function draw(){
                const step=rows[select.value].steps[seek.value];
                stage.replaceChildren();
                step.frames.forEach((p,i)=>tile("框 "+i+" · "+(p==null?"空":"P"+p),p===step.page?"accent":""));
                label.textContent="第 "+(+seek.value+1)+" 次 · P"+step.page+(step.hit?" 命中":" 缺页")+
                    (step.victim==null?"":" · 淘汰 P"+step.victim)+" · 累计写回 "+step.writes;
            }
            function stop(){clearInterval(timer);timer=null;play.textContent="逐页播放";}
            play.onclick=()=>{
                if(timer)return stop();
                if(seek.value===seek.max)seek.value=0;
                draw();play.textContent="暂停";
                timer=setInterval(()=>{
                    if(!box.isConnected||!box.getClientRects().length||seek.value===seek.max)return stop();
                    seek.stepUp();draw();
                },650);
            };
            select.onchange=seek.oninput=draw;
            box.append(node("h3","4 KiB 页框 · 用户态模拟"),select,play,seek,label);draw();
        }else if(data.kind==="blocks"){
            box.append(node("h3","文件块访问 · 蓝色表示命中次数占比"));
            for(const {cells:c} of rows){
                const line=node("div",c[0]+" · "+c[2]+" "),meter=node("progress");
                meter.max=c[2].length;meter.value=c[3];line.append(meter," "+c[4]);box.append(line);
            }
        }else if(data.kind==="snapshot"){
            box.append(node("h3","在线镜像 → 独立副本 → 内容核验"));
            for(const {cells:c} of rows)tile("✓ "+c[0]+" · "+c[2],"accent");
            if(rows.at(-1).digest)box.append(node("p","PNG SHA-256 · "+rows.at(-1).digest));
        }else if(data.kind==="restart"){
            box.append(node("h3","图块恢复 · 蓝色保留，橙色重算"));
            for(const row of rows){
                const grid=node("div");grid.className="experiment-grid";
                grid.append(node("strong",row.cells[0]));
                for(let i=0;i<9;i++){
                    const kept=row.saved.includes(i);
                    const cell=node("span",i+" "+(kept?"保留":"重算"));
                    cell.className=kept?"accent":"retry";grid.append(cell);
                }
                stage.append(grid);
            }
        }
        box.append(stage);return box;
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
                if(evidence.kind===check.id&&evidence.rows.length)box.append(experiment(evidence));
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
