"use strict";
const el=id=>document.getElementById(id);
const create=(tag,text="")=>Object.assign(document.createElement(tag),{textContent:text});
function timeButton(ms,origin,caption,label){
    const button=create("button",label);
    button.className="time-point";
    button.title=caption;
    button.onclick=()=>seekTo(Math.min(current.trial.start+ms,current.trial.end-(current.trial.end===record.duration?0:.01)));
    return button;
}

const query=new URLSearchParams(location.search);
const key=query.get("run"), example=query.get("case"), variant=Number(query.get("variant"));
const path="testing/records/"+key;
const labels={gray:"灰度",invert:"反色",gaussian:"高斯模糊",median:"中值滤波",sobel:"Sobel",
    paused:"已暂停",cancelled:"已取消",waiting:"待提交",sending:"提交中",queued:"排队",running:"计算中",done:"已完成",error:"校验异常",rejected:"被拒绝",
    "source-shared":"读取共享原图","source-inode":"从镜像读取原图",saving:"写入镜像",recovered:"已恢复提交",
    killed:"已终止",failed:"失败",dispatched:"已派发",started:"开始计算","exit-0":"计算结束",committed:"持久化完成",requeued:"重新入队",
    commit_failed:"提交失败","cuda-computed":"CUDA 计算完成","cuda-fallback":"转 CPU 计算"};
const finished=j=>["done","error","rejected","cancelled"].includes(j.state);
const seconds=ms=>(ms/1000).toFixed(2)+" 秒";
let report,record,current,position=0,playing=false,timer,lastTick,recording=false,following=false;
let user=null, lastSpecial=null, moduleView=false;
const categories=new Map();
let selectedKey,selectedTile=0,previousTrial,archive=false,visible=[],cachedList="";
function urlFor(endpoint){
    const url=new URL("/api/"+endpoint,location.origin);
    if(query.has("window"))url.searchParams.set("window",query.get("window"));
    return url;
}
async function get(endpoint){
    const r=await fetch(urlFor(endpoint),{cache:"no-store"});
    if(!r.ok)throw Error(r.status===401||r.status===403?"请在主窗口登录管理员账号后重新打开。":"无法读取测试记录，请检查记录是否仍然存在。");
    return r.json();
}
function stamp(ms){
    const whole=Math.floor(ms/1000);
    return Math.floor(whole/60)+":"+String(whole%60).padStart(2,"0")+"."+Math.floor(ms%1000/100);
}
function clock(){
    el("time").textContent=stamp(position)+" / "+stamp(record.duration);
    el("seek").value=position;
    el("seek").setAttribute("aria-valuetext",seconds(position));
    el("play").textContent=playing||following?"暂停":position>=record.duration&&!recording?"重播":"播放";
    el("follow").hidden=!recording||following;
    el("mode").textContent=following?"实时观测":recording?"回看中":"只读回放";
    el("prev").disabled=position===0;
    el("next").disabled=position>=record.duration;
}
function pause(){
    clearInterval(timer);
    playing=following=false;
    if(current)clock();
}
function seekTo(ms){
    pause();
    position=Math.max(0,Math.min(ms,record.duration));
    paint();
}
function play(){
    if(playing||following)return pause();
    if(position>=record.duration){
        if(recording)return follow();
        position=0;
    }
    playing=true;
    lastTick=performance.now();
    paint();
    timer=setInterval(()=>{
        const now=performance.now();
        position=Math.min(record.duration,position+(now-lastTick)*Number(el("speed").value));
        lastTick=now;
        if(position>=record.duration){
            pause();
            following=recording;
        }
        paint();
    },80);
}
function follow(){
    pause();
    following=true;
    position=record.duration;
    paint();
}
el("play").onclick=play;
el("follow").onclick=follow;
el("seek").oninput=e=>seekTo(Number(e.target.value));
el("prev").onclick=()=>{
    const e=current.trial.special&&current.trial.events.findLast(e=>e.state!=="sample"&&e.ms<current.offset);
    seekTo(e?current.trial.start+e.ms:record.trials[Math.max(0,current.index-1)].start);
};
el("next").onclick=()=>{
    const e=current.trial.special&&current.trial.events.find(e=>e.state!=="sample"&&e.ms>current.offset);
    seekTo(e?current.trial.start+e.ms:current.trial.end);
};
el("trial").onchange=()=>seekTo(record.trials[+el("trial").value].start);
el("owner").onchange=()=>{selectedKey=null;paint();};
document.addEventListener("keydown",e=>{
    if(!current||e.altKey||e.ctrlKey||e.metaKey||e.target.closest("input,select,button,summary,[tabindex]"))return;
    if(e.code==="Space"){e.preventDefault();play();}
    if(e.key==="ArrowRight"||e.key==="ArrowLeft"){
        e.preventDefault();seekTo(position+(e.key==="ArrowRight"?1:-1)*(e.shiftKey?5000:1000));
    }
});

