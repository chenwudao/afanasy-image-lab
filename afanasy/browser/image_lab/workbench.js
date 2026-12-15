"use strict";
// Keep the accessible name and the visual hierarchy independent of punctuation.
function uiHeading(target, name, ...metadata){
    const heading=typeof target==="string"?create(target):target;
    heading.replaceChildren(document.createTextNode(String(name)));
    for(const value of metadata){
        if(value==null||value==="")continue;
        const tag=create("span",String(value));
        tag.className="ui-meta";
        heading.append(tag);
    }
    return heading;
}
const policies = {
    priority:"严格优先级", fifo:"同级 FIFO", weighted:"同级双块轮转",
    sjf:"同级短作业", fair:"同级用户轮转", aging:"同级等待老化", adaptive:"同级自适应"
};
function dispatchReason(d) {
    if(!d)return "";
    if(d.slots){
        const why=d.quota_limited?(d.slots===1?"单端连续 3 次急件已用完额度":
            "急件已用 "+d.urgent_running+"/"+d.urgent_limit+" 个执行端，普通件获得保留位"):
            d.priority==="high"?"急件优先":"普通件";
        return why+" · "+policies[d.rule]+" · 就绪序号 "+d.ready_order+" · 等待 "+d.waited_ms+" ms";
    }
    // Earlier recordings used cross-class strategies.
    if(d.rule==="interleave")return "普通块达到等待阈值，两级交替派发，同级按用户轮转。";
    const name=d.policy==="adaptive"?"自适应选用"+policies[d.rule]:policies[d.rule];
    const high=d.priority==="high";
    let why=high?"急件优先":"按就绪顺序";
    if(d.rule==="fifo") why="仅按入队次序";
    if(d.rule==="sjf") why=d.tiles+" 块 ÷ 权重 "+d.weight+" = "+Number((d.tiles/d.weight).toFixed(2))+"，修正成本最低";
    if(d.rule==="fair") why="轮到该用户，用户内急件优先";
    if(d.rule==="weighted") why=d.both_ready?(high?"急件配额第 "+(d.high_streak+1)+"/3 块":"已连续派发 3 个急件块，轮到普通块"):"仅本级有可派发块";
    if(d.rule==="aging" && !high && d.waited_ms>=d.aging_ms) why="达到 "+d.aging_ms+" ms，提至急件级后按入队顺序";
    return name+"策略下，"+(high?"急件":"普通作业")+why+"。就绪序号 "+d.ready_order+"，等待 "+d.waited_ms+" ms。";
}

function renderTileHistory({tileEvents,selected,runs,done,events,jobEventTime,listedJob}){
    const history=tileEvents.get(selected)||[], attemptsForTile=runs.filter(r=>r.start.tile===selected);
    el("attemptSummary").hidden=attemptsForTile.length<2;
    el("attemptSummary").replaceChildren(...attemptsForTile.map(({start,end,commit,failure})=>{
        const result=commit?"已提交":failure?"提交失败":end?.state.startsWith("signal-")
            ? "信号 "+end.state.split("-")[1]+" 退出":end?"已退出":"计算中";
        const chip=create("span");
        chip.append(create("span",start.attempt===1?"首次计算":"第 "+(start.attempt-1)+" 次重试"),
            create("code","进程 "+start.pid),create("strong",result));
        return chip;
    }));
    uiHeading(el("historyTitle"),"图块 "+selected+" 的执行历史","距作业开始");
    const native=new TaskItem(null,null,selected);native.element=create("div");native.monitor={document};native.init();
    native.elName.textContent="图块 "+selected;
    native.updateProgress({state:done.has(selected)?"DON":attemptsForTile.some(r=>!r.end)?"RUN":"RDY",
                           str:attemptsForTile.length,err:history.filter(e=>e.state==="killed"||e.state==="failed").length});
    native.elState.textContent=({DON:"已提交",RUN:"计算中",RDY:"待派发"})[native.params.state];
    if(!done.has(selected) && !attemptsForTile.some(r=>!r.end)){
        if(listedJob?.state?.includes("OFF")) native.elState.textContent=listedJob.paused?"已暂停":"已取消";
        else if(listedJob?.state?.includes("ERR")) native.elState.textContent="计算失败";
    }
    native.elStarts.textContent="计算 "+native.params.str+" 次";
    native.elErrors.textContent="失败 "+native.params.err+" 次";
    native.elName.title="图块编号";
    native.elState.title="当前状态";
    native.elStarts.title="执行尝试";
    native.elErrors.title="失败次数";
    el("nativeTask").replaceChildren(native.element);
    el("history").replaceChildren(...history.map(e=>{
        const state=labels[e.state]||e.state.replace(/^signal-/,"信号退出 ").replace(/^exit-/,"退出码 ");
        const row=create("li"), time=jobEventTime(e.time_ms,events[0]?.time_ms,"图块 "+e.tile,state);
        const detail=create("div");
        detail.className="event-info";
        row.dataset.state=e.state;
        if(e.attempt && attemptsForTile.length>1) detail.append(create("small","第 "+e.attempt+" 次计算"));
        detail.append(create("strong",state));
        if(e.worker) detail.append(create("span",workerStyle(e.worker).label));
        if(e.pid && (e.state==="started"||e.state.startsWith("signal-"))){
            const pid=create("code","PID "+e.pid);
            pid.title="执行本次图块计算的进程编号";
            detail.append(create("span",e.state==="started"?"执行进程":"退出进程"),pid);
        }
        if(e.state==="dispatched"){
            detail.append(create("span","派发序号 "+e.dispatch_sequence));
            if(e.decision){
                const text=dispatchReason(e.decision);
                detail.append(window.helpNote?window.helpNote("派发依据",text):create("small",text));
            }
        }
        row.append(time,detail);
        return row;
    }));
}

