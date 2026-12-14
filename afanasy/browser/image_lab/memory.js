"use strict";

const memoryNames = {
    afserver:"调度器", afrender:"执行端", launcher:"启动器", web:"Web 服务",
    "af-image-worker":"计算进程", "af-image-fs":"存储与认证", sh:"子进程"
};
const mib = value => (value/1048576).toFixed(1)+" MiB";
let sampling=false;

function diskCapacityText(mibValue){
    return mibValue>0 && mibValue%1024===0 ? mibValue/1024+" GiB" : mibValue+" MiB";
}
function blockCacheText(blocks,policy){
    if(!Number.isInteger(blocks))return "暂无数据";
    if(!blocks)return "已停用";
    const capacity=blocks%256===0?blocks/256+" MiB":blocks*4+" KiB";
    return [capacity,policy?.toUpperCase()].filter(Boolean).join(" · ");
}

function resourceMeter(prefix,used,limit,empty){
    const meter=el(prefix+"Meter");
    meter.hidden=!limit;
    meter.max=limit||1;
    meter.value=used;
    const amount=bytes=>Number((bytes/1048576).toFixed(1));
    el(prefix+"Reading").textContent=limit?amount(used)+" / "+amount(limit)+" MiB":empty;
}
el("diskLink").onclick=()=>setView("storage");

function fillMemory(data) {
    const {budget,pool}=data;
    const manual=data.resource_mode==="manual";
    el("goalBox").hidden=manual||data.route!=="auto"||data.degraded;
    if(!editingGoal && document.activeElement!==el("goalChoice")){
        el("goalChoice").value=data.goal||"balanced";
        el("goalHint").textContent=goalNotes[el("goalChoice").value]+"。"+({resident:"CPU 进程按需常驻。",auto:"系统按作业选择是否复用进程。",isolated:"每次尝试使用独立进程。"}[data.compute]||"");
    }
    el("memoryTime").replaceChildren(timeButton(data.time_ms,null,"资源采样","最近更新"));
    renderHostCharts(data);
    const charged=data.pss+(data.swap||0);
    resourceMeter("ram",charged,budget.limit,mib(charged)+" · 无软限制");
    const swap=data.host_swap;
    resourceMeter("swap",swap?.used||0,swap?.total||0,swap?"未启用":"暂无采样");
    resourceMeter("pool",pool.used,pool.capacity,"已停用");
    const limit=data.hardware?.virtual?data.hardware.virtual+" MiB":"跟随 Linux";
    el("addressLimit").textContent=limit;
    el("blockLimit").textContent=blockCacheText(data.cache_blocks);
    const io=data.io||{};
    const amount=n=>n==null?"—":mib(n).replace(".0 MiB"," MiB");
    const count=n=>n==null?"—":n.toLocaleString();
    facts(el("ramBreakdown"),[
        ["软预算",budget.limit?amount(budget.limit):"未限制"],["常驻内存 PSS",amount(data.pss)],
        ["已换出",amount(data.swap)],["上传预留",amount(budget.reserved)]
    ]);
    facts(el("swapActivity"),[
        ["系统总量",amount(swap?.total)],["服务组已换出",amount(data.swap)],
        ["系统换入",swap?.in_bps==null?"—":mib(swap.in_bps)+"/s"],
        ["系统换出",swap?.out_bps==null?"—":mib(swap.out_bps)+"/s"]
    ]);
    facts(el("addressBreakdown"),[["每进程上限",limit],["服务组映射总量",amount(data.virtual)]]);
    facts(el("poolShare"),[
        ["每账户上限",amount(pool.owner_capacity)],["缓存原图",count(pool.entries)],
        ["命中次数",count(pool.hits)],["未命中次数",count(pool.misses)]
    ]);
    facts(el("cacheBreakdown"),[
        ["每事务块数",count(data.cache_blocks)],["置换策略",data.cache_blocks?data.cache_policy?.toUpperCase():"已停用"],
        ["访问次数",count(io.accesses)],["命中次数",count(io.hits)]
    ]);
    el("diskCapacity").textContent=diskCapacityText(data.disk_bytes/1048576)+"  ›";
    const alerts=[];
    if(data.degraded)alerts.push("已降至单个 CPU 执行端");
    if(budget.limit&&charged>=budget.limit)alerts.push("服务内存已达到软预算");
    if(budget.refused)alerts.push("本次启动已拦截 "+budget.refused+" 次超预算请求");
    el("protectionNotice").hidden=!alerts.length;
    el("protectionNotice").textContent=alerts.join("。");
    processSample=data;
    renderDispatch(jobItems);
}