function navigate(history,module=false){
    archive=history;
    moduleView=module;
    if(current)paint();
}
el("archiveNav").onclick=()=>navigate(true);
el("workbenchNav").onclick=()=>navigate(false);
el("moduleNav").onclick=()=>navigate(false,true);
function pick(key,tile=0){
    if(el("owner").value&&!current.jobs.some(j=>j.key===key&&j.owner===el("owner").value))el("owner").value="";
    moduleView=false;
    selectedKey=key;
    selectedTile=tile;
    paint();
}
function selectJob(j){
    if(j.start!==current.trial.start||j.state==="waiting"&&Number.isFinite(j.sent_ms)){
        const time=j.state==="waiting"?j.sent_ms:j.done_ms??j.sent_ms;
        seekTo(j.start+Math.min(time,j.span-0.01));
    }
    pick(j.key);
}
function jobList(){
    const {trial,index,jobs}=current;
    const belongs=j=>!el("owner").value||j.owner===el("owner").value;
    const recent=jobs.filter(belongs);
    const history=[];
    if(archive){
        for(let i=index-1;i>=0;i--){
            const t=record.trials[i];
            for(const j of t.jobs.filter(belongs)){
                if(!Number.isFinite(j.sent_ms))continue;
                const state=Playback.frame(j,t.end-t.start).state;
                history.push({...j,state,trial:t,start:t.start,span:t.end-t.start,group:t.id,rep:t.rep});
            }
        }
    }
    visible=recent.filter(j=>!archive||j.state!=="waiting").map(j=>({...j,trial,start:trial.start,
        span:trial.end-trial.start,group:trial.id,rep:trial.rep})).concat(history);
    el("jobCount").textContent=visible.length;
    el("completeCount").textContent=visible.filter(j=>j.state==="done").length;
    el("activeCount").textContent=recent.filter(j=>j.state==="running").length;
    const queued=recent.filter(j=>j.state==="queued");
    el("queueCount").textContent="就绪队列 · "+queued.length;
    if(el("queueDetails").open)el("queue").replaceChildren(...queued.map(j=>create("li",j.owner+" · "+j.filename)));
    const job=recent.find(j=>j.key===selectedKey&&(!archive||j.state!=="waiting"))||
        recent.find(j=>j.state==="running")||recent.find(j=>j.state==="queued"||j.state==="sending")||
        recent.findLast(finished)||(!archive&&recent[0]);
    const sig=[archive,trial.start,job?.key,...visible.map(j=>j.key+j.state)].join("/");
    if(sig!==cachedList){
        cachedList=sig;
        el("jobs").replaceChildren(...visible.map(j=>{
            const b=create("button");
            b.setAttribute("aria-current",String(j.key===job?.key));
            b.dataset.state=j.state==="done"?"DON":j.state==="running"?"RUN":j.state==="error"||j.rejected?"ERR":"";
            const name=create("span",j.filename||"作业 "+j.id);
            name.title=name.textContent;
            name.className="job-name";
            const meta=create("span",j.owner+" · "+labels[j.state]+(j.urgent?" · 急件":""));
            meta.className="job-meta";
            b.append(name,meta);
            if(archive)b.append(create("small",j.check?"验证作业 #"+j.id:"第 "+j.rep+" 轮 · 方案 "+j.group+" · #"+j.id));
            b.onclick=()=>selectJob(j);
            return b;
        }));
    }
    el("noJobs").textContent=visible.length?"":archive?"此时还没有提交记录":"当前没有作业";
    return job;
}
el("queueDetails").ontoggle=()=>{if(current)jobList();};

function imagePaths(job){
    const run=key||example;
    const asset=digest=>digest&&/^(?:matrix-[a-z0-9_]+|example-(?:T[0-9]{2}|check-[a-z_]+))$/.test(run)&&"testing/records/"+run+"/previews/"+digest;
    return {
        sample:asset(job.original)||((!job.check||job.dataset)&&job.filename&&"testing/samples/"+encodeURIComponent(job.filename.split("/").at(-1))),
        preview:asset(job.preview)
    };
}

