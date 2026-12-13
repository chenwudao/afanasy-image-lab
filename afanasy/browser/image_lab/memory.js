"use strict";

const memoryNames = {
    afserver:"调度器", afrender:"执行端", launcher:"启动器", web:"Web 服务",
    "af-image-worker":"计算进程", "af-image-fs":"存储与认证", sh:"子进程"
};
const mib = value => (value/1048576).toFixed(1)+" MiB";
const numberOf = n => (n || 0).toLocaleString("zh-CN");
let sampling=false, choosing=false;

function drawMemoryCurve(samples) {
    const canvas=el("memoryCurve");
    const scale=window.devicePixelRatio || 1, width=canvas.clientWidth, height=canvas.clientHeight;
    if (!width || !height) return;
    canvas.width=Math.round(width*scale);
    canvas.height=Math.round(height*scale);
    const ctx=canvas.getContext("2d");
    ctx.scale(scale,scale);
    const left=55, right=width-12, top=12, bottom=height-28;
    const max=Math.max(32,Math.ceil(Math.max(...samples)/1048576/32)*32);
    ctx.font='12px "Segoe UI",sans-serif';
    ctx.fillStyle="#52686b";
    ctx.textAlign="right";
    for(let i=0;i<=4;i++){
        const y=bottom-(bottom-top)*i/4;
        ctx.fillText(String(max*i/4),left-10,y+4);
        ctx.fillStyle="#e0e9e7";
        ctx.fillRect(left,y,right-left,1);
        ctx.fillStyle="#52686b";
    }
    ctx.fillText("MiB",left-10,height-6);
    ctx.fillText("现在",right,height-6);
    ctx.textAlign="left";
    ctx.fillText("较早",left,height-6);
    const points=samples.map((v,i)=>[right-(samples.length-i-1)*(right-left)/59,bottom-v/1048576/max*(bottom-top)]);
    const line=new Path2D();
    points.forEach(([x,y],i)=>i ? line.lineTo(x,y) : line.moveTo(x,y));
    ctx.lineWidth=2.3;
    ctx.strokeStyle="#08765e";
    ctx.stroke(line);
    line.lineTo(right,bottom);
    line.lineTo(points[0][0],bottom);
    const shade=ctx.createLinearGradient(0,top,0,bottom);
    shade.addColorStop(0,"rgba(24,154,118,.23)");
    shade.addColorStop(1,"rgba(24,154,118,.02)");
    ctx.fillStyle=shade;
    ctx.fill(line);
    ctx.fillStyle="#08765e";
    ctx.beginPath();
    ctx.arc(...points[points.length-1],4,0,Math.PI*2);
    ctx.fill();
}