const processMenu=el("processMenu");
function workerState(w){
    if(!w)return "等待状态";
    if(w.state==="offline")return "离线";
    if(w.held)return w.key?"完成后暂停":"已暂停";
    return w.state==="paused"?"待命":workerLabels[w.state]||"空闲";
}
async function toggleWorker(w){
    const index=Number(w.worker.split("-").at(-1));
    try{
        await post("workers/"+index+"/hold",{hold:!w.held});
        await refresh();
    }catch(error){
        message(error.reason==="last_worker"?Error("至少保留一个在线执行端"):error);
    }
}
function bindProcessMenu(line,id,title,member,job){
    const summary=!member;
    const endpoints=id==="renders";
    line.setAttribute("aria-haspopup","dialog");
    line.title=summary?"右键查看操作，或按 Shift + F10":"点击或右键查看操作";
    if(member){
        line.tabIndex=0;
        line.setAttribute("role","button");
    }
    function open(event){
        event.preventDefault();
        const box=line.getBoundingClientRect();
        const x=event.clientX||box.left, y=event.clientY||box.bottom;
        const menu=processMenu;
        if(menu.matches(":popover-open"))menu.hidePopover();
        menu.replaceChildren(create("strong",title));
        function item(label,run,disabled=false){
            const button=create("button",label);
            button.type="button";
            button.disabled=disabled;
            button.onclick=()=>{menu.hidePopover();run();};
            menu.append(button);
            return button;
        }
        if(job){
            item("作业详情",()=>controlBlocks.show(title,job));
            addJobActions(menu,job);
        }
        if(member?.pid){
            item("进程详情",()=>{
                const sampled=member.started?member:processSample?.process_rows?.find(r=>r.pid===member.pid&&r.name==="af-image-worker");
                if(!sampled)return message(Error("尚未采样到此进程，可能已经退出。"));
                controlBlocks.show(title,null,{...member,started:sampled.started,jobKey:id});
            });
        }
        if(member?.worker){
            const w=member.worker;
            const stop=item("终止本次计算",()=>{
                if(confirm("终止图块 "+w.tile+" 的当前计算？系统可能重新派发该图块。"))
                    stopCalculation(id,w,stop);
            },pendingStops.has(stopIdentity(id,w)));
            stop.dataset.kind="cancel";
        }
        if(endpoints){
            const w=member?.endpoint;
            if(w)item(w.held?"恢复接单":"暂停接单",()=>toggleWorker(w),!w.held&&w.state==="offline");
            item("增加一个执行端",()=>window.configureWorkers(1));
            item("减少一个执行端",()=>window.configureWorkers(-1),processSample?.maximum<=1);
            if(summary)item("调整执行端数量",()=>window.configureWorkers(0));
        }else if(id==="services"){
            item("服务器资源设置",()=>window.configureWorkers(null));
            item("查看服务恢复记录",()=>{
                el("liveDetails").open=el("recoveryLog").open=true;
                el("recoveryLog").scrollIntoView({block:"center"});
                refreshMemory();
            });
        }
        if(member?.pid)item("复制 PID",async()=>{
            try{await navigator.clipboard.writeText(String(member.pid));}
            catch{message(Error("无法复制 PID，请手动复制 "+member.pid));}
        });
        menu.showPopover();
        menu.style.left=Math.max(8,Math.min(x,innerWidth-menu.offsetWidth-8))+"px";
        menu.style.top=Math.max(8,Math.min(y,innerHeight-menu.offsetHeight-8))+"px";
        menu.querySelector("button:enabled:not([hidden])").focus({preventScroll:true});
    }
    line.oncontextmenu=open;
    if(member)line.onclick=open;
    line.onkeydown=e=>{
        if(e.key==="ContextMenu"||(e.shiftKey&&e.key==="F10")||
           (member&&(e.key==="Enter"||e.key===" ")))open(e);
    };
}
function focusMonitor(id){
    renderDispatch(jobItems);
    const row=Array.from(el("dispatchList").querySelectorAll(".activity-job")).find(node=>node.dataset.id===id);
    if(row)row.parentElement.open=row.open=true;
    const target=row?.querySelector("summary")||el("processHeading");
    target.focus();
    target.scrollIntoView({block:"center"});
}