function renderCanvas({width,height,side,cols,rows,total,done,tileState,pick,job,key,selected,tileUrl,preview}) {
    const large=total>128;
    const uneven=!job.grid_x&&((cols>1&&width%side!==0)||(rows>1&&height%side!==0));
    el("equalTilesLabel").hidden=large||!uneven;
    el("canvas").hidden=large;
    el("largeCanvas").hidden=!large;
    if(large) {
        const map=el("tileMap"), ctx=map.getContext("2d");
        map.width=480;map.height=Math.max(96,Math.min(480,Math.round(480*height/width)));
        const cellWidth=map.width/cols,cellHeight=map.height/rows;
        for(let tile=0;tile<total;tile++){
            const state=tileState(tile);
            ctx.fillStyle=state.label==="已完成"?"#248472":state.label==="运行中"?"#edbd63":"#d8e0e5";
            ctx.fillRect((tile%cols)*cellWidth,Math.floor(tile/cols)*cellHeight,Math.max(1,cellWidth-1),Math.max(1,cellHeight-1));
            const assignment=state.assignment;
            if(assignment&&(state.label==="运行中"||assignment.latest)){
                const appearance=workerStyle(assignment.worker);
                const x=(tile%cols)*cellWidth, y=Math.floor(tile/cols)*cellHeight;
                ctx.strokeStyle=appearance.color;
                ctx.lineWidth=Math.min(2,cellWidth/2,cellHeight/2);
                ctx.strokeRect(x,y,cellWidth,cellHeight);
                if(cellWidth>=22&&cellHeight>=16){
                    ctx.font="bold 10px system-ui";
                    ctx.fillStyle=appearance.color;
                    ctx.fillText(appearance.badge,x+3,y+12);
                }
            }
        }
        ctx.strokeStyle="#143f5a";ctx.lineWidth=2;
        ctx.strokeRect((selected%cols)*cellWidth,Math.floor(selected/cols)*cellHeight,cellWidth,cellHeight);
        map.onclick=e=>{
            const bounds=map.getBoundingClientRect();
            const col=Math.min(cols-1,Math.floor((e.clientX-bounds.left)*cols/bounds.width));
            const row=Math.min(rows-1,Math.floor((e.clientY-bounds.top)*rows/bounds.height));
            pick(key,Math.max(0,row*cols+col));
        };
        const input=el("tileNumber");
        input.max=total-1;
        if(document.activeElement!==input) input.value=selected;
        input.onchange=()=>pick(key,Math.max(0,Math.min(total-1,Math.trunc(Number(input.value))||0)));
        const thumbnail=el("tileInspectImage");
        thumbnail.hidden=!done.has(selected);
        if(preview){
            thumbnail.hidden=true;
            const crop=el("tileCrop");
            crop.hidden=!done.has(selected);
            if(!crop.hidden)preview(crop,selected);
            return;
        }
        const source=tileUrl(selected);
        if(!thumbnail.hidden&&thumbnail.getAttribute("src")!==source) thumbnail.src=source;
        return;
    }
    const grid=el("canvas");
    while(grid.children.length>total)grid.lastElementChild.remove();
    grid.style.aspectRatio=width+"/"+height;
    grid.style.gridTemplateColumns="repeat("+cols+", minmax(0, 1fr))";
    grid.style.gridTemplateRows="repeat("+rows+", minmax(0, 1fr))";
    const equal=uneven&&el("equalTiles").checked;
    if(!job.grid_x&&!equal&&cols>1)grid.style.gridTemplateColumns="repeat("+(cols-1)+",minmax(0,1fr)) minmax(0,"+((width-(cols-1)*side)/side)+"fr)";
    if(!job.grid_x&&!equal&&rows>1)grid.style.gridTemplateRows="repeat("+(rows-1)+",minmax(0,1fr)) minmax(0,"+((height-(rows-1)*side)/side)+"fr)";
    if(job.grid_x){
        const tracks=(size,n)=>Array.from({length:n},(_,i)=>
            "minmax(0,"+(Math.floor((i+1)*size/n)-Math.floor(i*size/n))+"fr)").join(" ");
        grid.style.gridTemplateColumns=tracks(width,cols);
        grid.style.gridTemplateRows=tracks(height,rows);
    }
    for(let t=0;t<total;t++){
        let b=grid.children[t];
        if(!b){
            b=create("button");
            b.className="tile";
            const number=create("span",String(t)), badge=create("span");
            number.className="tile-number";
            badge.className="tile-worker";
            badge.hidden=true;
            b.append(number,badge);
            b.setAttribute("aria-label","图块 "+t);

            grid.append(b);
        }
        b.onclick=()=>pick(key,t);
        const {label:state,retry,assignment}=tileState(t);
        const appearance=assignment ? workerStyle(assignment.worker) : null;
        const badge=b.querySelector(".tile-worker");
        badge.hidden=!appearance?.badge;
        badge.textContent=appearance?.badge||"";
        b.dataset.worker=assignment?.worker||"";
        b.style.setProperty("--worker-color",appearance?.color||"");
        b.title="图块 "+t+"，"+state+(appearance?"，"+appearance.label:"");
        b.classList.toggle("running",state==="运行中");
        b.classList.toggle("worker-outline",Boolean(appearance?.badge&&(state==="运行中"||assignment.latest)));
        b.classList.toggle("retry",retry);
        b.classList.toggle("selected",t===selected);
        if(preview){preview(b,t);continue;}
        if(!done.has(t)) b.querySelector("img")?.remove();
        if(done.has(t)&&!b.querySelector("img")){const img=create("img");img.alt="已处理图块 "+t;img.src=tileUrl(t);b.append(img);}
    }
}

