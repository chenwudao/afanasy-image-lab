"use strict";
const el = id => document.getElementById(id);
const create = (tag, text) => Object.assign(document.createElement(tag), {textContent:text || ""});
let user, key, cursor = 0, events = [], selected = 0, job, busy = false, version = 0, listSignature;
let presetList, presetSignature, presetBusy = false, presetRunning = false, presetPolling = false, presetVersion = 0;
let presetSelection, scrollToJob = false, currentPresetRun;
let jobRunFilter;
let jobItems = [], queueOffset = 0, queueSignature, lastQueueQuery;
let related = new Map();
let focusAttempt = false, lastJobDetail = 0, completedAt = 0, timelineRevision = 0, cachedTimeline;
let workerSnapshot = null, workerPanelSignature;
let lastTermination, lastWorkerSync;
const pendingStops = new Set();
const labels = {queued:"进入队列",dispatched:"派发", started:"开始", killed:"已终止", failed:"失败", requeued:"重新入队，等待自动重试",
                "cuda-computed":"CUDA 计算完成", committed:"提交完成", recovered:"已恢复提交", commit_failed:"提交失败"};
const fmt = ms => new Date(ms).toLocaleTimeString("zh-CN", {hour12:false, fractionalSecondDigits:3,hour:"2-digit",minute:"2-digit",second:"2-digit"});
function message(error) {
    el("notice").textContent = error.message || String(error);
    el("notice").dataset.kind = "error";
}
async function api(path, options={}) {
    const r = await fetch("/api/"+path, options);
    if (!r.ok) {
        const error=new Error(({400:"输入或图片格式无效",401:"请登录或检查账号密码",403:"权限不足",404:"作业或图块不可用",409:"当前尝试已结束或结果尚未完成",413:"图片超过上传大小限制",429:"本分钟急件额度已用完。可改为普通优先级，或稍后再提交。"})[r.status] || "服务暂时不可用");
        error.status=r.status;
        throw error;
    }
    return r.json();
}
function post(path, data) {
    const form = data instanceof FormData;
    return api(path,{method:"POST",headers:form?{"X-Image-Lab":"1"}:{"X-Image-Lab":"1","Content-Type":"application/json"},
                     body:form?data:JSON.stringify(data)});
}
function signedIn(info) {
    el("registration").hidden=true; el("initialSetup").hidden=true; el("invitePanel").hidden=info.role!=="admin";
    user=info; el("login").hidden=true; el("console").hidden=false; el("logout").hidden=false;
    el("identity").textContent=info.name+" · "+(info.role==="admin"?"管理员":"普通用户");
    el("jobsTitle").textContent=info.role==="admin"?"全部作业":"我的作业";
    el("viewNav").hidden=false;
    el("reportNav").hidden=el("demoActions").hidden=el("manualDemo").hidden=info.role!=="admin";
    if (info.role==="admin") el("demoSample").src="/api/presets/samples/0";
    el("jobFilterLabel").hidden=info.role!=="admin";
    refresh();
}
async function refreshSetup() {
    const {pending}=await api("setup");
    if (user) return;
    el("initialSetup").hidden=!pending;
    el("login").hidden=pending;
    el("registration").hidden=pending;
}
refreshSetup().catch(message);
el("initialSetup").onsubmit=async e=>{
    e.preventDefault();
    try {
        await post("setup",Object.fromEntries(new FormData(e.target)));
        e.target.reset();
        await refreshSetup();
        el("notice").textContent="密码已设置，请登录。";
        el("notice").dataset.kind="success";
    } catch(err){message(err.status===403?"设置码无效或已使用":err);}
};
el("register").elements.role.onchange=e=>{el("inviteField").hidden=e.target.value!=="admin";};
el("register").onsubmit=async e=>{
    e.preventDefault();
    try {
        const data=Object.fromEntries(new FormData(e.target));
        await post("register",data);
        e.target.reset();
        el("inviteField").hidden=true;
        el("registration").open=false;
        el("login").elements.name.value=data.name;
        el("notice").textContent="账号已注册，请登录。";
        el("notice").dataset.kind="success";
    } catch(err){message(err.status===403?"邀请码无效或已过期":err.status===409?"用户名已被使用或首次设置尚未完成":err);}
};
el("createInvite").onclick=async()=>{
    try {el("inviteCode").textContent=(await post("invite",{})).code;}
    catch(err){message(err);}
};
el("login").onsubmit=async e=>{
    e.preventDefault();
    try {signedIn(await post("login",Object.fromEntries(new FormData(e.target))));e.target.reset();el("notice").textContent="";}
    catch(err){message(err);}
};
el("logout").onclick=async()=>{try{await post("logout",{});location.reload();}catch(e){message(e);}};
const uploadForm = el("upload");
uploadForm.elements.image.addEventListener("change", () => {
    const name = uploadForm.elements.image.files[0]?.name || "PNG / JPEG";
    el("fileName").textContent = name;
    el("fileName").title = name;
});
uploadForm.addEventListener("reset", () => {
    el("fileName").textContent = "PNG / JPEG";
    el("fileName").removeAttribute("title");
});
uploadForm.onsubmit=async e=>{
    e.preventDefault();
    const button=uploadForm.querySelector("button");
    if (button.disabled) return;
    button.disabled=true;
    const data=new FormData(uploadForm);
    const file=data.get("image");
    try {
        const digest=await crypto.subtle.digest("SHA-256",await file.arrayBuffer());
        const pending=JSON.stringify(["image-upload",user.name,file.name,data.get("operation"),
            data.get("priority"),Array.from(new Uint8Array(digest))]);
        const id=sessionStorage.getItem(pending) || crypto.randomUUID();
        sessionStorage.setItem(pending,id);
        data.set("request_id",id);
        const result=await post("jobs",data);
        sessionStorage.removeItem(pending);
        uploadForm.reset();
        el("jobFilter").value="";
        choose(result.key);
        el("notice").textContent="";
    } catch(err) {
        message(err.status===503 || err instanceof TypeError
            ? new Error("尚未收到提交确认。用相同图片和设置再次提交，可继续原作业。") : err);
    } finally {
        button.disabled=false;
    }
};
el("manualDemo").onclick=async()=>{
    const button=el("manualDemo");
    button.disabled=true;
    try {
        const result=await post("jobs/demo",{});
        el("notice").textContent="";
        el("jobFilter").value="regular";
        choose(result.key,0,true);
    } catch(error) {
        message(error);
    } finally {
        button.disabled=false;
    }
};
el("toolsToggle").onclick=()=>{
    const toggle=el("toolsToggle");
    toggle.setAttribute("aria-expanded",String(toggle.getAttribute("aria-expanded")!=="true"));
};
function choose(id, tile=0, scroll=false, focus=false) {
    el("toolsToggle").setAttribute("aria-expanded","false");
    key=id;version++;cursor=0;events=[];selected=tile;job=null;listSignature=null;related=new Map();
    focusAttempt=focus;lastJobDetail=0;completedAt=0;cachedTimeline=null;
    workerSnapshot=null;workerPanelSignature=null;lastWorkerSync=null;
    el("workerSync").hidden=true;
    el("equalTiles").checked=false;
    const preset=Boolean(jobItems.find(item=>item.key===id)?.run_id);
    el("queueScopeLabel").hidden=!preset;
    el("queueScope").value=preset?"test":"regular";
    el("queueFilter").value="";
    queueOffset=0;
    queueSignature=null;
    lastQueueQuery=null;
    scrollToJob=scroll;
    el("workspace").hidden=true;el("canvas").replaceChildren();refresh();
}