// The overview shares the workbench renderer, but only consumes events up to the replay clock.
let focusedJob;
window.replayThumbs={
    active:j=>j.start===current.trial.start&&j.jobKey===focusedJob,
    tile:()=>selectedTile,
    showControls:()=>el("jobThumbs").querySelector(".thumb-header").append(el("controls")),
    restoreControls:()=>el("mode").before(el("controls")),
    items(){
        return visible.map(j=>{
            const [width,height]=j.resolution||j.trial.input.resolution,route=j.route||{};
            const side=route.side||Math.max(width,height);
            // Pending job IDs can repeat between trials and acquire a grid during a live test.
            const id=[j.start,j.key,width,height,side,route.cols,route.rows].join("/");
            return {...j,key:id,jobKey:j.key,width,height,side,grid_x:route.cols,grid_y:route.rows,
                now:j.trial===current.trial?current.offset:j.span};
        });
    },
    pick(j,tile){
        pause();
        if(j.start!==current.trial.start)seekTo(j.start+Math.min(j.done_ms??j.span,j.span-0.01));
        pick(j.jobKey,tile);
    },
    preview(tile,j,t,cols,rows,done){
        if(!done){
            tile.style.backgroundImage="";
            delete tile.dataset.loaded;
            return;
        }
        const {sample,preview}=imagePaths(j);
        const path=preview||sample;
        if(!preview&&sample){
            tile.title+=" · 原图参考";
            tile.setAttribute("aria-label",tile.title);
        }
        if(!path||tile.dataset.loaded===path)return;
        tile.dataset.loaded=path;
        // The report stores one image per job. Clip it to each tile, including short edge tiles.
        function crop(i,count,length,fixed){
            const start=fixed?i/count:i*j.side/length;
            const size=fixed?1/count:Math.min(j.side/length,1-start);
            return [100/size+"%",(size===1?0:100*start/(1-size))+"%"];
        }
        const [w,x]=crop(t%cols,cols,j.width,j.grid_x);
        const [h,y]=crop(Math.floor(t/cols),rows,j.height,j.grid_y);
        tile.style.backgroundSize=w+" "+h;
        tile.style.backgroundPosition=x+" "+y;
        tile.style.backgroundImage='url("'+urlFor(path)+'")';
    }
};

function drawJob(job,model){
    const {trial,offset}=current;
    const [width,height]=job.resolution||trial.input.resolution;
    const route=job.route||{}, side=route.side||Math.max(width,height);
    const cols=route.cols||Math.ceil(width/side),rows=route.rows||Math.ceil(height/side),total=cols*rows;
    if(selectedTile>=total)selectedTile=0;
    const selected=selectedTile, key=job.key, events=job.events;
    const done=new Set(),tileEvents=new Map();
    for(const e of events){
        if(!tileEvents.has(e.tile))tileEvents.set(e.tile,[]);
        tileEvents.get(e.tile).push(e);
        if(e.state==="committed"||e.state==="recovered")done.add(e.tile);
    }
    const runs=model.attempts.filter(a=>a.job.key===key);
    const workers=tileWorkers(runs,null,key,done,!finished(job));
    const tileState=t=>{
        const assignment=workers.get(t);
        const active=["running","finishing","dispatched"].includes(assignment?.state);
        return {assignment,label:done.has(t)?"已完成":active?"运行中":"等待",
            retry:tileEvents.get(t)?.some(e=>e.attempt>1||e.state==="requeued")||false};
    };
    const view={...job,width,height,side,grid_x:route.cols,grid_y:route.rows};
    const layout=showLayoutDecision(view,events,cols,rows,labels[job.operation]||job.operation||"—",true);
    el("title").textContent=job.filename||"作业 "+job.id;
    el("state").textContent=job.state==="running"&&job.tiles&&job.committed===job.tiles?"正在汇总":labels[job.state];
    el("state").dataset.state=job.state;
    facts("summary",[["用户",job.owner],["作业","#"+job.id],["分块",layout],["处理方式",labels[job.operation]||job.operation||"—"],
        ["原图",width+" × "+height+" px"],["优先级",job.urgent?"急件":"普通"],
        ["耗时",job.state==="waiting"?"—":seconds(Math.min(offset,job.done_ms??Infinity)-job.sent_ms)]]);
    el("workspace").style.setProperty("--image-aspect",String(width/height));
    el("canvasLayout").textContent=job.tiles?cols+" 列 × "+rows+" 行":"等待分块";
    el("progress").textContent="已提交 "+done.size+" / "+(job.tiles||"—")+" 块";
    el("tileProgress").max=job.tiles||1;
    el("tileProgress").value=done.size;
    const size=(n,count,i)=>route.cols?Math.floor((i+1)*n/count)-Math.floor(i*n/count):Math.min(side,n-i*side);
    const dims=[size(width,cols,selected%cols),size(height,rows,Math.floor(selected/cols))];
    const paths=imagePaths(job);
    const images=el("savedImages");
    const signature=[job.key,paths.sample,paths.preview,job.state].join("/");
    if(images.dataset.key!==signature){
        images.dataset.key=signature;
        images.replaceChildren();
        for(const [title,path] of [["查看原图参考",paths.sample],["查看成品预览",job.state==="done"&&paths.preview]]){
            if(!path)continue;
            const a=create("a",title);
            a.href=urlFor(path);a.target="_blank";a.rel="noopener noreferrer";
            images.append(a);
        }
    }
    const actions=(job.controls||[]).filter(c=>c.ms<=offset);
    const lifecycle=el("jobLifecycle");
    lifecycle.hidden=!actions.length;
    lifecycle.replaceChildren(...actions.map(c=>timeButton(c.ms,job.sent_ms,"定位作业操作",
        ({pause:"暂停",resume:"恢复",cancel:"取消"})[c.action]+" +"+seconds(c.ms-job.sent_ms))));
    el("tileDimensions").textContent="图块 "+selected+"，"+dims.join(" × ")+" 像素"+
        (paths.preview?"":paths.sample?" · 原图参考":" · 未留存图片");
    renderCanvas({width,height,side,cols,rows,total,done,tileState,pick,job:view,key,selected,
        preview:(tile,t)=>window.replayThumbs.preview(tile,view,t,cols,rows,done.has(t))});
    el("timelineScopeLabel").hidden=current.jobs.length<2;
    el("context").textContent=job.companion?"独立照片验证":trial.input.dataset;
    const scope=el("timelineScope").value==="job"?timelineModel([{job,events}]):model;
    drawTimeline(el("timeline"),scope,{key,tile:selected,range:el("timelineRange").value,live:true,now:offset,pick});
    renderTileHistory({tileEvents,selected,runs,done,events,jobEventTime:(ms,origin,caption,state)=>
        timeButton(ms,origin,caption+" · "+state,"+"+((ms-origin)/1000).toFixed(3)+" 秒")});
}
for(const id of ["equalTiles","timelineRange","timelineScope"])el(id).onchange=()=>paint();