function facts(element, pairs) {
    if(typeof element==="string")element=el(element);
    element.replaceChildren(...pairs.filter(([,value])=>value!=null).map(([label,value])=>{
        const group=create("div");
        group.append(create("dt",label),create("dd",String(value)));
        return group;
    }));
}
function showLayoutDecision(job,events,cols,rows,op,playback){
    const panel=el("layoutDecision"), route=job.route, info=route?.explanation;
    if(panel.dataset.key!==job.key){
        panel.dataset.key=job.key;
        panel.open=false;
    }
    const total=cols*rows, area=job.width*job.height, active=new Set();
    let peak=0;
    for(const event of events){
        const id=event.tile+"/"+event.attempt;
        if(event.state==="started")active.add(id);
        if(/^(exit-|signal-|committed|failed)/.test(event.state))active.delete(id);
        peak=Math.max(peak,active.size);
    }
    const slots=route?.planned_slots==null?null:Math.min(total,route.planned_slots);
    const reasons={
        parallel_sample:"单图并行演示，分为 "+total+" 块",grid:"指定网格",side:"指定图块边长",rule:"命中自定义分块规则",
        protected:"资源保护模式",gpu:"按 GPU 路径规划",geometry:"图片尺寸超出快速规划范围",
        headroom:"内存余量不足，沿用保守布局",fallback:"按基础策略分块"
    };
    let reason=reasons[info?.source]||"未记录决策依据";
    const notes=[];
    if(info?.source==="parallel_sample"){
        notes.push("同一张图按 "+cols+" × "+rows+" 分块。实际参与数以执行事件为准，多个图块可能由同一进程计算。");
    }else if(info?.source==="cpu"){
        const reduced=info.shared_cap<info.before_sharing && info.demand>info.shared_cap;
        if(info.small_peer)reason="小图整图处理，优先多图并行";
        else if(reduced)reason="与其他作业共享执行端";
        else if(info.demand===1)reason="像素数未达到双端并行门槛";
        else if(info.demand>info.before_sharing){
            reason=info.memory_cap===info.before_sharing?"内存余量限制并发":
                info.cpu_cap===info.before_sharing && info.cpu_cap<info.workers?"CPU 预算限制并发":
                info.slot_cap<info.workers?"当前派发上限限制并发":"已达到执行端上限";
        }else reason="按算子计算量分块";
        notes.push(op+"在本次配置下从 "+info.threshold.toLocaleString()+" 像素起考虑双端并行。仅按像素数估算的并行度为 "+info.demand+"，结合 CPU、派发上限和内存预算，可用上限为 "+info.before_sharing+" 个。");
        if(info.peers)notes.push("提交时另有 "+info.peers+" 个在途作业，分配给新作业的并发上限为 "+info.shared_cap+" 个。");
        if(info.small_peer)notes.push("存在竞争且图片不超过 150 万像素，优先让不同图片同时处理。");
        if(info.buffer_tiles>slots){
            reason+="，额外分块控制内存";
            notes.push("单块 RGB 缓冲按 12 MiB 限制，至少需要 "+info.buffer_tiles+" 块。图块可分批执行。");
        }
    }else if(!info)notes.push("此记录没有提交时的决策快照，仅展示已保存的布局和事件。");
    else if(info.protected)notes.push("资源保护已生效，单个作业最多使用一个执行端。");
    el("layoutReason").textContent=reason;
    facts(el("layoutFacts"),[
        ["原图",job.width+" × "+job.height],["像素数",area.toLocaleString()],["处理方式",op],
        ["配置执行端",info?.workers],["其他在途作业",info?.peers],
        ["规划内存余量",info?.headroom_mib==null?null:info.headroom_mib+" MiB"],
        ["图块总数",total],["计划并行度",slots==null?null:slots+" 端"],
        ["参与派发的执行端",new Set(events.filter(e=>e.state==="dispatched"&&e.worker).map(e=>e.worker)).size||"—"],
        ["参与计算的进程",new Set(events.filter(e=>e.state==="started"&&e.pid).map(e=>e.pid)).size],
        [playback?"回放至此的并发峰值":"已观测并发峰值",peak?peak+" 块":"暂无记录"]
    ]);
    notes.push("并发峰值按本作业已收到的图块开始与退出事件统计。");
    el("layoutExplanation").textContent=notes.join("");
    return (total===1?"整图":cols+" × "+rows)+(slots==null?"":" · 计划 "+slots+" 端");
}