function setPresetButtons(disabled) {
    for (const button of el("presetCards").querySelectorAll("button")) button.disabled=disabled;
}

function isolateJobList(run) {
    jobRunFilter=run;
    el("jobRunFilter").hidden=false;
    el("jobFilter").value="run";
}

function showPresetRun(run) {
    const previous=currentPresetRun;
    currentPresetRun=run;
    presetRunning=Boolean(run?.active);
    setPresetButtons(presetRunning);
    const signature=JSON.stringify(run);
    if (signature===presetSignature) return;
    presetSignature=signature;
    el("presetResult").hidden=!run;
    el("reportEmpty").hidden=Boolean(run);
    if (!run) return;
    const statusLabels={running:"进行中",passed:"已通过",failed:"未通过",archived:"旧记录"};
    const title=id=>presetList.cards.find(card=>card.id===id)?.title || id;
    el("presetResultTitle").textContent=title(run.preset);
    const card=presetList.cards.find(item=>item.id===run.preset);
    el("reportScenario").textContent=card?.scenario || "该记录未提供测试情形";
    el("reportExpected").textContent=card?.expected || "该记录未提供通过条件";
    el("reportUpdated").textContent="更新时间　"+new Date(run.updated_ms).toLocaleString("zh-CN",{hour12:false});
    el("presetStatus").textContent=statusLabels[run.status];
    el("presetStatus").dataset.status=run.status;
    const history=el("presetHistory");
    history.replaceChildren(...run.history.map(record=>new Option(title(record.preset)+" · "+statusLabels[record.status]
        +" · "+new Date(record.updated_ms).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"}),
        record.id)));
    history.value=run.id;
    el("presetJobs").disabled=!jobItems.some(item=>item.run_id===run.id);
    el("presetLog").textContent=run.log || "正在启动测试集群…";
    if (previous?.id!==run.id || Boolean(previous.evidence)!==Boolean(run.evidence)) {
        el("presetLogDetails").open=!run.evidence;
    }
    showEvidence(run.evidence);
    el("presetFiles").replaceChildren(...run.files.map(name=>{
        const link=create("a",{"result.png":"下载验证成品 PNG","report.json":"下载详细负载报告 JSON",
                               "check.log":"下载完整测试日志"}[name]);
        link.href="/api/presets/run/"+run.id+"/"+name;
        link.download=name;
        return link;
    }));
}