function graph(title,points,field,unit,max,color,min=0){
    const card=create("section"),header=create("div"),chart=create("canvas");
    const last=points.at(-1)?.[field];
    header.append(create("span",title),create("strong",last==null?"—":last.toFixed(field==="total"?0:1)+unit));
    chart.width=460;chart.height=112;
    chart.setAttribute("aria-label",title+" · "+points.length+" 次采样");
    const ctx=chart.getContext("2d");
    ctx.fillStyle=color+"09";ctx.fillRect(0,0,460,112);
    ctx.fillStyle=color+"25";
    for(let x=0;x<460;x+=46)ctx.fillRect(x,0,1,112);
    for(let y=0;y<112;y+=28)ctx.fillRect(0,y,460,1);
    ctx.strokeStyle=ctx.fillStyle=color;ctx.lineWidth=4;
    ctx.beginPath();
    let previous=false;
    points.forEach((s,i)=>{
        const v=s[field];
        if(v==null){previous=false;return;}
        const x=points.length===1?454:6+448*i/(points.length-1);
        const y=106-100*Math.min((v-min)/(max-min),1);
        if(previous)ctx.lineTo(x,y);else ctx.moveTo(x,y);
        previous=true;
    });
    ctx.stroke();
    if(last!=null){ctx.beginPath();ctx.arc(454,106-100*Math.min((last-min)/(max-min),1),5,0,2*Math.PI);ctx.fill();}
    card.append(header,chart);
    if(points.length){
        const value=header.lastChild, original=value.textContent;
        chart.onpointermove=e=>{
            const i=Math.round((points.length-1)*e.offsetX/chart.clientWidth);
            const point=points[Math.max(0,Math.min(i,points.length-1))];
            if(point[field]!=null)value.textContent=(point.ms==null?"":stamp(point.ms)+" · ")+point[field].toFixed(field==="total"?0:2)+unit;
        };
        chart.onpointerleave=()=>value.textContent=original;
    }
    return card;
}
let sortField="cpu_pct",sortDirection=-1;
for(const button of document.querySelectorAll("#servicePanel [data-sort]")){
    button.onclick=()=>{
        sortDirection=sortField===button.dataset.sort?-sortDirection:-1;
        sortField=button.dataset.sort;
        for(const b of document.querySelectorAll("#servicePanel [data-sort]")){
            b.setAttribute("aria-pressed",String(b===button));
            b.textContent=b.dataset.title+(b!==button?"":sortDirection===1?" ↑":" ↓");
        }
        paint();
    };
}
function monitor(model){
    const {trial,offset,jobs}=current;
    const trace=trial.trace.filter(s=>s.ms<=offset);
    const samples=trace.slice(-40),panels=trace.filter(s=>s.panel).slice(-40).map(s=>s.panel);
    const panel=panels.at(-1);
    const last=samples.at(-1),ended=position>=trial.end&&!trial.live;
    const budget=trial.effective?.memory;
    const hasCPU=trial.trace.some(s=>s.cpuPct!=null);
    el("memoryTime").textContent=last?seconds(last.ms):"等待采样";
    const charts=[];
    if(panel){
        drawHostCharts(panels.map(sample=>({cpu:sample.cpu_pct,ram:sample.host_memory_pct})));
    }else{
        if(hasCPU)charts.push(graph(trial.special?"验证进程 CPU":"实例 CPU",samples.filter(s=>s.cpuPct!=null),"cpuPct","%",Math.max(100,...samples.map(s=>s.cpuPct||0)),"#286fb5"));
        charts.push(graph(trial.special?"验证进程 PSS":"实例内存",samples,"mib"," MiB",budget||Math.max(1,...samples.map(s=>s.mib)),"#08785f"));
    }
    if(!panel)el("hostCharts").replaceChildren(...charts);
    const used=last?.cpuSeconds??(ended?trial.cpu:null);
    const pct=v=>v==null?"—":v.toFixed(1)+"%";
    const memory=bytes=>bytes==null?"—":(bytes/1048576).toFixed(1)+" MiB";
    const readings=[["CPU 用时",used==null?"—":used.toFixed(2)+" 秒"],
        ["内存上限",budget?budget+" MiB":"—"],["执行端",trial.effective?.workers??"—"],
        ["已提交图块",jobs.reduce((n,j)=>n+j.committed,0)]];
    if(panel){
        readings.unshift(["服务 CPU",pct(panel.service_cpu_pct)],["服务内存",memory(panel.pss)],
            ["实例 CPU",pct(last.cpuPct)],["实例内存",last.mib.toFixed(1)+" MiB"]);
    }
    facts("liveReadings",readings);
    const processes=panel?.processes||trace.findLast(p=>p.processes)?.processes;
    el("servicePanel").hidden=!processes?.length;
    if(!processes)el("serviceRows").replaceChildren();
    else{
        el("serviceRows").replaceChildren(...processes.slice().sort((a,b)=>sortDirection*((a[sortField]??-1)-(b[sortField]??-1))).map(p=>{
            const line=create("div"),name=create("span",p.name);
            line.className="process-grid";
            name.append(create("small","PID "+p.pid));
            line.append(name,create("span",pct(p.cpu_pct)),create("span",memory(p.pss)));
            return line;
        }));
    }
    const running=model.attempts.filter(a=>!a.end&&!a.commit&&!a.failure&&!a.retry);
    const list=jobs.filter(j=>!finished(j)&&j.state!=="waiting");
    el("dispatchList").replaceChildren(...list.map(j=>{
        const row=create("button"),active=running.filter(a=>a.job.key===j.key);
        row.className="process-grid";
        row.title=j.filename+" · "+labels[j.state];
        row.append(create("span",j.owner+" #"+j.id),create("span",j.committed+"/"+(j.tiles||"—")),
            create("span",active.map(a=>a.start.pid).join(", ")||"—"));
        row.onclick=()=>{el("owner").value="";pick(j.key,active[0]?.tile??0);};
        return row;
    }));
    if(!list.length){
        const empty=create("p","暂无活动作业");empty.className="muted";
        el("dispatchList").append(empty);
    }
    if(trial.special){
        el("note").textContent="验证进程树的 PSS 与 CPU 采样。CPU 按单个逻辑核为 100% 计算。独立服务组不计在内。";
        return;
    }
    el("note").textContent=(panel?"服务器曲线来自测试当时的 Linux 采样，服务内存按 PSS 计。实例内存包含整个测试控制组。":"资源数据来自隔离测试实例。")+(hasCPU?"CPU 按分配的逻辑核数折算。":"这组没有 CPU 曲线采样。")+
        (trial.epochMs?"":"旧记录按作业首次事件对齐提交时间。")+"回放不会重新提交作业。";
}

