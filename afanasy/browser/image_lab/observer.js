"use strict";
const el=id=>document.getElementById(id);
const create=(tag,text="")=>Object.assign(document.createElement(tag),{textContent:text});
function timeButton(ms,origin,caption,label){
    const button=create("button",label);
    button.className="time-point";
    button.title=caption;
    button.onclick=()=>seekTo(current.trial.start+Math.min(ms,current.trial.end-current.trial.start));
    return button;
}

const query=new URLSearchParams(location.search);
const key=query.get("run"), example=query.get("case"), variant=Number(query.get("variant"));
const path="testing/records/"+key;
const labels={gray:"灰度",invert:"反色",gaussian:"高斯模糊",median:"中值滤波",sobel:"Sobel",
    waiting:"待提交",sending:"提交中",queued:"排队",running:"计算中",done:"已完成",error:"校验异常",rejected:"被拒绝",
    "source-shared":"读取共享原图","source-inode":"从镜像读取原图",saving:"写入镜像",recovered:"已恢复提交",
    killed:"已终止",failed:"失败",dispatched:"已派发",started:"开始计算","exit-0":"计算结束",committed:"持久化完成",requeued:"重新入队",
    commit_failed:"提交失败","cuda-computed":"CUDA 计算完成","cuda-fallback":"转 CPU 计算"};
const finished=j=>["done","error","rejected"].includes(j.state);
const seconds=ms=>(ms/1000).toFixed(2)+" 秒";
let report,record,current,position=0,playing=false,timer,lastTick,recording=false,following=false;
let lastSpecial=null;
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
function facts(id,values){
    el(id).replaceChildren(...values.map(([label,value])=>{
        const row=create("div");
        row.append(create("dt",label),create("dd",value));
        return row;
    }));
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
    el("prev").disabled=current.index===0&&position===0;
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
el("prev").onclick=()=>seekTo(record.trials[Math.max(0,current.index-1)].start);
el("next").onclick=()=>seekTo(current.trial.end);
el("trial").onchange=()=>seekTo(record.trials[+el("trial").value].start);
el("owner").onchange=()=>{selectedKey=null;paint();};
document.addEventListener("keydown",e=>{
    if(!current||e.altKey||e.ctrlKey||e.metaKey||e.target.closest("input,select,button,summary,[tabindex]"))return;
    if(e.code==="Space"){e.preventDefault();play();}
    if(e.key==="ArrowRight"||e.key==="ArrowLeft"){
        e.preventDefault();seekTo(position+(e.key==="ArrowRight"?1:-1)*(e.shiftKey?5000:1000));
    }
});

function navigate(history){
    archive=history;
    document.body.dataset.view=history?"archive":"workbench";
    el("workspaceTitle").textContent=history?"作业记录":"图像处理";
    el("jobsTitle").textContent=history?"已提交作业":"当前作业";
    el(history?"archiveNav":"workbenchNav").setAttribute("aria-current","page");
    el(history?"workbenchNav":"archiveNav").removeAttribute("aria-current");
    if(current)paint();
}
el("archiveNav").onclick=()=>navigate(true);
el("workbenchNav").onclick=()=>navigate(false);
function pick(key,tile=0){
    if(el("owner").value&&!current.jobs.some(j=>j.key===key&&j.owner===el("owner").value))el("owner").value="";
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
                const state=j.rejected?"rejected":j.done_ms==null?"running":j.pixelErrors?"error":"done";
                history.push({...j,state,start:t.start,span:t.end-t.start,group:t.id,rep:t.rep});
            }
        }
    }
    visible=recent.filter(j=>!archive||j.state!=="waiting").map(j=>({...j,start:trial.start,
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
            if(archive)b.append(create("small","第 "+j.rep+" 轮 · 方案 "+j.group+" · #"+j.id));
            b.onclick=()=>selectJob(j);
            return b;
        }));
    }
    el("noJobs").textContent=visible.length?"":archive?"此时还没有提交记录":"当前没有作业";
    return job;
}
el("queueDetails").ontoggle=()=>{if(current)jobList();};