function showEvidence(evidence) {
    const view=el("presetEvidence");
    view.hidden=!evidence;
    if(!evidence)return;
    const table=create("table"), head=create("thead"), body=create("tbody"), header=create("tr");
    table.setAttribute("aria-label","验收证据");
    const showLinks=evidence.rows.some(row=>row.job);
    for(const title of evidence.columns)header.append(create("th",title));
    if(showLinks)header.append(create("th","作业"));
    head.append(header);
    for(const row of evidence.rows){
        const tr=create("tr");
        for(const value of row.cells)tr.append(create("td",String(value)));
        if(showLinks){
            const cell=create("td");
            if(row.job){
                const button=create("button",row.focus?"查看重派":"查看作业");
                button.type="button";
                button.onclick=()=>{
                    isolateJobList(currentPresetRun.id);
                    setView("workbench");
                    choose(row.job,row.tile??0,true,Boolean(row.focus));
                };
                cell.append(button);
            }
            tr.append(cell);
        }
        body.append(tr);
    }
    table.append(head,body);
    view.replaceChildren(table);
}

async function runPreset(id) {
    if (presetRunning || presetBusy) return;
    presetBusy=true;
    presetVersion++;
    setPresetButtons(true);
    try {
        const run=await post("presets/"+id,{});
        presetSelection=run.id;
        showPresetRun(run);
        el("notice").textContent="";
        refresh();
    } catch (error) {
        message(error.status===409 ? new Error("已有测试运行中，请等待当前测试结束。") : error);
    } finally {
        presetBusy=false;
        setPresetButtons(presetRunning);
        refreshPresets();
    }
}

async function refreshPresets() {
    if (user?.role!=="admin" || document.body.dataset.view!=="report" || presetBusy || presetPolling) return;
    presetPolling=true;
    const version=presetVersion;
    try {
        if (!presetList) {
            presetList=await api("presets");
            el("presetCards").replaceChildren(...presetList.cards.map(card=>{
                const item=create("section");
                item.className="preset-card";
                const detail=create("details");
                detail.append(create("summary","步骤与判定"),create("p",card.scenario),create("p","通过条件："+card.expected));
                item.append(create("h3",card.title));
                if (card.samples?.length) {
                    const gallery=create("div");
                    gallery.className="sample-gallery";
                    gallery.append(...card.samples.map(({id,label})=>{
                        const image=create("img");
                        image.src="/api/presets/samples/"+id;
                        image.alt=image.title=label;
                        image.loading="lazy";
                        return image;
                    }));
                    detail.append(gallery);
                }
                const button=create("button","运行");
                button.setAttribute("aria-label","运行"+card.title);
                button.onclick=()=>runPreset(card.id);
                item.append(button,detail);
                return item;
            }));
        }
        const run=await api("presets/run"+(presetSelection?"?id="+encodeURIComponent(presetSelection):""));
        if (version===presetVersion) showPresetRun(run);
    } catch (error) {
        message(error);
    } finally {
        presetPolling=false;
        if (version!==presetVersion) refreshPresets();
    }
}

function stopIdentity(jobKey,event) {
    return [jobKey,event.tile,event.attempt,event.pid].join("/");
}