const checkStates={waiting:"等待",running:"执行中",passed:"通过",failed:"失败",cancelled:"停止"};
function inspectChecks(trial,offset){
    const {checks,events}=trial;
    const visible=events.filter(e=>e.ms<=offset&&e.state!=="sample"), active=visible.at(-1)?.id||checks[0]?.id;
    const check=checks.find(c=>c.id===active)||checks[0];
    if(!check)return;
    const history=events.filter(e=>e.id===check.id), now=history.filter(e=>e.ms<=offset);
    const start=history[0]?.ms??0;
    const ended=!recording&&position>=trial.end;
    const state=e=>!e?"waiting":checkStates[e.state]?e.state:"running";
    const data=now.findLast(e=>e.evidence)?.evidence;
    // Archived traces are attached to the final evidence. Cut them at the playhead.
    const trace=history.findLast(e=>e.evidence?.samples)?.evidence.samples
        ||history.flatMap(e=>e.samples||[]);
    const elapsed=Math.max(0,offset-start);
    const samples=trace.filter(p=>p.ms<=elapsed);
    const signature=[trial.start,active,visible.length,ended].join("/");
    const redraw=lastSpecial!==signature;
    if(redraw){
        lastSpecial=signature;
        el("checkCount").textContent=visible.filter(e=>e.state==="passed").length+" / "+checks.length;
        el("checkList").replaceChildren(...checks.map(c=>{
            const btn=create("button"), phase=state(visible.findLast(e=>e.id===c.id));
            const target=events.findLast(e=>e.id===c.id);
            btn.append(create("b",c.title),create("small",checkStates[phase]));
            btn.dataset.phase=phase;
            btn.setAttribute("aria-current",String(c.id===active));
            btn.disabled=!target;
            btn.onclick=()=>seekTo(trial.start+target.ms);
            return btn;
        }));
        const marks=history.filter((e,i)=>e.state!=="tiles"&&e.state!=="sample"&&
            !(e.evidence&&history[i+1]?.evidence?.samples&&history[i+1].evidence.rows.length===e.evidence.rows.length));
        const currentMark=marks.findLast(e=>e.ms<=offset);
        const rail=el("checkEvents"),scroll=rail.scrollTop;
        rail.replaceChildren(...marks.map(e=>{
            const btn=create("button");
            const title=e.text||e.error||(e.evidence?"记录结果 · "+e.evidence.rows.length+" 条":checkStates[e.state]);
            btn.append(create("time",stamp(e.ms-start)),create("span",title));
            btn.title=title;
            btn.setAttribute("aria-current",String(e===currentMark));
            btn.dataset.phase=e.ms>offset?"waiting":state(e);
            btn.onclick=()=>seekTo(trial.start+e.ms);
            return btn;
        }));
        rail.scrollTop=scroll;
        const marker=rail.querySelector('[aria-current="true"]');
        if(marker&&(playing||following||ended))rail.scrollTop=marker.offsetTop-rail.clientHeight/2;
        const box=el("verification");
        box.replaceChildren(Verification.fixed([check],now,offset,ended));
        if(ended&&report.matrix.core&&report.analysis?.measurements?.length){
            const summary=create("details");
            summary.append(create("summary","查看多轮对照"),Verification.measurements(report));
            box.prepend(summary);
        }
        const stats=el("checkStats");
        stats.replaceChildren(create("h2","验证进度"));
        const bar=create("progress");
        bar.max=checks.length;
        bar.value=visible.filter(e=>["passed","failed","cancelled"].includes(e.state)).length;
        bar.setAttribute("aria-label","已结束验证数");
        stats.append(bar);
        const metrics=create("dl");
        metrics.id="checkMetrics";
        stats.append(metrics);
        facts("checkMetrics",[["已记录步骤",now.filter(e=>e.state==="step").length],
            ["实测明细",data?.rows?.length??0]]);
        const info=create("details");
        info.append(create("summary","实验条件与验收标准"),create("p",check.scenario),create("p",check.expected));
        const isolation=history[0]?.isolation;
        if(isolation)info.append(create("p",isolation.cpus.length+" 个逻辑 CPU · "+
            (isolation.memoryMiB?isolation.memoryMiB+" MiB 上限":"未单设内存上限")+" · "+isolation.timeout+" 秒超时"));
        stats.append(info);
    }
    const charts=el("hostCharts");
    const frame=samples.length+"/"+Math.floor(elapsed/100);

    charts.dataset.sampleCount=samples.length;
    const peak=samples.reduce((n,p)=>Math.max(n,p.mib),0);
    const low=samples.reduce((n,p)=>Math.min(n,p.mib),peak);
    const lastSample=samples.at(-1);
    el("memoryTime").textContent=lastSample?seconds(lastSample.ms):"";
    charts.replaceChildren();
    if(lastSample){
        const floor=Math.max(0,Math.floor(low)-1), ceiling=Math.ceil(peak)+1;
        const card=graph("进程内存",samples.slice(-80),"mib"," MiB",ceiling,"#08785f",floor);
        card.append(create("small","PSS · "+floor+" – "+ceiling+" MiB"));
        charts.append(card);
    }else{
        const rss=data?.rows?.at(-1)?.rss;
        charts.append(create("p",rss!=null?"进程峰值 RSS · "+rss+" MiB":ended?"此记录没有内存采样":"等待内存采样"));
    }
    const eventsSoFar=now.filter(e=>e.state!=="sample");
    const span=Math.max(1,Math.min(elapsed,(history.at(-1)?.ms??offset)-start));
    const bucket=Math.max(100,Math.ceil(span/2000)*100);
    const activity=Array.from({length:Math.floor(span/bucket)+1},(_,i)=>({ms:i*bucket,total:0}));
    for(const e of eventsSoFar)activity[Math.floor((e.ms-start)/bucket)].total++;
    charts.append(graph("事件 / "+(bucket/1000).toFixed(1)+" 秒",activity,"total","",Math.max(1,...activity.map(a=>a.total)),"#286fb5"));
    facts("liveReadings",[["峰值 PSS",lastSample?peak.toFixed(1)+" MiB":"—"],["内存采样",samples.length]]);
    el("note").textContent="按采样顺序显示最近 80 个内存点和 分时事件数。时间从本项验证开始计算，峰值统计到当前进度。";
}