function fillMemory(data) {
    const {budget,pool,io}=data;
    el("resourceStrip").hidden=data.host_memory_pct==null;
    const plan=data.hardware;
    el("serverPlan").hidden=!plan;
    if(plan){
        const mode=({legacy:"独立暂存",shared:"共享输出",async:"后台提交",fast:"事件驱动与后台提交"})[plan.pipeline];
        el("serverPlan").textContent="当前可用 "+plan.visible_cores+" 个核心组，配额折合 "+plan.cpu_budget+
          " 个逻辑 CPU。建议启动 "+plan.recommended_workers+" 个执行端，实际启动 "+plan.configured_workers+
          " 个。当前采用"+mode+"。";
    }
    const percent=value=>value==null?"—":value.toFixed(1)+"%";
    el("hostCpu").textContent=percent(data.cpu_pct);
    el("serviceCpu").textContent=percent(data.service_cpu_pct);
    el("hostRam").textContent=percent(data.host_memory_pct);
    el("gpuLoad").textContent=percent(data.gpu?.busy_pct);
    el("gpuFree").textContent=data.gpu?data.gpu.free_mib+" MiB":"未采样";
    el("routingSummary").textContent=data.degraded?"异常退出或内存不足，已降至单槽 CPU。排障后由维护人员用 --reset-protection 重启。":data.route==="auto"
        ?"新作业自动选择块长与计算后端。服务 CPU 按独立服务组的配额计算。"
        :"按启动配置分块。GPU 遥测仅在自动路由下采集。";
    el("goalBox").hidden=data.route!=="auto"||data.degraded;
    const manual=data.resource_mode==="manual";
    el("goalChoice").disabled=manual;
    el("goalForm").querySelector("button").disabled=manual;
    el("onlineStatus").hidden=!data.online;
    if(data.online) el("onlineStatus").textContent=(data.calibration_mode==="apply"?"已启用耗时修正。":"正在学习耗时，暂不修正评分。")+"本次启动已采纳 "+data.online.samples+
        " 份作业，"+data.online.ready+" 组配置达到校准样本量。跳过 "+data.online.skipped+" 份。";
    if(!editingGoal && document.activeElement!==el("goalChoice")){
        el("goalChoice").value=data.goal||"balanced";
        el("goalHint").textContent=goalNotes[el("goalChoice").value]+"。"+({resident:"CPU 进程按需常驻。",auto:"系统按作业选择是否复用进程。",isolated:"每次尝试使用独立进程。"}[data.compute]||"");
    }
    if(manual) el("goalHint").textContent="手动配置中。切换为自动配置后才可选择优化目标。";
    el("memoryTime").textContent="数据更新于 "+fmt(data.time_ms);
    el("pssValue").textContent=mib(data.pss);
    el("pssLimit").textContent=budget.limit?"软预算 "+mib(budget.limit):"未设软预算";
    el("pssPeak").textContent=mib(data.peak);
    el("reserveValue").textContent=mib(budget.reserved);
    el("refusals").textContent=numberOf(budget.refused);
    el("slotsValue").textContent=data.active_limit+" / "+data.maximum;
    const select=el("capacitySelect");
    select.disabled=true;
    el("capacityForm").hidden=true;
    if(select.options.length!==data.maximum+1){
        select.replaceChildren(new Option("自动调节","auto"));
        for(let i=1;i<=data.maximum;i++) select.add(new Option("固定 "+i+" 个",i));
    }
    if(!choosing && document.activeElement!==select)select.value=data.automatic?"auto":String(data.active_limit);
    el("capacityHint").textContent=data.automatic
        ? "就绪 "+data.ready+" 块，忙碌 "+data.busy+" 端。按积压和可用预算调整。"
        : "固定上限。减少槽位后，运行中的图块可继续完成。";
    const rows=Object.entries(data.by_process).sort((a,b)=>b[1]-a[1]).map(([name,bytes])=>{
        const row=create("div");
        row.append(create("span",memoryNames[name]||name),create("strong",mib(bytes)));
        return row;
    });
    el("processMemory").replaceChildren(...rows);
    el("poolValue").textContent=pool.capacity?mib(pool.used)+" / "+mib(pool.capacity):"未启用";
    facts(el("poolDetails"),[["驻留图片",pool.entries],["共享次数",numberOf(pool.hits)],["未命中",numberOf(pool.misses)],["已淘汰",numberOf(pool.evictions)]]);
    el("cacheTitle").textContent=data.cache_policy.toUpperCase()+" 镜像块缓存";
    el("cacheValue").textContent=io.accesses?(100*io.hits/io.accesses).toFixed(1)+"% 命中":"暂无访问";
    facts(el("cacheDetails"),[["每句柄块数",data.cache_blocks],["命中次数",numberOf(io.hits)],["总访问数",numberOf(io.accesses)],["读取调用",numberOf(io.preads)]]);
    const metrics=[["文件描述符 / 启动后采样峰值", (data.open_fds??"—")+" / "+(data.fd_peak??"—")],
        ["镜像读 / 写事务",numberOf(io.reads)+" / "+numberOf(io.writes)],
        ["元数据读取调用",numberOf(io.metadata_preads)],
        ["写锁累计等待",((io.lock_wait_ns||0)/1e6).toFixed(2)+" ms"],
        ["成品累计持久化",((io.persist_ns||0)/1e6).toFixed(2)+" ms"],
        ["虚拟地址空间合计",mib(data.virtual)],["常驻内存合计 RSS",mib(data.rss)],
        ["分摊交换空间",mib(data.swap)],["次缺页 / 主缺页",numberOf(data.minor)+" / "+numberOf(data.major)],
        ["镜像容量",mib(data.disk_bytes)],["单用户上传预算",budget.owner_limit?mib(budget.owner_limit):"不限"]];
    el("osReadings").replaceChildren(...metrics.flatMap(([k,v])=>[create("dt",k),create("dd",v)]));
    drawMemoryCurve(data.samples);
}

async function refreshMemory(){
    if(sampling || document.body.dataset.view!=="memory" || document.hidden)return;
    sampling=true;
    try{
        const data=await api("memory");
        if(el("recoveryLog").open && data.route){
            const changes=await api("health/history");
            const labels={exit:"退出",restart:"已启动替代进程",memory_pressure:"内存保护",restart_limit:"达到重启上限",unclean_restart:"异常退出后保护性重启",protection_reset:"已解除保护"};
            el("healthRows").replaceChildren(...(changes.length?changes.slice().reverse().map(item=>
                {
                    const row=create("li");
                    row.append(create("time",fmt(item.time_ms)),create("strong",labels[item.reason]||item.reason),
                               create("span",item.service));
                    if(item.pid) row.append(create("code","PID "+item.pid));
                    return row;
                }):[create("li","本实例暂无恢复事件")]));
        }
        if(data.samples?.length)fillMemory(data);
        else el("memoryTime").textContent="当前服务尚未提供内存采样";
    } catch(err){el("memoryTime").textContent="采样暂时不可用，"+err.message;}
    finally{sampling=false;}
}
el("memoryNav").onclick=()=>setView("memory");
let editingGoal=false;
const goalNotes={eco:"自动并发最多两槽，新作业使用 CPU",balanced:"兼顾派发开销与失败重算量",performance:"优先降低计算时间，仍受 CPU 和内存限制"};
el("goalChoice").onchange=()=>{
    editingGoal=true;
    el("goalHint").textContent=goalNotes[el("goalChoice").value]+"。尚未应用。";
};
el("goalForm").onsubmit=async event=>{
    event.preventDefault();
    try {
        await post("route-goal",{goal:el("goalChoice").value});
        el("goalHint").textContent="已应用。已有图块保持原布局，重启后恢复启动设置。";
        editingGoal=false;
    } catch(err){message(err);}
};
el("capacitySelect").onchange=()=>{choosing=true;};
el("capacityForm").onsubmit=async event=>{
    event.preventDefault();
    const raw=el("capacitySelect").value;
    if(!raw)return;
    try{
        await post("slots",{count:raw==="auto"?"auto":Number(raw)});
        el("capacityHint").textContent="已保存，等待下一次采样。";
        choosing=false;
    }catch(err){message(err);}
};
setInterval(refreshMemory,1500);