async function stopCalculation(jobKey,start,button) {
    const identity=stopIdentity(jobKey,start);
    if (pendingStops.has(identity)) return;
    pendingStops.add(identity);
    button.disabled=true;
    button.textContent="正在发送…";
    try {
        await post("jobs/"+jobKey+"/terminate",{tile:start.tile,attempt:start.attempt,pid:start.pid});
        lastTermination={jobKey,start};
        el("notice").textContent="";
        if (key===jobKey && job) {
            selected=start.tile;
            render();
            refresh();
        } else {
            choose(jobKey,start.tile);
        }
    } catch (error) {
        pendingStops.delete(identity);
        message(error.status===409 ? new Error("这个 PID 已退出或已换成新的尝试，请查看最新执行记录。") : error);
        workerPanelSignature=null;
        if (job) render();
        refresh();
    }
}

function showTermination(tileEvents) {
    const history=tileEvents.get(selected)||[];
    const pending=lastTermination?.jobKey===key && lastTermination.start.tile===selected
        ? lastTermination.start : null;
    const failures=history.filter(e=>e.state.startsWith("signal-") || e.state==="failed" ||
        e.state==="killed" || e.state==="requeued");
    const attempt=Math.max(pending?.attempt||0,...failures.map(e=>e.attempt));
    const panel=el("recoveryPanel");
    panel.hidden=!attempt;
    if (!attempt) return;
    const start=history.find(e=>e.attempt===attempt && e.state==="started")||pending;
    const exit=history.find(e=>e.attempt===attempt && e.state.startsWith("signal-"))
        ||failures.find(e=>e.attempt===attempt && ["killed","failed"].includes(e.state));
    const queued=history.find(e=>e.attempt===attempt && e.state==="requeued");
    const dispatch=history.find(e=>e.attempt>attempt && e.state==="dispatched");
    const next=history.find(e=>e.attempt>attempt && e.state==="started");
    const commit=history.find(e=>e.attempt>=attempt && e.state==="committed");
    const target="图块 "+selected+(start?" · PID "+start.pid:"");
    let result="已发送终止请求，等待执行端确认";
    if (commit) result=(next?"PID "+next.pid+" 已接手，":"")+"完成提交";
    else if (next) result="PID "+next.pid+" 已接手，等待提交";
    else if (queued) result="已重新入队，等待下一次派发";
    else if (exit) result="尝试已结束，等待调度结果";
    const status=target+" · "+result+(job.complete?" · 整图已完成":"");
    if (el("terminateStatus").textContent!==status) el("terminateStatus").textContent=status;
    const steps=[
        [start,"开始计算"], [exit,exit?.state.startsWith("signal-")?"信号 "+exit.state.slice(7)+" 退出":"执行失败"],
        [queued,"重新入队"], [dispatch,"重新派发"+(dispatch?.worker?" · "+dispatch.worker:"")],
        [next,"新 PID 接手"], [commit,"持久化提交"],
    ].filter(([event])=>event);
    el("recoverySteps").replaceChildren(...steps.map(([event,label])=>
        create("li",fmt(event.time_ms)+" · "+label+(event.pid?" · PID "+event.pid:""))));

}

el("presetHistory").onchange=()=>{
    presetSelection=el("presetHistory").value;
    presetVersion++;
    refreshPresets();
};
el("presetJobs").onclick=()=>{
    const record=jobItems.find(item=>item.run_id===currentPresetRun?.id);
    if (record) {
        isolateJobList(record.run_id);
        setView("workbench");
        choose(record.key,0,true);
    }
};
el("jobTestResult").onclick=()=>{
    presetSelection=job.run_id;
    presetVersion++;
    if (currentPresetRun?.id!==presetSelection) {
        el("presetResult").hidden=true;
        el("reportEmpty").hidden=true;
        presetSignature=null;
    }
    setView("report");
};

function renderJobs() {
    const filter=el("jobFilter").value;
    const visible=jobItems.filter(item=>!filter || (filter==="run" ? item.run_id===jobRunFilter
        : (filter==="preset")===Boolean(item.run_id)));
    const signature=JSON.stringify([visible,key]);
    if(signature===listSignature) return;
    listSignature=signature;
    el("jobs").replaceChildren(...visible.map(item=>{
        const state=["DON","ERR","RUN","RDY"].find(s=>item.state?.includes(s));
        const title=item.filename===item.key?"作业 #"+item.id:item.filename;
        const detail=item.preset
            ? "测试 · "+({load:item.trial,images:"图片校验",priority:"优先级",recovery:"故障重派",storage:"镜像",sessions:"双客户端"})[item.preset]
                +({running:" · 本轮进行中",passed:" · 本轮通过",failed:" · 本轮未通过"}[item.run_status]||"")
            : ({DON:"完成",ERR:"错误",RUN:"运行中",RDY:"就绪"}[state]||item.state);
        const owner=user.role==="admin" && item.owner ? item.owner : "";
        const button=create("button");
        const filename=create("span",title);
        filename.className="job-name";
        filename.title=title;
        const metadata=create("span",owner ? detail+" · "+owner : detail);
        metadata.className="job-meta";
        button.append(filename,metadata);
        button.dataset.state=state||"";
        button.setAttribute("aria-label",title+" · "+metadata.textContent);
        button.setAttribute("aria-current",String(item.key===key));
        button.onclick=()=>{choose(item.key);};
        return button;
    }));
}