const map=create("canvas"), images=new Map();
el("canvas").append(map);
el("canvas").tabIndex=0;
function picture(path){
    if(!images.has(path)){
        const img=new Image();
        if(images.size>=16)images.delete(images.keys().next().value);
        images.set(path,img);
        img.onload=img.onerror=()=>{if(current&&!playing)paint();};
        img.src=urlFor(path);
    }
    const img=images.get(path);
    return img.naturalWidth?img:null;
}
function canvas(job){
    const {trial}=current;
    const [width,height]=trial.input.resolution;
    const route=job.route||{},side=route.side||Math.max(width,height);
    const cols=route.cols||Math.ceil(width/side), rows=route.rows||Math.ceil(height/side);
    const group=el("canvas");
    group.style.setProperty("--image-aspect",width/height);
    group.style.aspectRatio=width+" / "+height;
    const scale=Math.min(1040/width,770/height);
    map.width=Math.max(1,Math.round(width*scale));
    map.height=Math.max(1,Math.round(height*scale));
    const ctx=map.getContext("2d");
    const source=job.filename&&picture("testing/samples/"+encodeURIComponent(job.filename.split("/").at(-1)));
    const run=key||example;
    const result=job.preview&&job.committed&&/^matrix-[a-z0-9_]+$/.test(run)&&
        picture("testing/records/"+run+"/previews/"+job.preview);
    if(source)ctx.drawImage(source,0,0,map.width,map.height);
    const states=new Map(),workers=new Map();
    for(const e of job.events){
        states.set(e.tile,e.state);
        if(e.worker)workers.set(e.tile,workerStyle(e.worker));
    }
    const x=i=>Math.round(route.cols?i*map.width/cols:Math.min(i*side,width)*map.width/width);
    const y=i=>Math.round(route.rows?i*map.height/rows:Math.min(i*side,height)*map.height/height);
    if(selectedTile>=cols*rows)selectedTile=0;
    for(let tile=0;tile<cols*rows;tile++){
        const col=tile%cols,row=Math.floor(tile/cols);
        const left=x(col),top=y(row),w=x(col+1)-left,h=y(row+1)-top;
        const state=states.get(tile),worker=workers.get(tile);
        const done=state==="committed",active=state&&!done&&state!=="queued";
        if(done&&result){
            ctx.drawImage(result,left*result.width/map.width,top*result.height/map.height,
                w*result.width/map.width,h*result.height/map.height,left,top,w,h);
        }else{
            ctx.fillStyle=done?(source?"#13856922":"#63ab98"):active?"#efc885a8":"#edf1f4bc";
            ctx.fillRect(left,top,w,h);
        }
        if(w>=6&&h>=6){
            ctx.strokeStyle=active&&worker?worker.color:"#ffffffc9";ctx.lineWidth=active?5:2;
            ctx.strokeRect(left,top,w,h);
        }
        if(w>=72&&h>=46){
            ctx.font="600 22px sans-serif";
            ctx.fillStyle="#11232ed9";ctx.fillRect(left,top,54,32);
            ctx.fillStyle="white";ctx.fillText(tile,left+6,top+24);
            if(worker?.badge){
                ctx.fillStyle=worker.color;ctx.fillRect(left+w-60,top+h-32,60,32);
                ctx.fillStyle="white";ctx.fillText(worker.badge,left+w-54,top+h-8);
            }
        }
    }
    const c=selectedTile%cols,r=Math.floor(selectedTile/cols);
    ctx.strokeStyle="#1b405d";ctx.lineWidth=5;
    ctx.strokeRect(x(c)+3,y(r)+3,Math.max(1,x(c+1)-x(c)-6),Math.max(1,y(r+1)-y(r)-6));
    group.onclick=e=>{
        const rect=map.getBoundingClientRect();
        const col=Math.min(cols-1,Math.floor((e.clientX-rect.left)/rect.width*(route.cols||width/side)));
        const row=Math.min(rows-1,Math.floor((e.clientY-rect.top)/rect.height*(route.rows||height/side)));
        pick(job.key,Math.max(0,row*cols+col));
    };
    group.onkeydown=e=>{
        const step={ArrowLeft:-1,ArrowRight:1,ArrowUp:-cols,ArrowDown:cols}[e.key];
        if(step){e.preventDefault();pick(job.key,Math.max(0,Math.min(cols*rows-1,selectedTile+step)));}
    };
    el("canvasLayout").textContent=job.tiles?cols+" 列 × "+rows+" 行":"等待分块";
    el("tileDimensions").textContent=result?"成品预览":source?"原图 · 图块状态":"图块状态";
    el("progress").textContent="已提交 "+job.committed+" / "+(job.tiles||"—")+" 块";
    el("tileProgress").max=job.tiles||1;
    el("tileProgress").value=job.committed;
    el("historyTitle").textContent="单块执行历史 · 图块 "+selectedTile;
    el("history").replaceChildren(...job.events.filter(e=>e.tile===selectedTile).map(e=>{
        const row=create("li");
        row.append(timeButton(e.time_ms,0,"跳到此事件",seconds(e.time_ms)),
            create("span",[labels[e.state]||e.state,e.worker&&workerStyle(e.worker).label,
                e.pid&&"PID "+e.pid,e.attempt&&"第 "+e.attempt+" 次"].filter(Boolean).join(" · ")));
        return row;
    }));
}
function drawJob(job,model){
    const {trial,offset,jobs}=current;
    el("title").textContent=job.filename||"作业 "+job.id;
    el("state").textContent=job.state==="running"&&job.tiles&&job.committed===job.tiles?"正在汇总":labels[job.state];
    el("state").dataset.state=job.state;
    facts("summary",[["作业",job.owner+" · #"+job.id],["算子",labels[job.operation]||job.operation||"—"],
        ["尺寸",trial.input.resolution.join(" × ")],["优先级",job.urgent?"急件":"普通"],
        ["耗时",job.state==="waiting"?"—":seconds(Math.min(offset,job.done_ms??Infinity)-job.sent_ms)]]);
    canvas(job);
    el("context").textContent=trial.input.dataset;
    drawTimeline(el("timeline"),model,{key:job.key,tile:selectedTile,live:true,now:offset,pick});
}