function drawHostCharts(samplesHost){
    const dark=document.documentElement.dataset.mode==="dark";
    const charts=[["cpu","服务器 CPU",dark?"#8ac3ff":"#286fb5"],["ram","服务器内存",dark?"#62dbba":"#08785f"]];
    el("hostCharts").replaceChildren(...charts.map(([id,title,color])=>{
        const card=create("section"), head=create("div"), canvas=create("canvas");
        const v=samplesHost.at(-1)[id];
        head.append(create("span",title),create("strong",v==null?"—":v.toFixed(1)+"%"));
        canvas.width=460;canvas.height=112;
        canvas.setAttribute("aria-label",title+"最近 40 次采样");
        const ctx=canvas.getContext("2d");
        ctx.fillStyle=color+"09";ctx.fillRect(0,0,460,112);
        ctx.fillStyle=color+"25";
        for(let i=0;i<460;i+=46)ctx.fillRect(i,0,1,112);
        for(let i=0;i<112;i+=28)ctx.fillRect(0,i,460,1);
        const pts=samplesHost.map((s,i)=>[454-(samplesHost.length-1-i)*11.5,s[id]]);
        ctx.strokeStyle=color;ctx.lineWidth=4;ctx.beginPath();
        let start=true;
        for(const [x,value] of pts){
            if(!Number.isFinite(value)){start=true;continue;}
            const y=106-value;
            if(start)ctx.moveTo(x,y);else ctx.lineTo(x,y);
            start=false;
        }
        ctx.stroke();
        if(v!=null){ctx.fillStyle=color;ctx.beginPath();ctx.arc(454,106-v,5,0,Math.PI*2);ctx.fill();}
        card.append(head,canvas);
        return card;
    }));
}