function renderQueue(result) {
    el("queuePanel").hidden=false;
    queueOffset=result.offset;
    const signature=JSON.stringify(result);
    if (queueSignature===signature) return;
    queueSignature=signature;
    const scope=result.scope==="test"?"本轮":"全局";
    const policyName=({priority:"严格优先级",fifo:"全局 FIFO",weighted:"加权轮转 3∶1"})[result.policy];
    el("queueSummary").textContent=result.total
        ? scope+"待派发 "+result.total+" 块，其中高优 "+result.high+" 块。"
        : scope+"暂无待派发图块。";
    if (policyName) el("queueSummary").prepend(policyName+" · ");
    if (result.policy==="weighted" && result.total)
        el("queueSummary").append(create("span","按优先级分组显示，组内先进先出"));
    el("queueDetails").hidden=!result.total;
    const filter=el("queueFilter"), previous=filter.value;
    filter.replaceChildren(new Option("全部作业",""),...result.groups.map(
        group=>new Option(group.filename+"（"+group.count+" 块）",group.key)));
    if (result.groups.some(group=>group.key===previous)) filter.value=previous;
    const head=result.policy!=="weighted" && result.offset===0 && !filter.value && result.rows[0];
    if (head) el("queueSummary").append(create("span","队首　"+head.filename+" / 图块 "+head.tile));
    const list=el("queue");
    list.start=result.offset+1;
    list.replaceChildren(...result.rows.map(row=>{
        const item=create("li"), button=create("button",(row.priority==="high"?"高优":"普通")+" · "+row.filename+" · 块 "+row.tile);
        button.onclick=()=>{choose(row.key,row.tile);};
        if (row.priority==="high") button.classList.add("high-priority");
        item.append(button);
        return item;
    }));
    el("queuePrev").disabled=result.offset===0;
    el("queueNext").disabled=result.offset+result.rows.length>=result.count;
    el("queueRange").textContent=result.count ? (result.offset+1)+"–"+(result.offset+result.rows.length)+" / "+result.count : "0 块";
}

function setView(view) {
    if (view==="report" && user?.role!=="admin") return;
    const projection=view==="projection", report=view==="report";
    document.body.dataset.view=view;
    el("presetPanel").hidden=!report;
    el("viewNav").hidden=projection;
    el("projectionLabel").hidden=!projection;
    el("projectView").setAttribute("aria-pressed",String(projection));
    el("projectView").textContent=projection?"退出投影":"投影视图";
    el("workbenchNav").setAttribute("aria-current",view==="workbench"?"page":"false");
    el("reportNav").setAttribute("aria-current",report?"page":"false");
    if (report) {
        el("reportHeading").focus({preventScroll:true});
        refreshPresets();
    } else if (projection) {
        el("projectView").focus({preventScroll:true});
    } else {
        el("workbenchNav").focus({preventScroll:true});
    }
    window.scrollTo(0,0);
}
el("workbenchNav").onclick=el("returnWorkbench").onclick=()=>setView("workbench");
el("reportNav").onclick=()=>setView("report");
el("projectView").onclick=()=>setView(document.body.dataset.view==="projection"?"workbench":"projection");
document.addEventListener("keydown",event=>{
    if (event.key==="Escape" && document.body.dataset.view==="projection") {
        setView("workbench");
        el("projectView").focus();
    }
});
el("jobFilter").onchange=renderJobs;
el("queueScope").onchange=()=>{
    el("queueFilter").value="";queueOffset=0;queueSignature=null;refresh();
};
el("queueFilter").onchange=()=>{queueOffset=0;queueSignature=null;refresh();};
el("queuePrev").onclick=()=>{queueOffset=Math.max(0,queueOffset-16);refresh();};
el("queueNext").onclick=()=>{queueOffset+=16;refresh();};
el("timelineScope").onchange=()=>{if (job) {render();refresh();}};
el("timelineRange").onchange=()=>{if (job) render();};
el("equalTiles").onchange=()=>{if(job)render();};