function graph(title,points,field,unit,max,color){
    const card=create("section"),header=create("div"),chart=create("canvas");
    const last=points.at(-1)?.[field];
    header.append(create("span",title),create("strong",last==null?"—":last.toFixed(1)+unit));
    chart.width=460;chart.height=112;
    chart.setAttribute("aria-label",title+"最近 40 次采样");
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
        const x=454-(points.length-1-i)*11.5,y=106-100*Math.min(v/max,1);
        if(previous)ctx.lineTo(x,y);else ctx.moveTo(x,y);
        previous=true;
    });
    ctx.stroke();
    if(last!=null){ctx.beginPath();ctx.arc(454,106-100*Math.min(last/max,1),5,0,2*Math.PI);ctx.fill();}
    card.append(header,chart);
    return card;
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
        charts.push(graph("服务器 CPU",panels,"cpu_pct","%",100,"#286fb5"),
            graph("服务器内存",panels,"host_memory_pct","%",100,"#08785f"));
    }else{
        if(hasCPU)charts.push(graph("实例 CPU",samples,"cpuPct","%",100,"#286fb5"));
        charts.push(graph("实例内存",samples,"mib"," MiB",budget||Math.max(1,...samples.map(s=>s.mib)),"#08785f"));
    }
    el("hostCharts").replaceChildren(...charts);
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
    el("servicePanel").hidden=!panel?.processes?.length;
    if(!panel)el("serviceRows").replaceChildren();
    else{
        el("serviceRows").replaceChildren(...panel.processes.map(p=>{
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
    el("note").textContent=(panel?"服务器曲线来自测试当时的 Linux 采样，服务内存按 PSS 计。实例内存包含整个测试控制组。":"资源数据来自隔离测试实例。")+(hasCPU?"CPU 按分配的逻辑核数折算。":"这组没有 CPU 曲线采样。")+
        (trial.epochMs?"":"旧记录按作业首次事件对齐提交时间。")+"回放不会重新提交作业。";
}

function paint(){
    current=Playback.at(record,position);
    const {trial,index,offset,jobs}=current;
    const id=trial.start+"/"+trial.id;
    if(previousTrial!==id){
        previousTrial=id;selectedKey=null;selectedTile=0;
        const owner=el("owner").value;
        const users=[...new Set(record.trials.flatMap(t=>t.jobs?.map(j=>j.owner)||[]))];
        el("owner").replaceChildren(new Option("全部测试用户",""),...users.map(u=>new Option(u,u)));
        if(users.includes(owner))el("owner").value=owner;
    }
    el("trial").value=index;
    clock();
    const job=jobList();
    el("jobTools").hidden=trial.special&&!archive;
    el("memoryPanel").hidden=!!trial.special;
    el("workspace").hidden=!job;
    el("empty").hidden=!!job||!!trial.special;
    el("emptyCopy").textContent=trial.error||"可拖动上方进度条，查看作业和执行端的状态。";
    if(trial.special){
        const last=trial.events.findLast(e=>e.ms<=offset);
        if(lastSpecial===last&&last&&!recording&&position<trial.end)return;
        lastSpecial=last;
        el("verification").replaceChildren(Verification.fixed(trial.checks,trial.events,offset,!recording&&position>=trial.end));
        return;
    }
    lastSpecial=null;
    const model=timelineModel(jobs.map(j=>({job:j,events:j.events})));
    monitor(model);
    if(job)drawJob(job,model);
    el("verification").replaceChildren(Verification.workload(jobs,trial,trial.live,trial.options,
        trial.fault,!trial.live&&position>=trial.end,offset));
}
function install(watch){
    const next=Playback.prepare(report,variant,watch);
    if(!next.trials.length){
        if(recording)return;
        throw Error("没有可回放的作业事件，请在测试报告中查看执行情况。");
    }
    const first=!record;
    record=next;
    el("notice").hidden=true;
    el("controls").hidden=el("trial").hidden=el("jobArticle").hidden=false;
    el("seek").max=record.duration;
    const trial=el("trial");
    if(trial.options.length!==record.trials.length){
        trial.replaceChildren(...record.trials.map((t,i)=>new Option(t.special?(t.checks?.map(c=>c.title).join(" / ")||"专项验证"):"第 "+t.rep+" 轮 · 方案 "+t.id,i)));
    }
    if(recording&&(first||following))return follow();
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
        if(!recording||!report||s.completed!==report.trials.length){
            report=(await get(path)).report;
        }
        if(!recording){
            if(!report?.trials?.length)throw Error(s.error||"未录制到可回放的组次。");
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
get("me").then(info=>window.applyPreferences(info.name)).catch(()=>{});
watch();