function replayCache(trace, capacity, policy) {
    const queue=[];
    const references=new Set();
    let hits=0, last="";
    for(const block of trace) {
        const index=queue.indexOf(block);
        if(index>=0) {
            hits++;
            last="命中 "+block;
            if(policy==="LRU")queue.push(queue.splice(index,1)[0]);
            if(policy==="Clock")references.add(block);
            continue;
        }
        last="读取 "+block;
        if(!capacity)continue;
        if(queue.length===capacity) {
            while(policy==="Clock" && references.delete(queue[0]))queue.push(queue.shift());
            last="淘汰 "+queue.shift()+"，读 "+block;
        }
        queue.push(block);
        if(policy==="Clock")references.add(block);
    }
    return {queue,hits,last};
}

function renderTrace(){
    const trace=el("traceInput").value;
    const position=Number(el("traceStep").value);
    const capacity=Number(el("traceCapacity").value);
    el("tracePosition").textContent="第 "+position+" / "+trace.length+" 次，访问 "+trace[position-1];
    el("traceLetters").replaceChildren(...Array.from(trace,(v,i)=>{
        const item=create("span",v);
        item.className=i===position-1?"current":i<position?"read":"";
        return item;
    }));
    const table=create("table");
    const header=table.createTHead().insertRow();
    for(const text of ["策略","当前缓存","本次操作","命中 / 访问","读取次数"])header.append(create("th",text));
    const body=table.createTBody();
    for(const policy of ["LRU","FIFO","Clock"]) {
        const {queue,hits,last}=replayCache(trace.slice(0,position),capacity,policy);
        const row=body.insertRow();
        for(const value of [policy,queue.join("  ")||"—",last,hits+" / "+position,position-hits])
            row.insertCell().textContent=value;
    }
    el("traceOutcome").replaceChildren(table);
}

// Rounded MiB deltas from the 4096-page run in course/results/memory-trace.json.
function renderPageStage(){
    const [virtual,resident,note]=[
        [16,0,"虚拟地址增加了 16 MiB。尚未写入页面，RSS 只增加了约 4 KiB。"],
        [16,8,"触碰 2,048 个页面，新增 2,048 次次缺页，约 8 MiB 进入驻留集。"],
        [16,16,"4,096 个页面都已写入，驻留集增加约 16 MiB。此阶段没有新增主缺页。"],
        [16,0,"执行 MADV_DONTNEED 后，虚拟映射仍在，RSS 回落约 16 MiB。"],
        [0,0,"解除映射后，地址空间回到申请前，RSS 与初始值相差约 12 KiB。"]
    ][Number(el("pageStage").value)];
    el("pageBars").replaceChildren(...[["虚拟地址空间",virtual],["实际驻留 RSS",resident]].map(([name,value])=>{
        const line=create("div");
        const bar=create("progress");
        bar.max=16;
        bar.value=value;
        bar.setAttribute("aria-label",name);
        line.append(create("span",name),create("strong","≈ "+value+" MiB"),bar);
        return line;
    }));
    el("pageNote").textContent=note;
}

el("traceInput").onchange=el("traceCapacity").onchange=el("traceStep").oninput=renderTrace;
el("pageStage").onchange=renderPageStage;
function selectMemoryTab(lab){
    el("memoryTime").hidden=lab;
    el("perfTab").setAttribute("aria-pressed","false");
    el("performance").hidden=true;
    el("liveTab").setAttribute("aria-pressed",String(!lab));
    el("labTab").setAttribute("aria-pressed",String(lab));
    el("memoryLive").hidden=lab;
    el("memoryLab").hidden=!lab;
    if(lab){renderPageStage();renderTrace();}
    else refreshMemory();
}
el("liveTab").onclick=()=>selectMemoryTab(false);
el("labTab").onclick=()=>selectMemoryTab(true);