function showWorkerSync(online) {
    if (online) lastWorkerSync=Date.now();
    const status=el("workerSync");
    status.dataset.online=String(online);
    status.textContent=(online?"实时监控":"监控暂时离线")+
        (lastWorkerSync?" · 最近同步 "+new Date(lastWorkerSync).toLocaleTimeString("zh-CN",{hour12:false}):"");
}

async function refresh() {
    if (!user || busy) return;
    busy=true;const at=version;
    try {
        const queueScope=el("queueScope").value==="test" ? key||"" : "";
        const queuePath="queue?offset="+queueOffset+"&job="+encodeURIComponent(el("queueFilter").value)+"&scope="+queueScope;
        const queueStatus=queueScope && jobItems.find(item=>item.key===queueScope)?.run_status;
        const queueQuery=queuePath+"@"+queueStatus;
        const queueArchived=queueStatus && queueStatus!=="running";
        const inReport=document.body.dataset.view==="report";
        const needsQueue=!inReport && user.role==="admin" && (!queueArchived || queueQuery!==lastQueueQuery);
        const watchWorkers=!inReport && user.role==="admin" && key && !jobItems.find(item=>item.key===key)?.run_id;
        const [jobs,ready,workerRows]=await Promise.all([
            api("jobs"),needsQueue?api(queuePath):Promise.resolve(null),
            watchWorkers?api("workers").catch(()=>null):Promise.resolve(null),
        ]);
        if(at!==version)return;
        const workersChanged=JSON.stringify(workerRows)!==JSON.stringify(workerSnapshot);
        workerSnapshot=workerRows;
        el("workerSync").hidden=!watchWorkers;
        if (watchWorkers) showWorkerSync(workerRows!==null);
        if(ready) {lastQueueQuery=queueQuery;renderQueue(ready);}
        jobItems=jobs;
        const regular=jobs.filter(item=>!item.run_id);
        el("jobCount").textContent=regular.length;
        el("activeCount").textContent=regular.filter(item=>item.state?.includes("RUN")).length;
        el("completeCount").textContent=regular.filter(item=>item.state?.includes("DON")).length;
        el("presetJobs").disabled=!jobs.some(item=>item.run_id===currentPresetRun?.id);
        if (document.body.dataset.view==="report") return;
        renderJobs();
        if(!key){
            const initial=regular[0]||jobs[0];
            if(initial) choose(initial.key);
            return;
        }
        const path="jobs/"+key;
        const listed=jobs.find(entry=>entry.key===key);
        const retired=listed?.run_status;
        const archived=Boolean(retired && retired!=="running");
        const frozen=Boolean(job && (job.run_id ? archived&&job.runStatus===retired
            : job.complete&&Date.now()-completedAt>2500));
        const peerJobs=listed?.run_id && el("timelineScope").value==="trial"
            ? jobs.filter(peer=>peer.key!==key && peer.run_id===listed.run_id && peer.trial===listed.trial) : [];
        const peersToRead=peerJobs.filter(peer=>!archived || !related.get(peer.key)?.finished);
        if(frozen && !peersToRead.length){
            if(workersChanged)render();
            return;
        }
        const [delta,peerDeltas]=await Promise.all([
            frozen?{events:[],cursor}:api(path+"/events?cursor="+cursor),
            Promise.all(peersToRead.map(async peer=>{
            const old=related.get(peer.key);
            return [peer,await api("jobs/"+peer.key+"/events?cursor="+(old?.cursor||0))];
            }))
        ]);
        if(at!==version)return;
        const needsDetail=!frozen && (!job || job.runStatus!==retired || Date.now()-lastJobDetail>3000 ||
            delta.events.some(event=>event.state==="committed" || event.state==="recovered"));
        const item=needsDetail?await api(path):job;
        if(at!==version)return;
        const changed=!job || delta.events.length || peerDeltas.some(([,delta])=>delta?.events.length)
            || job.committed.length!==item.committed.length || job.complete!==item.complete
            || job.runStatus!==retired;
        if(needsDetail)lastJobDetail=Date.now();
        if(item.complete&&!job?.complete)completedAt=Date.now();
        if (!job) el("timelineRange").value=focusAttempt?"tile":
            Math.ceil(item.width/item.side)*Math.ceil(item.height/item.side)>128?"recent":"all";
        for (const [peer, addition] of peerDeltas) {
            if (!addition) continue;
            const previous=related.get(peer.key)?.events||[];
            related.set(peer.key,{job:peer,events:previous.concat(addition.events),cursor:addition.cursor,finished:archived});
        }
        if(delta.events.length || peerDeltas.some(([,addition])=>addition.events.length))timelineRevision++;
        item.runStatus=retired;
        job=item;cursor=delta.cursor;events.push(...delta.events);
        el("workspace").hidden=false;el("empty").hidden=true;
        if(changed||workersChanged)render();
        if(scrollToJob){
            if (document.body.dataset.view!=="report") el("workspace").scrollIntoView({block:"start"});
            scrollToJob=false;
        }
    } catch(e){
        if(at===version){
            if (!el("workerSync").hidden) {
                showWorkerSync(false);
                workerSnapshot=null;
                if (job) render();
            }
            message(e);
        }
    } finally{busy=false;if(at!==version)refresh();}
}
function render(){
    const {width,height,side,committed}=job, cols=Math.ceil(width/side), rows=Math.ceil(height/side);
    const total=rows*cols, done=new Set(committed), tileEvents=new Map();
    for(const e of events){
        if(!tileEvents.has(e.tile))tileEvents.set(e.tile,[]);
        tileEvents.get(e.tile).push(e);
    }
    el("title").textContent=job.filename;
    el("summary").replaceChildren(...[
        width+" × "+height+" px", ({gray:"灰度化",invert:"反色",gaussian:"高斯模糊",sobel:"Sobel 边缘检测",median:"中值去噪"})[job.operation],
        (job.priority==="high"?"高":"普通")+"优先级", "块边长 "+side+" px",
    ].map(value=>create("span",value)));
    el("progress").textContent="已提交 "+done.size+" / "+total+" 块";
    el("canvasLayout").textContent=cols+" 列 × "+rows+" 行";
    el("tileProgress").setAttribute("aria-valuetext",el("progress").textContent);
    el("workspace").style.setProperty("--image-aspect",String(width/height));
    el("tileProgress").max=total;
    el("tileProgress").value=done.size;
    const dimensions=[Math.min(side,width-(selected%cols)*side),Math.min(side,height-Math.floor(selected/cols)*side)];
    el("download").hidden=!job.complete;el("download").href="/api/jobs/"+key+"/download";
    const pick=(id,tile)=>{if(id===key){selected=tile;render();}else{choose(id,tile);}};
    const test=Boolean(job.run_id);
    el("jobTestResult").hidden=!test;
    el("timelineScopeLabel").hidden=!test;
    const peers=test&&el("timelineScope").value==="trial" ? [...related.values()] : [];
    const scope=el("timelineScope").value;
    if(cachedTimeline?.revision!==timelineRevision || cachedTimeline?.scope!==scope) {
        cachedTimeline={revision:timelineRevision,scope,model:timelineModel([{job,events},...peers])};
    }
    const model=cachedTimeline.model;
    const live=test ? job.runStatus==="running" : !job.complete;
    drawTimeline(el("timeline"),model,{key,tile:selected,range:el("timelineRange").value,pick,
        live});
    const runs=model.attempts.filter(item=>item.job.key===key);
    for(const {start,end} of runs){
        if(end) pendingStops.delete(stopIdentity(key,start));
    }
    const assignments=tileWorkers(runs,test?null:workerSnapshot,key,done,live);
    const currentTile=assignments.get(selected);
    const tileOwner=currentTile ? " · "+workerStyle(currentTile.worker).label : "";
    el("tileDimensions").textContent="图块 "+selected+" · "+dimensions.join(" × ")+" 像素"+tileOwner;
    const tileState=tile=>{
        const history=tileEvents.get(tile)||[];
        const assignment=assignments.get(tile);
        const running=["running","finishing","dispatched"].includes(assignment?.state);
        return {label:done.has(tile)?"已完成":running?"运行中":"等待",assignment,
                retry:history.some(e=>e.attempt>1||e.state==="requeued")};
    };
    renderCanvas({width,height,side,cols,rows,total,done,tileState,pick});
    const globalWorkers=user.role==="admin" && !test && workerSnapshot!==null;
    const canStop=globalWorkers;
    const workers=globalWorkers ? workerSnapshot : observedWorkers(model,job,live);
    const monitorSignature=JSON.stringify([key,globalWorkers,workers,[...pendingStops]]);
    if(monitorSignature!==workerPanelSignature){
        workerPanelSignature=monitorSignature;
        el("workerScope").textContent=test?"自动测试":globalWorkers?"主集群 · "+workers.length+" 个执行端":"当前作业";
        el("workerHint").textContent=test ? "此处显示本轮测试的执行记录。"
            : canStop ? "终止进程后，未提交的图块将重新排队。" : "";
        renderWorkerCards(el("workerCards"),workers,{key,canStop,pick,
            pending:(id,event)=>pendingStops.has(stopIdentity(id,event)),stop:stopCalculation,
            name:id=>jobItems.find(item=>item.key===id)?.filename||"其他作业"});
    }
    showTermination(tileEvents);
    const history=tileEvents.get(selected)||[], attemptsForTile=runs.filter(r=>r.start.tile===selected);
    el("attemptSummary").hidden=!attemptsForTile.length;
    el("attemptSummary").textContent=attemptsForTile.map(({start,end,commit,failure})=>{
        const result=commit?"已提交":failure?"提交失败":end?.state.startsWith("signal-")
            ? "信号 "+end.state.split("-")[1]+" 退出":end?"已退出":"计算中";
        return "第 "+start.attempt+" 次 · PID "+start.pid+"（"+result+"）";
    }).join(" → ");
    el("historyTitle").textContent="图块 "+selected+" · 执行历史";
    const native=new TaskItem(null,null,selected);native.element=create("div");native.monitor={document};native.init();
    native.elName.textContent="图块 "+selected;
    native.updateProgress({state:done.has(selected)?"DON":attemptsForTile.some(r=>!r.end)?"RUN":"RDY",
                           str:attemptsForTile.length,err:history.filter(e=>e.state==="killed"||e.state==="failed").length});
    el("nativeTask").replaceChildren(native.element);
    el("history").replaceChildren(...history.map(e=>{
        const state=labels[e.state]||e.state.replace(/^signal-/,"信号退出 ").replace(/^exit-/,"退出码 ");
        const row=create("li"), time=create("time",fmt(e.time_ms));
        time.dateTime=new Date(e.time_ms).toISOString();
        row.append(time,create("span",(e.attempt?"第 "+e.attempt+" 次 · ":"")+state+
            (e.worker?" · "+e.worker:"")+(e.pid?" · PID "+e.pid:"")+
            (e.state==="dispatched"?" · 派发序号 "+e.dispatch_sequence:"")));
        return row;
    }));
}