// Every count and jump is derived from the same playhead as the tile canvas.
function moduleActivity(topic,jobs){
    const box=el("moduleActivity");
    box.replaceChildren();
    const accessible=jobs.filter(j=>j.events.length);
    if(!accessible.length)return;
    const memory=topic==="内存管理", recovery=topic==="故障恢复";
    const storage=topic==="文件系统";
    const type=memory?["source-shared","source-inode"]:recovery?["requeued","commit_failed"]:
        storage?["saving","committed"]:["dispatched","started"];
    const names=memory?["共享原图","镜像读取"]:recovery?["重新入队","提交失败"]:
        storage?["写入镜像","持久化完成"]:["派发","开始计算"];
    const rows=accessible.map(job=>{
        const hits=type.map(state=>job.events.filter(e=>e.state===state));
        return {job,hits};
    });
    const title=memory?"原图读取":recovery?"故障与重派":storage?"图块持久化":"派发与计算";
    const heading=uiHeading("h3",title,accessible.length+" 份作业");
    const list=create("div");
    for(const {job,hits} of rows){
        const line=create("div");
        const condition=job.filename?.match(/共享池(?:关闭| [0-9]+ MiB)/)?.[0];
        const button=create("button",(condition?condition+" · ":"")+job.owner+"  #"+job.id+"  "+labels[job.state]);
        button.onclick=()=>pick(job.key,job.events.at(-1).tile);
        line.append(button);
        for(const [i,items] of hits.entries()){
            const b=create("button",names[i]+" "+items.length);
            b.disabled=!items.length;
            if(items.length){
                const event=items.at(-1);
                b.title="定位到最近一次"+names[i]+" · 图块 "+event.tile;
                b.onclick=()=>{seekTo(current.trial.start+event.time_ms);pick(job.key,event.tile);};
            }
            line.append(b);
        }
        const bar=create("progress");
        bar.max=job.tiles||1;bar.value=job.committed;
        bar.setAttribute("aria-label",job.filename+" 已提交 "+job.committed+" 块");
        line.append(bar);list.append(line);
    }
    box.append(heading,list);
}
function paint(){
    current=Playback.at(record,position);
    const {trial,index,offset,jobs}=current;
    const id=trial.start+"/"+trial.id;
    if(previousTrial!==id){
        previousTrial=id;selectedKey=null;selectedTile=0;moduleView=!!trial.special;archive=false;
    }
    if(recording||el("owner").dataset.id!==id){
        el("owner").dataset.id=id;
        const owner=el("owner").value;
        const users=[...new Set(record.trials.flatMap(t=>t.jobs?.map(j=>j.owner)||[]))];
        el("owner").replaceChildren(new Option("全部测试用户",""),...users.map(u=>new Option(u,u)));
        if(users.includes(owner))el("owner").value=owner;
    }
    el("trial").value=index;
    clock();
    const active=trial.events?.findLast(e=>e.ms<=offset&&e.state==="running");
    const check=trial.checks?.find(c=>c.id===active?.id)||trial.checks?.[0];
    const category=active?.topic||check?.group||categories.get(check?.source||check?.id||trial.category||report.plan?.category||example?.replace("example-",""));
    const topic=category==="图像处理"?"功能验证":category||"功能验证";
    const imageOnly=trial.special&&trial.checks.length===1&&["images","verify"].includes(check?.id);
    const hasModule=trial.special?!imageOnly:!!category&&!["图像处理","进程管理"].includes(category);
    if(!hasModule)moduleView=false;
    const inspection=moduleView&&!!trial.special;
    const nav=moduleView?"moduleNav":archive?"archiveNav":"workbenchNav";
    document.body.dataset.view=archive?"archive":"workbench";
    for(const id of ["moduleNav","archiveNav","workbenchNav"]){
        if(id===nav)el(id).setAttribute("aria-current","page");
        else el(id).removeAttribute("aria-current");
    }
    el("moduleNav").hidden=!hasModule;
    el("moduleNav").textContent=topic;
    el("workspaceTitle").textContent=moduleView?topic:archive?"作业记录":"图像处理";
    el("jobsTitle").textContent=archive?"已提交作业":"当前作业";
    el("trial").hidden=record.trials.length<2;
    const job=jobList();
    focusedJob=job?.key;
    el("openThumbs").hidden=!visible.length;
    window.updateThumbs?.();
    document.body.classList.toggle("inspection",inspection);
    el("jobTools").hidden=el("memoryPanel").hidden=false;
    el("checkRail").hidden=el("checkStats").hidden=!inspection;
    el("adminDispatch").hidden=false;
    el("jobDetails").hidden=el("workspace").hidden=moduleView||!job;
    el("verification").hidden=!moduleView&&hasModule;
    el("empty").hidden=moduleView||!!job;
    el("emptyCopy").textContent=trial.error||(trial.special&&!trial.jobs.length?
        (recording?"正在等待验证作业的图块事件":"该记录没有可重放的作业事件，可在「"+topic+"」查看实测验证。"):
        "可拖动上方进度条，查看作业和执行端的状态。");
    const model=timelineModel(jobs.map(j=>({job:j,events:j.events})));
    monitor(model);
    if(!moduleView&&job)drawJob(job,model);
    el("moduleActivity").hidden=!moduleView;
    if(moduleView)moduleActivity(topic,trial.special?jobs.filter(j=>j.check===check?.id&&!j.companion):jobs);
    if(inspection){
        inspectChecks(trial,offset);
        const related=jobs.filter(j=>j.check===check?.id&&j.companion&&j.state!=="waiting");
        const links=el("moduleJobs");
        links.replaceChildren(...related.slice(-12).map(j=>{
            const b=create("button",(j.companion?"独立照片验证":j.filename)+"　"+j.committed+"/"+j.tiles);
            b.dataset.active=String(j.key===job?.key);
            b.onclick=()=>pick(j.key,j.events.at(-1)?.tile??0);
            return b;
        }));
        links.hidden=!related.length;
        return;
    }
    lastSpecial=null;
    el("moduleJobs").hidden=true;
    if(imageOnly){
        const signature=trial.start+"/"+trial.events.filter(e=>e.ms<=offset).length+"/"+recording;
        if(el("verification").dataset.snapshot!==signature){
            el("verification").dataset.snapshot=signature;
            el("verification").replaceChildren(Verification.fixed(trial.checks,trial.events,offset,!recording&&position>=trial.end));
        }
        return;
    }
    delete el("verification").dataset.snapshot;
    if(moduleView||!hasModule)el("verification").replaceChildren(Verification.workload(jobs,trial,trial.live,trial.options,
        trial.fault,!trial.live&&position>=trial.end,offset));
}
function install(watch){
    const next=Playback.prepare(report,variant,watch);
    if(!next.trials.length){
        if(recording)return;
        throw Error("没有可回放的作业事件，请在测试报告中查看执行情况。");
    }
    if(!report.environment?.dispatchVersion)el("runName").textContent=report.plan.name+" · 旧版调度记录";
    const first=!record;
    record=next;
    el("notice").hidden=true;
    el("controls").hidden=el("trial").hidden=el("jobArticle").hidden=false;
    el("seek").max=record.duration;
    const trial=el("trial");
    if(trial.options.length!==record.trials.length){
        trial.replaceChildren(...record.trials.map((t,i)=>new Option(t.special?(t.checks?.map(c=>c.title).join(" / ")||"功能验证"):"第 "+t.rep+" 轮 · 方案 "+t.id,i)));
    }
    if(recording&&(first||following))return follow();
    if(!recording&&(first||following)&&(report.plan?.special||report.matrix.core)){
        pause();position=record.duration;paint();return;
    }
    if(!recording&&(first||following)){
        pause();
        const special=record.trials.find(t=>t.special&&t.events.some(e=>e.evidence?.kind));
        if(special){
            position=record.duration;
            paint();
            return;
        }
        position=0;play();return;
    }
    position=Math.min(position,record.duration);
    if(!playing)paint();
}
function nameRun(name){
    el("runName").textContent=name;
    document.title=name+" · 测试回放 · ImageNexus";
}
let observedPhase;
async function watch(){
    try{
        if(example){
            report=await get("replays/"+encodeURIComponent(example));
            nameRun(report.plan.name);
            return install();
        }
        if(!/^matrix-[a-z0-9_]+$/.test(key))throw Error("无效的测试编号");
        const snapshot=await get(path+"/watch");
        const s=snapshot.status;
        nameRun(s.name);
        recording=s.status==="running";
        if(!recording||!report||s.phase!==observedPhase||(s.phase!=="verification"&&s.completed!==report.trials.length)){
            report=(await get(path)).report;
            observedPhase=s.phase;
        }
        if(!recording){
            if(!report?.trials?.length&&!report?.verification?.length)throw Error(s.error||"未录制到可回放的组次。");
            return install();
        }
        if(!record){
            el("mode").textContent="正在录制";
            el("notice").textContent="正在准备隔离测试实例 · "+s.completed+" / "+(s.total||"—")+" 组次";
        }
        if(report)install(snapshot);
        setTimeout(watch,550);
    }catch(e){
        pause();
        el("mode").textContent="无法回放";
        el("notice").hidden=false;
        el("notice").textContent=e.message;
        console.error(e);
    }
}
get("testing/catalog").then(({groups,deleted=[]})=>{
    for(const group of [...groups,...deleted]){
        categories.set(group.code,group.topic);
        if(group.check)categories.set(group.check,group.topic);
    }
    if(current)paint();
}).catch(()=>{});
get("me").then(info=>{user=info;window.applyPreferences(info.name);}).catch(()=>{});
watch();