const samplesHost=[];
function renderHostCharts(data){
    if(samplesHost.at(-1)?.time!==data.time_ms){
        samplesHost.push({time:data.time_ms,cpu:data.cpu_pct,ram:data.host_memory_pct});
        if(samplesHost.length>40)samplesHost.shift();
    }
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

let processSample=null, processSort="cpu_pct", descending=true;
for(const [id,field] of [["sortCpu","cpu_pct"],["sortRam","pss"]]){
    el(id).onclick=()=>{
        descending=field!==processSort||!descending;
        processSort=field;
        for(const [button,label] of [["sortCpu","CPU"],["sortRam","内存"]]){
            el(button).setAttribute("aria-pressed",String(button===id));
            el(button).textContent=label+(button===id?(descending?" ↓":" ↑"):"");
        }
        renderDispatch(jobItems);
    };
}

function addJobActions(target,j){
    const controls=create("div");
    controls.className="process-actions";
    function action(kind,label){
        const button=create("button",label);
        button.type="button";button.dataset.kind=kind;
        button.onclick=async()=>{
            if(kind==="cancel"&&!confirm("停止作业 #"+j.id+" 的后续计算？已提交的图块保留。"))return;
            for(const b of controls.children)b.disabled=true;
            try{
                await post("jobs/"+j.key+"/"+kind,{});
                await refresh();
            }catch(error){message(error);}
            finally{for(const b of controls.children)b.disabled=false;}
        };
        controls.append(button);
    }
    const membership=create("button");
    membership.type="button";
    membershipButton(membership,j);
    controls.append(membership);
    action(j.paused?"resume":"pause",j.paused?"恢复作业":"暂停作业");
    action("cancel","停止作业");
    controls.addEventListener("click",()=>target.hidePopover());
    target.append(controls);
}

function processLine(tag,name){
    const line=create(tag);
    line.className="process-grid";
    line.append(create("span",name),create("span"),create("span"));
    return line;
}

function jobEnded(j){
    return !j.paused&&!/\bRUN\b/.test(j.state)&&/\b(DON|ERR|OFF)\b/.test(j.state);
}

const activityNames={
    services:"系统核心服务", scheduler:"作业调度服务", renders:"执行端", jobs:"用户作业",
    io:"文件系统与 I/O", memory:"内存管理", backup:"备份与恢复", maintenance:"后台维护任务",
    workers:"未关联计算进程"
};
const taskNames={
    source:"共享原图服务",budget:"缓存预算调整",timer:"备份巡检",recovery:"提交恢复",
    calibration:"在线校准",copy:"镜像备份",restore:"镜像恢复",verify:"完整性校验",
    backup:"备份写入",mount:"挂载校验",volume:"磁盘维护",main:"主线程",thread:"工作线程"
};
function taskState(state){
    return ({R:"运行中",S:"休眠",D:"不可中断等待",T:"已停止",t:"已暂停",I:"空闲"})[state]||state||"—";
}

function activityGroups(rows,jobs,snapshot){
    const active=new Map(jobs.filter(j=>j.run_id==null&&!jobEnded(j)).map(j=>[j.key,j]));
    const endpoints=new Map((snapshot||[]).map(w=>[w.worker,w]));
    const running=new Map((snapshot||[]).filter(w=>w.state==="running"&&w.pid).map(w=>[w.pid,w]));
    const buckets=new Map(), seen=new Set();
    function add(category,r){
        if(!buckets.has(category))buckets.set(category,[]);
        buckets.get(category).push(r);
    }
    for(const r of rows){
        if(!r.pid||seen.has(r.pid))continue;
        seen.add(r.pid);
        const threads=[];
        for(const task of r.threads||[]){
            if(task.category)add(task.category,{...task,parent:r.pid,name:task.role});
            else threads.push(task);
        }
        const member={...r,threads};
        let category=r.category;
        if(category==="renders")member.endpoint=endpoints.get(r.render);
        if(category==="workers"){
            const a=r.assignment,w=running.get(r.pid);
            const j=a&&active.get(a.key);
            if(j){
                category="jobs";
                member.job=j;
                // Only offer controls when the endpoint confirms this exact attempt.
                if(w&&w.key===a.key&&w.tile===a.tile&&w.attempt===a.attempt)member.worker=w;
            }
        }
        add(category,member);
    }
    return [...buckets].map(([id,members])=>({id,title:activityNames[id],members,...activityUsage(members)}));
}

function activityUsage(members){
    const usage={shared:members.every(r=>!r.pid)};
    for(const field of ["pss","cpu_pct"]){
        const counted=field==="pss"?members.filter(m=>m.pid):members;
        const available=counted.filter(m=>m[field]!=null);
        if(available.length)usage[field]=available.reduce((sum,m)=>sum+m[field],0);
        usage[field+"Partial"]=available.length<counted.length;
    }
    return usage;
}

function renderDispatch(jobs){
    if(user?.role!=="admin"||document.body.dataset.view!=="workbench")return;
    const list=el("dispatchList");
    const groups=activityGroups(processSample?.activity||[],jobs,workerSnapshot);
    const compare=(a,b)=>a[processSort]==null?(b[processSort]==null?0:1):
        b[processSort]==null?-1:(a[processSort]-b[processSort])*(descending?-1:1);
    function usage(line,r){
        line.children[1].textContent=r.cpu_pct==null?"—":(r.cpu_pctPartial?"≥":"")+r.cpu_pct.toFixed(1)+"%";
        line.children[2].textContent=r.shared||r.tid?"共享":r.pss==null?"—":(r.pssPartial?"≥":"")+mib(r.pss);
    }
    function updateThreads(box,r){
        const old=new Map([...box.querySelectorAll("[data-task]")].map(n=>[n.dataset.task,n]));
        box.firstChild.textContent="线程 "+r.threads.length;
        for(const t of r.threads){
            const key=t.tid+"-"+t.started;
            const line=old.get(key)||create("div");
            line.dataset.task=key;old.delete(key);
            const text=taskNames[t.role]+" · TID "+t.tid+" · "+taskState(t.state)+" · CPU "+t.cpu_seconds.toFixed(2)+" s";
            if(line.textContent!==text)line.textContent=text;
            if(!line.parentElement)box.append(line);
        }
        for(const line of old.values())line.remove();
    }
    function updateMember(host,r,id,index){
        const key=r.tid?"t"+r.parent+"-"+r.tid+"-"+r.started:"p"+r.pid+"-"+r.started;
        let box=host.querySelector(':scope > [data-member="'+key+'"]');
        const w=r.worker, render=r.render;
        const name=render?workerStyle(render).label:taskNames[r.name]||memoryNames[r.name]||r.name;
        if(!box){
            box=create("div");box.dataset.member=key;
            const line=processLine("div",name);
            line.firstChild.append(create("small"));
            box.append(line);
            host.append(box);
        }
        const line=box.firstChild;
        line.firstChild.firstChild.textContent=name;
        const details=r.tid?["TID "+r.tid,"PID "+r.parent]:["PID "+r.pid];
        details.push(r.render?workerState(r.endpoint):taskState(r.state));
        if(w)details.push(workerStyle(w.worker).label);
        if(r.job)details.push("图块 "+r.assignment.tile);
        line.firstChild.lastChild.textContent=details.join(" · ");
        line.toggleAttribute("data-held",Boolean(r.endpoint?.held));
        if(r.pid){
            line.dataset.pid=r.pid;
            line.toggleAttribute("data-assigned",Boolean(w));
            bindProcessMenu(line,id,name,r);
        }
        usage(line,r);
        if(r.threads?.length){
            if(!box.children[1]){
                const threads=create("details");threads.className="thread-list";
                threads.append(create("summary"));box.append(threads);
            }
            if(box.dataset.sample!==String(processSample.time_ms)){
                updateThreads(box.children[1],r);
                box.dataset.sample=String(processSample.time_ms);
            }
        }else box.children[1]?.remove();
        if(host.children[index]!==box)host.insertBefore(box,host.children[index]||null);
        return box;
    }
    function populate(host,rows,id){
        const old=new Set(host.querySelectorAll(":scope > [data-member]"));
        rows.forEach((r,i)=>old.delete(updateMember(host,r,id,i+1)));
        for(const box of old)box.remove();
    }
    const existing=new Map([...list.children].map(node=>[node.dataset.id,node]));
    groups.sort(compare).forEach((group,index)=>{
        const {id,title,members}=group;
        const node=existing.get(id)||create("details");
        existing.delete(id);
        if(!node.firstChild){
            node.dataset.id=id;
            const summary=processLine("summary",title);
            const count=create("span");count.className="process-count";
            summary.firstChild.append(count);
            if(id==="renders"||id==="services")bindProcessMenu(summary,id,title);
            node.append(summary);
        }
        usage(node.firstChild,group);
        members.sort(compare);
        const count=node.firstChild.firstChild.lastChild;
        if(id==="jobs"){
            const byJob=new Map();
            for(const r of members){
                if(!byJob.has(r.job.key))byJob.set(r.job.key,[]);
                byJob.get(r.job.key).push(r);
            }
            count.textContent=byJob.size;
            const old=new Map([...node.children].slice(1).map(d=>[d.dataset.id,d]));
            let i=1;
            for(const [key,rows] of byJob){
                const j=rows[0].job, jobNode=old.get(key)||create("details");
                old.delete(key);
                if(!jobNode.firstChild){
                    jobNode.dataset.id=key;jobNode.className="activity-job";
                    jobNode.append(processLine("summary",""));
                }
                const heading=jobNode.firstChild;
                uiHeading(heading.firstChild,j.filename===key?"作业":j.filename,"#"+j.id,j.owner);
                usage(heading,activityUsage(rows));
                bindProcessMenu(heading,key,j.filename,null,j);
                populate(jobNode,rows,key);
                if(node.children[i]!==jobNode)node.insertBefore(jobNode,node.children[i]||null);
                i++;
            }
            for(const d of old.values())d.remove();
        }else{
            count.textContent=members.length;
            populate(node,members,id);
        }
        if(list.children[index]!==node)list.insertBefore(node,list.children[index]||null);
    });
    for(const node of existing.values())node.remove();
}

function manageSelectedJob(j,button){
    if(!j||jobEnded(j))return;
    const menu=processMenu;
    if(menu.matches(":popover-open"))menu.hidePopover();
    menu.replaceChildren(create("strong",j.filename));
    const detail=create("button","作业详情");
    detail.type="button";
    detail.onclick=()=>{menu.hidePopover();controlBlocks.show(j.filename,j);};
    menu.append(detail);
    addJobActions(menu,j);
    const box=button.getBoundingClientRect();
    menu.showPopover();
    menu.style.left=Math.max(8,Math.min(box.left,innerWidth-menu.offsetWidth-8))+"px";
    menu.style.top=Math.max(8,Math.min(box.bottom,innerHeight-menu.offsetHeight-8))+"px";
    detail.focus({preventScroll:true});
}

async function refreshMemory(){
    if(sampling || user?.role!=="admin" || document.body.dataset.view!=="workbench" || document.hidden)return;
    sampling=true;
    try{
        const data=await api("memory");
        if(el("recoveryLog").open && data.route){
            const changes=await api("health/history");
            const labels={exit:"退出",restart:"已启动替代进程",memory_pressure:"内存保护",restart_limit:"达到重启上限",unclean_restart:"异常退出后保护性重启",protection_reset:"已解除保护"};
            el("healthRows").replaceChildren(...(changes.length?changes.slice().reverse().map(item=>
                {
                    const row=create("li");
                    row.append(timeButton(item.time_ms,changes[0]?.time_ms,"服务恢复事件"),create("strong",labels[item.reason]||item.reason),
                               create("span",item.service));
                    if(item.pid) row.append(create("code","PID "+item.pid));
                    return row;
                }):[create("li","本实例暂无恢复事件")]));
        }
        if(data.samples?.length){
            fillMemory(data);
            const pct=v=>v==null?"—":v.toFixed(1)+"%";
            const readings=[["服务 CPU",pct(data.service_cpu_pct)],["服务内存",mib(data.pss)],
                [data.automatic?"自动派发上限":"固定派发上限",(data.active_limit??"—")+" / "+(data.maximum??"—")],
                ["忙碌执行端",String(data.busy??workerSnapshot?.filter(w=>w.key).length??"—")],
                ["就绪图块",String(data.ready??"—")],
                ["采样进程",String(data.processes??"—")]];
            if(data.gpu)readings.push(["GPU",pct(data.gpu.busy_pct)],["可用显存",data.gpu.free_mib+" MiB"]);
            facts(el("liveReadings"),readings);
        }
        else {
            processSample=null;
            renderDispatch(jobItems);
            el("memoryTime").textContent="当前服务尚未提供内存采样";
        }
    } catch(err){
        processSample=null;
        renderDispatch(jobItems);
        el("memoryTime").textContent="采样暂时不可用，"+err.message;
    }
    finally{sampling=false;}
}
el("liveDetails").ontoggle=refreshMemory;
el("recoveryLog").ontoggle=refreshMemory;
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
        el("goalHint").classList.add("expanded");
        el("goalForm").querySelector(".info-dot")?.setAttribute("aria-expanded","true");
        el("goalHint").textContent="已应用。已有图块保持原布局。";
        editingGoal=false;
    } catch(err){message(err);}
};
setInterval(refreshMemory,1000);