function renderCanvas({width,height,side,cols,rows,total,done,tileState,pick}) {
    const large=total>128;
    const uneven=(cols>1&&width%side!==0)||(rows>1&&height%side!==0);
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
        const source="/api/jobs/"+key+"/tiles/"+selected;
        if(!thumbnail.hidden&&thumbnail.getAttribute("src")!==source) thumbnail.src=source;
        return;
    }
    const grid=el("canvas");grid.style.aspectRatio=width+"/"+height;
    grid.style.gridTemplateColumns="repeat("+cols+", minmax(0, 1fr))";
    grid.style.gridTemplateRows="repeat("+rows+", minmax(0, 1fr))";
    const equal=uneven&&el("equalTiles").checked;
    if(!equal&&cols>1)grid.style.gridTemplateColumns="repeat("+(cols-1)+",minmax(0,1fr)) minmax(0,"+((width-(cols-1)*side)/side)+"fr)";
    if(!equal&&rows>1)grid.style.gridTemplateRows="repeat("+(rows-1)+",minmax(0,1fr)) minmax(0,"+((height-(rows-1)*side)/side)+"fr)";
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
            b.onclick=()=>{selected=t;render();};
            grid.append(b);
        }
        const {label:state,retry,assignment}=tileState(t);
        const appearance=assignment ? workerStyle(assignment.worker) : null;
        const badge=b.querySelector(".tile-worker");
        badge.hidden=!appearance?.badge;
        badge.textContent=appearance?.badge||"";
        b.dataset.worker=assignment?.worker||"";
        b.style.setProperty("--worker-color",appearance?.color||"");
        b.title="图块 "+t+" · "+state+(appearance?" · "+appearance.label:"");
        b.classList.toggle("running",state==="运行中");
        b.classList.toggle("worker-outline",Boolean(appearance?.badge&&(state==="运行中"||assignment.latest)));
        b.classList.toggle("retry",retry);
        b.classList.toggle("selected",t===selected);
        if(done.has(t)&&!b.querySelector("img")){const img=create("img");img.alt="已处理图块 "+t;img.src="/api/jobs/"+key+"/tiles/"+t;b.append(img);}
    }
}
api("me").then(signedIn).catch(()=>{});
setInterval(refresh,800);
setInterval(refreshPresets,1500);
