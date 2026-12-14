"use strict";
const el = id => document.getElementById(id);
const create = (tag, text) => Object.assign(document.createElement(tag), {textContent:text || ""});
let user, key, cursor = 0, events = [], selected = 0, job, busy = false, version = 0, listSignature;
let presetList, presetSignature, presetBusy = false, presetRunning = false, presetPolling = false, presetVersion = 0;
let presetSelection, scrollToJob = false, currentPresetRun;
let watchRun;
let jobRunFilter, jobView="workbench";
const currentJobs=new Set();
function scopedJobs() {
    if(jobView==="trace") return jobItems.filter(item=>item.run_id===jobRunFilter);
    return jobItems.filter(item=>!item.run_id && (jobView==="archive" || currentJobs.has(item.key)));
}
let jobItems = [], queueOffset = 0, queueSignature, lastQueueQuery;
let related = new Map();
let focusAttempt = false, lastJobDetail = 0, completedAt = 0, timelineRevision = 0, cachedTimeline;
let workerSnapshot = null, workerPanelSignature;
let lastTermination, lastWorkerSync;
const pendingStops = new Set();
const labels = {"source-shared":"读取共享原图","source-inode":"从镜像读取原图",queued:"进入队列",dispatched:"派发", started:"开始", killed:"已终止", failed:"失败", requeued:"重新入队，等待自动重试",
                "cuda-fallback":"CUDA 不可用，转 CPU 计算","cuda-computed":"CUDA 计算完成", committed:"提交完成", recovered:"已恢复提交", commit_failed:"提交失败"};
const fmt = ms => new Date(ms).toLocaleTimeString("zh-CN", {hour12:false, fractionalSecondDigits:3,hour:"2-digit",minute:"2-digit",second:"2-digit"});
function message(error) {
    el("notice").textContent = error.message || String(error);
    el("notice").dataset.kind = "error";
}
function accountUrl(path){
    const slot=new URLSearchParams(location.search).get("window");
    if(!slot)return path;
    const url=new URL(path,location.origin);
    url.searchParams.set("window",slot);
    return url.pathname+url.search;
}
el("newWindow").onclick=()=>{
    const width=Math.min(screen.availWidth,Math.max(720,Math.floor(screen.availWidth/2)));
    window.open("/?window="+crypto.randomUUID().replaceAll("-",""),"_blank",
        "noopener,popup,width="+width+",height="+Math.max(600,screen.availHeight-100)+",left="+(screen.availWidth-width));
};
async function api(path, options={}) {
    const r = await fetch(accountUrl("/api/"+path), options);
    if (!r.ok) {
        const error=new Error(({400:"输入或图片格式无效",401:"请登录或检查账号密码",403:"权限不足",404:"作业或图块不可用",409:"当前尝试已结束或结果尚未完成",413:"图片超过上传大小限制",429:"急件名额已满。可申请提额，或等急件结束后再提交。"})[r.status] || "服务暂时不可用");
        const problem=await r.json().catch(()=>null);
        if(problem?.error==="invalid_layout") error.message="分块不适用于这张图片，请增大边长或减少网格数量。";
        if(problem?.error==="settings_pending") error.message="全局设置正在应用，请稍后重试。";
        if(problem?.error==="memory_protection") error.message="当前处于内存保护模式。请先检查内存与服务恢复记录。";
        if(problem?.error==="capacity_requested"){
            error.message="空间不足，已通知管理员。扩容后请重新提交。";
            window.refreshCapacity?.();
        }
        if(problem?.error==="image_full") error.message="镜像空间或 inode 不足，请清理已结束的作业。";
        if(problem?.error==="result_integrity") error.message="成品校验失败，请联系管理员核验镜像和备份。";
        if(problem?.error==="host_memory_pressure") error.message="服务器当前可用内存不足，请稍后重试。";
        if(problem?.error==="memory_budget") error.message="本次解码预计需 "+Math.ceil(problem.estimated_bytes/1048576)+" MiB，超出当前内存预算。可稍后重试或缩小图片。";
        if(problem?.error==="owner_queue_full") error.message="本账号的在途作业已达上限，待作业完成或暂停后重试。";
        if(problem?.error==="queue_full") error.message="队列已满，请等已有作业完成后重试。";
        if(problem?.error==="class_reserved") error.message="空位暂为另一类作业保留，请稍后重试。";
        if(problem?.error==="upload_quota") error.message="原图存储额度不足，请删除已结束的作业后重试。";
        error.status=r.status;
        error.reason=problem?.error;
        throw error;
    }
    return r.json();
}
el("checkPixels").onclick=async()=>{
    const id=key, button=el("checkPixels"), status=el("pixelStatus");
    button.disabled=true;
    status.textContent="正在独立复算…";
    try{
        const result=await post("jobs/"+id+"/verify",{});
        if(id===key) status.textContent=result.verified
            ? "校验通过，"+result.pixels.toLocaleString()+" 个像素全部一致"
            : "校验未通过，"+result.wrong_pixels.toLocaleString()+" 个像素不同";
    }catch(error){
        if(id===key) status.textContent=error.message;
    }finally{
        if(id===key) button.disabled=false;
    }
};
function post(path, data) {
    const form = data instanceof FormData;
    return api(path,{method:"POST",headers:form?{"X-Image-Lab":"1"}:{"X-Image-Lab":"1","Content-Type":"application/json"},
                     body:form?data:JSON.stringify(data)});
}
// Keep labels and values independent so long names can wrap without truncating status.
function facts(element, pairs) {
    element.replaceChildren(...pairs.filter(([,value])=>value!=null).map(([label,value])=>{
        const group=create("div");
        group.append(create("dt",label),create("dd",String(value)));
        return group;
    }));
}
function signedIn(info) {
    el("registration").hidden=true; el("initialSetup").hidden=true; el("invitePanel").hidden=info.role!=="admin";
    user=info; el("login").hidden=true; el("console").hidden=false; el("logout").hidden=false;
    el("identity").replaceChildren(create("strong",info.display_name||info.name),create("span",info.role==="admin"?"管理员":"普通用户"));
    el("jobsTitle").textContent="当前作业";
    el("viewNav").hidden=false;
    el("reportNav").hidden=el("demoActions").hidden=el("manualDemo").hidden=info.role!=="admin";
    el("memoryPanel").hidden=info.role!=="admin";refreshMemory();
    if (info.role==="admin") el("demoSample").src=accountUrl("/api/presets/samples/0");
    document.body.dataset.role=info.role;
    window.refreshQuota?.();
    el("archiveNav").textContent=info.role==="admin"?"全部作业":"我的作业";
    el("listHint").textContent="本次提交及正在处理的作业";
    refresh();
}
async function refreshSetup() {
    const {pending,demo}=await api("setup");
    if(demo){
        el("experience").hidden=false;
        const range=(prefix,n)=>prefix+"1"+(n>1?" – "+prefix+n:"");
        facts(el("demoCredentials"),[["管理员",range("manager",demo.managers)],
            ["普通用户",range("user",demo.users)],["演示密码","123456"]]);
        el("demoCredentials").hidden=false;
    }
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
    try {el("inviteCode").textContent=(await post("invite",{})).code+" （1 小时内有效）";}
    catch(err){message(err);}
};
el("login").onsubmit=async e=>{
    e.preventDefault();
    try {signedIn(await post("login",Object.fromEntries(new FormData(e.target))));e.target.reset();el("notice").textContent="";}
    catch(err){message(err);}
};
const guide=el("guide"), accountDialog=el("accountDialog");
el("guideButton").onclick=el("helpLogin").onclick=()=>guide.showModal();
for(const button of document.querySelectorAll("dialog [data-close]"))
    button.onclick=()=>button.closest("dialog").close();
const credentials=el("accountAction");
const operations={
    changePass:["修改密码","settings/password",["current_password","new_password","repeat"],"修改后，所有设备需要重新登录。"],
    createKey:["生成恢复码","settings/recovery",["current_password"],"有效期 30 天。生成新码后，旧码立即失效。"],
    closeAccount:["注销账号","settings/close",["current_password","confirm"],"请先删除名下作业。注销后不能恢复账号或重新使用该用户名。"],
    forgot:["重置密码","reset-password",["name","code","new_password","repeat"],"使用设置中生成的一次性恢复码。没有恢复码请联系本机维护人员。"]
};
let credentialAction,submitting=false;
for(const [id,[title,path,keys,note]] of Object.entries(operations)){
    el(id).onclick=()=>{
        if(submitting)return;
        credentials.reset();
        credentialAction={id,path};
        el("actionTitle").textContent=title;
        el("actionNote").textContent=note;
        el("actionResult").textContent="";
        el("accountSubmit").hidden=false;
        el("accountSubmit").textContent=title;
        el("accountSubmit").classList.toggle("danger",id==="closeAccount");
        for(const input of credentials.querySelectorAll("input")){
            input.disabled=input.parentElement.hidden=!keys.includes(input.name);
        }
        if(id==="forgot") credentials.elements.name.value=el("login").elements.name.value;
        accountDialog.showModal();
    };
}
accountDialog.onclose=()=>{
    credentials.reset();
    el("actionResult").textContent="";
};
credentials.onsubmit=async e=>{
    e.preventDefault();
    if(submitting)return;
    const {id,path}=credentialAction, data=Object.fromEntries(new FormData(credentials));
    const output=el("actionResult");
    if(data.repeat!==data.new_password){output.textContent="两次输入的新密码不同。";return;}
    if(id==="closeAccount"&&data.confirm!==user.name){output.textContent="请输入登录用户名。";return;}
    delete data.repeat;
    submitting=true;el("accountSubmit").disabled=true;
    try{
        const result=await post(path,data);
        if(id==="createKey"){
            credentials.reset();
            for(const input of credentials.querySelectorAll("input"))input.parentElement.hidden=input.disabled=true;
            el("accountSubmit").hidden=true;
            el("actionNote").textContent="请妥善保存，关闭后无法再次查看。";
            if(accountDialog.open)output.textContent=result.code;
            return;
        }
        sessionStorage.setItem("accountMessage",id==="closeAccount"?"账号已注销。":"密码已更新，请重新登录。");
        location.reload();
    }catch(error){
        output.textContent=({last_admin:"请先添加另一位管理员。",account_has_jobs:"请先处理并删除自己的作业。"})[error.reason]||
            (error.status===403?(id==="forgot"?"用户名或恢复码无效。":"当前密码不正确。"):error.message);
    }finally{submitting=false;el("accountSubmit").disabled=false;}
};
const accountMessage=sessionStorage.getItem("accountMessage");
if(accountMessage){
    sessionStorage.removeItem("accountMessage");
    el("notice").textContent=accountMessage;
    el("notice").dataset.kind="success";
}
el("logout").onclick=async()=>{try{await post("logout",{});location.reload();}catch(e){message(e);}};
const uploadForm = el("upload");
uploadForm.elements.image.addEventListener("change", () => {
    const files=uploadForm.elements.image.files;
    const name=files.length>1 ? "已选 "+files.length+" 张图" : files[0]?.name || "PNG / JPEG";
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
    const files=data.getAll("image");
    let accepted=0;
    try {
        for (const file of files) {
            const digest=await crypto.subtle.digest("SHA-256",await file.arrayBuffer());
            const pending=JSON.stringify(["image-upload",user.name,file.name,data.get("operation"),
                data.get("priority"),Array.from(new Uint8Array(digest))]);
            const id=sessionStorage.getItem(pending) || crypto.randomUUID();
            sessionStorage.setItem(pending,id);
            data.set("image",file);
            data.set("request_id",id);
            const result=await post("jobs",data);
            sessionStorage.removeItem(pending);
            accepted++;
            if(data.get("priority")==="high")window.refreshQuota?.();
            currentJobs.add(result.key);
            if(document.body.dataset.view!=="workbench")setView("workbench");
            if(!jobItems.some(item=>item.execution))choose(result.key,0,true);
            else refresh();
        }
        uploadForm.reset();
        el("notice").textContent="";
    } catch(err) {
        if(accepted){
            const remaining=new DataTransfer();
            for(const file of files.slice(accepted)) remaining.items.add(file);
            uploadForm.elements.image.files=remaining.files;
            uploadForm.elements.image.dispatchEvent(new Event("change"));
        }
        const detail=err.status===503 || err instanceof TypeError
            ? "尚未收到提交确认。用相同图片和设置再次提交，可继续原作业。" : err.message;
        message(new Error((accepted ? "已提交 "+accepted+" 张。":"")+detail));
    } finally {
        button.disabled=false;
    }
};
el("pauseJob").onclick=async e=>{
    const button=e.currentTarget;
    button.disabled=true;
    try {
        const result=await post("jobs/"+key+"/"+button.dataset.action,{});
        el("notice").dataset.kind="success";
        el("notice").textContent=result.state==="paused"?"已暂停新派发。正在处理的图块可完成并保存。":"已恢复派发，继续处理剩余图块。";
        await refresh();
    } catch(err){message(err);}
    finally{button.disabled=false;}
};
el("ownJobAction").onclick=async()=>{
    const id=key, button=el("ownJobAction"), action=button.dataset.action;
    if(!confirm(action==="delete"?"永久删除这份作业、原图和成品？":"取消这份作业并停止后续计算？")) return;
    button.disabled=true;
    try {
        await post("jobs/"+id+"/"+action,{});
        if(action==="delete") location.reload();
        else await refresh();
    } catch(err){message(err);}
    finally{button.disabled=false;}
};
el("manualDemo").onclick=async()=>{
    const button=el("manualDemo");
    button.disabled=true;
    try {
        const result=await post("jobs/demo",{});
        el("notice").textContent="";
        currentJobs.add(result.key);
        setView("workbench");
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
    window.endHistory?.();
    el("toolsToggle").setAttribute("aria-expanded","false");
    el("pauseJob").hidden=el("ownJobAction").hidden=el("jobLifecycle").hidden=true;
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
    setView("trace");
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
    el("presetStatus").replaceChildren(create("strong",statusLabels[run.status]));
    if(run.elapsed_s!=null) el("presetStatus").append(create("span","用时 "+run.elapsed_s.toFixed(1)+" 秒"));
    el("presetStatus").dataset.status=run.status;
    const traces=Object.entries(run.traces||{});
    el("runMemory").hidden=!traces.length;
    if(traces.length){
        const track=el("runTrack"),seek=el("runSeek");
        track.replaceChildren(...traces.map(([label],n)=>new Option(label,n)));
        seek.oninput=()=>{
            const [title,points]=traces[Number(track.value)];
            window.plotUsage(el("runUsage"),points,points[Number(seek.value)]?.ms??Infinity,title);
        };
        track.onchange=()=>{seek.max=traces[Number(track.value)][1].length-1;seek.value=seek.max;seek.oninput();};
        track.onchange();
    }
    const history=el("presetHistory");
    history.replaceChildren(...run.history.map(record=>new Option(title(record.preset)+"（"+statusLabels[record.status]+"）"
        +"  "+new Date(record.updated_ms).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"}),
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
        link.href=accountUrl("/api/presets/run/"+run.id+"/"+name);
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
        watchRun=run.id;
        el("presetResult").scrollIntoView({block:"nearest"});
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
    if (user?.role!=="admin" || document.body.dataset.view!=="report" || el("liveLab").hidden || presetBusy || presetPolling) return;
    presetPolling=true;
    const version=presetVersion;
    try {
        if (!presetList) {
            presetList=await api("presets");
            const order=["images","baseline","shares","recovery"];
            const rank=id=>order.includes(id)?order.indexOf(id):order.length;
            presetList.cards.sort((a,b)=>rank(a.id)-rank(b.id));
            el("presetCards").replaceChildren(...presetList.cards.map(card=>{
                const item=create("section");
                item.className="preset-card";
                item.dataset.extra=String(!order.includes(card.id));
                const detail=create("details");
                detail.append(create("summary","步骤与判定"),create("p",card.scenario),create("p","通过条件："+card.expected));
                item.append(create("h3",card.title));
                if (card.samples?.length) {
                    const gallery=create("div");
                    gallery.className="sample-gallery";
                    gallery.append(...card.samples.map(({id,label})=>{
                        const image=create("img");
                        image.src=accountUrl("/api/presets/samples/"+id);
                        image.alt=image.title=label;
                        image.loading="lazy";
                        return image;
                    }));
                    detail.append(gallery);
                }
                const button=create("button","运行");
                button.setAttribute("aria-label","运行"+card.title);
                button.dataset.preset=card.id;
                button.onclick=()=>runPreset(card.id);
                item.append(button,detail);
                return item;
            }));
            const more=create("details");
            more.id="extraChecks";
            more.append(create("summary","其他专项测试"),...el("presetCards").querySelectorAll('[data-extra="true"]'));
            el("presetCards").append(more);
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
    const target="图块 "+selected+(start?"（PID "+start.pid+"）":"");
    let result="已发送终止请求，等待执行端确认";
    if (commit) result=(next?"PID "+next.pid+" 已接手，":"")+"完成提交";
    else if (next) result="PID "+next.pid+" 已接手，等待提交";
    else if (queued) result="已重新入队，等待下一次派发";
    else if (exit) result="尝试已结束，等待调度结果";
    const status=target+"，"+result+(job.complete?"。整图已完成。":"");
    if (el("terminateStatus").textContent!==status) el("terminateStatus").textContent=status;
    const steps=[
        [start,"开始计算"], [exit,exit?.state.startsWith("signal-")?"信号 "+exit.state.slice(7)+" 退出":"执行失败"],
        [queued,"重新入队"], [dispatch,"重新派发"+(dispatch?.worker?"至"+workerStyle(dispatch.worker).label:"")],
        [next,"新 PID 接手"], [commit,"持久化提交"],
    ].filter(([event])=>event);
    el("recoverySteps").replaceChildren(...steps.map(([event,label])=>{
        const item=create("li");
        item.append(create("time",fmt(event.time_ms)),create("span",label));
        if(event.pid) item.append(create("code","PID "+event.pid));
        return item;
    }));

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
    const visible=scopedJobs();
    const signature=JSON.stringify([visible,key]);
    if(signature===listSignature) return;
    listSignature=signature;
    el("jobs").replaceChildren(...visible.map(item=>{
        const state=["DON","OFF","ERR","RUN","RDY"].find(s=>item.state?.includes(s));
        const title=item.filename===item.key?"作业 #"+item.id:item.filename;
        const detail=item.preset
            ? "验收："+({baseline:"性能复测",shares:"名额借还",joint:"综合故障",competition:item.trial,load:item.trial,images:"图片校验",priority:"优先级",recovery:"故障重派",storage:"镜像",sessions:"双客户端"})[item.preset]
                +({running:"（运行中）",passed:"（通过）",failed:"（失败）"}[item.run_status]||"")
            : ({DON:"完成",OFF:item.paused?"已暂停":"已取消",ERR:"错误",RUN:"运行中",RDY:"就绪"}[state]||item.state);
        const owner=user.role==="admin" && item.owner ? item.owner : "";
        const button=create("button");
        const filename=create("span",title);
        filename.className="job-name";
        filename.title=title;
        const metadata=create("span");
        metadata.append(create("span",detail));
        if(owner) metadata.append(create("small",owner));
        metadata.className="job-meta";
        button.append(filename,metadata);
        button.dataset.state=item.paused?"PAUSED":state||"";
        button.dataset.jobKey=item.key;
        button.setAttribute("aria-label",[title,detail,owner].filter(Boolean).join("，"));
        button.setAttribute("aria-current",String(item.key===key));
        button.onclick=()=>{choose(item.key);};
        return button;
    }));
}

const policies = {
    priority:"严格优先级", fifo:"FIFO 实验对照", weighted:"加权轮转 3∶1",
    sjf:"优先级短作业", fair:"用户公平轮转", aging:"等待老化", adaptive:"自适应"
};
const policyHints = {
    priority:"急件先派，同级按入队顺序。",
    fifo:"仅供对照，按入队顺序派发，忽略优先级。",
    weighted:"两级均有积压时，派发三个急件块后派一个普通块。",
    sjf:"总块数除以权重，得分低的先派。急件权重 3，普通权重 1。",
    fair:"按用户轮转，每次一块。用户内部急件优先。",
    aging:"普通块等待达到阈值后，与急件一起按入队顺序派发。",
    adaptive:"两级积压时按 3∶1 派发，普通块超时后按 1∶1 交替。"
};
el("policySelect").onchange=async e=>{
    const select=e.target;
    select.disabled=true;
    try {
        const saved=await post("scheduler",{policy:select.value});
        el("policyHint").textContent=policyHints[saved.policy]+" 已应用，运行中的图块继续计算。";
    } catch(err) {message(err);}
    finally {select.disabled=false;queueSignature=null;await refresh();}
};
function dispatchReason(d) {
    if(!d)return "";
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

function renderQueue(result) {
    el("queuePanel").hidden=false;
    queueOffset=result.offset;
    const signature=JSON.stringify(result);
    if (queueSignature===signature) return;
    queueSignature=signature;
    const scope=result.scope==="test"?"本轮":"全局";
    const policyName=policies[result.policy];
    el("policyControl").hidden=result.scope==="test";
    el("policySelect").disabled=true;
    {
        el("policySelect").value=result.policy;
        const threshold=["aging","adaptive"].includes(result.policy) ? " 提级阈值 "+result.aging_ms+" ms。" : "";
        el("policyHint").textContent=threshold;
        el("policySelect").title=policyHints[result.policy]||"";
    }
    const wait=result.normal_wait;
    el("queueWait").hidden=!wait?.count;
    if(wait?.count) {
        el("queueWait").textContent="普通块最长等待 "+(wait.oldest_ms/1000).toFixed(1)+" 秒，"+wait.over+" / "+wait.count+" 块达到 "+(result.aging_ms/1000)+" 秒。";
        el("queueWait").classList.toggle("warning",wait.over>0);
    }
    el("queueSummary").textContent=result.total
        ? scope+"待派发 "+result.total+" 块，其中高优 "+result.high+" 块。"
        : scope+"暂无待派发图块。";
    if (policyName && result.scope==="test") el("queueSummary").prepend(create("strong",policyName));
    if (result.policy==="weighted" && result.total)
        el("queueSummary").append(create("span","按优先级分组显示，组内先进先出"));
    el("queueDetails").hidden=!result.total;
    const filter=el("queueFilter"), previous=filter.value;
    filter.replaceChildren(new Option("全部作业",""),...result.groups.map(
        group=>new Option(group.filename+"（"+group.count+" 块）",group.key)));
    if (result.groups.some(group=>group.key===previous)) filter.value=previous;
    if (["sjf","fair","aging","adaptive"].includes(result.policy) && result.total) el("queueSummary").append(create("span","列表按入队时间显示，派发顺序见时间线"));
    const head=["priority","fifo"].includes(result.policy) && result.offset===0 && !filter.value && result.rows[0];
    if (head) el("queueSummary").append(create("span","队首　"+head.filename+"（图块 "+head.tile+"）"));
    const list=el("queue");
    list.start=result.offset+1;
    list.replaceChildren(...result.rows.map(row=>{
        const item=create("li"), button=create("button");
        button.append(create("small",row.priority==="high"?"急件":"普通"),create("span",row.filename),create("strong","图块 "+row.tile));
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
    if (["report","memory","trace"].includes(view) && user?.role!=="admin") return;
    const projection=view==="projection", report=view==="report";
    version++;
    const changedScope=["archive","trace","workbench"].includes(view) && view!==jobView;
    document.body.dataset.view=view;
    if(!report) window.stopReplay?.();
    if(!changedScope && job?.complete && !el("eventPlayback").hidden)el("eventEnd").click();
    if(changedScope) {
        jobView=view;
        const trace=view==="trace", archive=view==="archive";
        el("workspaceTitle").textContent=trace?"自测作业":archive?"作业记录":"图像处理";
        el("jobsTitle").textContent=trace?"本轮作业":archive?el("archiveNav").textContent:"当前作业";
        el("listHint").textContent=trace?"仅显示本次自测":archive?"包括已结束和已暂停的作业":"本次提交及正在处理的作业";
        el("emptyTitle").textContent=trace?"本轮作业":archive?"暂无作业记录":"选择图片，开始处理";
        el("emptyCopy").textContent=trace?"选择一份测试作业查看执行过程。":archive?"提交图片后可在这里查看和管理。":"可批量上传 PNG 或 JPEG，提交后在这里查看进度。";
        el("empty").hidden=false;
        el("queuePanel").hidden=true;
        el("jobs").replaceChildren();
        choose(null);
    }
    el("archiveNav").setAttribute("aria-current",view==="archive"?"page":"false");
    for(const id of ["settings","storage"]){
        el(id+"Nav").setAttribute("aria-current",view===id?"page":"false");
        el(id+"Panel").hidden=view!==id;
    }
    el("presetPanel").hidden=!report;
    el("memoryPanel").hidden=view!=="workbench"||user?.role!=="admin";
    if(!el("memoryPanel").hidden)refreshMemory();
    el("viewNav").hidden=projection;
    el("projectionLabel").hidden=!projection;
    el("projectView").setAttribute("aria-pressed",String(projection));
    el("projectView").textContent=projection?"退出投影":"投影视图";
    el("workbenchNav").setAttribute("aria-current",view==="workbench"?"page":"false");
    el("reportNav").setAttribute("aria-current",report||view==="trace"?"page":"false");
    if (view==="settings"||view==="storage") {
        el(view+"Title").focus({preventScroll:true});
        window.openControlPanel(view);

    } else if (report) {
        el("reportHeading").focus({preventScroll:true});
        window.openLab();
    } else if (projection) {
        el("projectView").focus({preventScroll:true});
    } else {
        el(view==="trace"?"reportNav":view+"Nav").focus({preventScroll:true});
    }
    window.scrollTo(0,0);
}
el("workbenchNav").onclick=el("returnWorkbench").onclick=()=>setView("workbench");
el("archiveNav").onclick=()=>setView("archive");
el("reportNav").onclick=()=>setView("report");
el("goLabs").onclick=()=>{
    el("liveLab").hidden=true;
    setView("report");
};
el("pickImages").onclick=()=>{
    el("toolsToggle").setAttribute("aria-expanded","true");
    uploadForm.elements.image.click();
};
el("projectView").onclick=()=>setView(document.body.dataset.view==="projection"?jobView:"projection");
document.addEventListener("keydown",event=>{
    if (event.key==="Escape" && document.body.dataset.view==="projection") {
        setView(jobView);
        el("projectView").focus();
    }
});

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
        (lastWorkerSync?"，最近同步 "+new Date(lastWorkerSync).toLocaleTimeString("zh-CN",{hour12:false}):"");
}

// A submission may sit in the queue for a long time. Track actual attempts,
// never infer execution order from job IDs, filenames or queue positions.
let followedAttempt="",followScope="",startWatermark=0;
function followExecution(jobs){
    const scope=jobView==="trace"?jobRunFilter:jobView;
    if(scope!==followScope){
        followScope=scope;followedAttempt="";startWatermark=0;
    }
    if(jobView==="archive"||window.isReplaying?.())return false;
    const candidates=jobs.filter(j=>jobView==="trace"?j.run_id===scope&&j.run_status==="running":!j.run_id);
    const latest=(a,b)=>b.time_ms-a.time_ms||b.attempt-a.attempt||b.tile-a.tile||a.key.localeCompare(b.key);
    const entries=field=>candidates.filter(j=>j[field]).map(j=>({key:j.key,...j[field]})).sort(latest);
    const live=entries("execution")[0],last=entries("last_start")[0];
    // A short tile may have started and ended between polls.
    const target=live||(last && startWatermark && last.time_ms>startWatermark?last:null);
    startWatermark=Math.max(startWatermark,last?.time_ms||1);
    if(!target)return false;
    const id=[target.key,target.tile,target.attempt,target.pid,target.time_ms].join("/");
    if(id===followedAttempt)return false;
    followedAttempt=id;
    if(jobView==="workbench")currentJobs.add(target.key);
    if(key!==target.key){
        const snapshot=workerSnapshot;
        choose(target.key,target.tile);
        workerSnapshot=snapshot;
    }else selected=target.tile;
    return true;
}
async function refresh() {
    if (!user || busy || (document.body.dataset.view==="report" && el("liveLab").hidden) || ["settings","storage","memory"].includes(document.body.dataset.view)) return;
    busy=true;let at=version;
    try {
        const queueScope=el("queueScope").value==="test" ? key||"" : "";
        const queuePath="queue?offset="+queueOffset+"&job="+encodeURIComponent(el("queueFilter").value)+"&scope="+queueScope;
        const queueStatus=queueScope && jobItems.find(item=>item.key===queueScope)?.run_status;
        const queueQuery=queuePath+"@"+queueStatus;
        const queueArchived=queueStatus && queueStatus!=="running";
        const inReport=document.body.dataset.view==="report";
        const needsQueue=!inReport && user.role==="admin" && (!queueScope||queueStatus) &&
            (!queueArchived || queueQuery!==lastQueueQuery);
        const watchWorkers=!inReport && user.role==="admin" && jobView==="workbench";
        const jobPath=inReport?(watchRun?"jobs?follow="+encodeURIComponent(watchRun):"jobs"):jobView==="trace"?"jobs?follow="+encodeURIComponent(jobRunFilter):
            jobView==="archive"?"jobs?scope=regular":"jobs?scope=regular&follow=main";
        const [jobs,ready,workerRows]=await Promise.all([
            api(jobPath),needsQueue?api(queuePath).catch(error=>{
                if(queueScope && error.status===404)return null;
                throw error;
            }):Promise.resolve(null),
            watchWorkers?api("workers").catch(()=>null):Promise.resolve(null),
        ]);
        if(at!==version)return;
        const workersChanged=JSON.stringify(workerRows)!==JSON.stringify(workerSnapshot);
        workerSnapshot=workerRows;
        el("workerSync").hidden=!watchWorkers;
        if (watchWorkers) showWorkerSync(workerRows!==null);
        if(ready) {lastQueueQuery=queueQuery;renderQueue(ready);}
        jobItems=jobs;
        const moved=!inReport && followExecution(jobs);
        if(moved)at=version;
        for(const item of jobs) {
            if(!item.run_id && !item.paused && !/\b(DON|ERR|OFF)\b/.test(item.state||"")) currentJobs.add(item.key);
        }
        const regular=scopedJobs();
        el("jobCount").textContent=regular.length;
        el("activeCount").textContent=regular.filter(item=>item.state?.includes("RUN") && !item.state.includes("OFF")).length;
        el("completeCount").textContent=regular.filter(item=>item.state?.includes("DON")).length;
        el("presetJobs").disabled=!jobs.some(item=>item.run_id===currentPresetRun?.id);
        if (document.body.dataset.view==="report"){
            if(watchRun && watchRun===currentPresetRun?.id && jobs.some(j=>j.run_id===watchRun&&j.last_start)){
                watchRun=null;
                el("presetJobs").click();
            }
            return;
        }
        renderJobs();
        if(moved){
            const nav=el("jobs"),active=nav.querySelector('[aria-current="true"]');
            if(active)nav.scrollTop+=active.getBoundingClientRect().top-nav.getBoundingClientRect().top-
                (nav.clientHeight-active.offsetHeight)/2;
        }
        if(!key){
            const initial=regular[0];
            if(initial) choose(initial.key);
            return;
        }
        const path="jobs/"+key;
        const listed=jobs.find(entry=>entry.key===key);
        if(!listed && jobView==="trace" && currentPresetRun?.preset==="baseline"){
            if(!regular.length){
                el("workspace").hidden=true;
                el("empty").hidden=false;
                el("emptyCopy").textContent="本轮镜像已释放，正在切换下一轮。";
                const status=await api("presets/run?id="+encodeURIComponent(jobRunFilter));
                if(at===version&&status?.status!=="running")setView("report");
            }else choose(regular[0].key);
            return;
        }
        const action=el("ownJobAction");
        action.hidden=!listed || listed.run_id!=null || listed.owner!==user.name;
        const terminal=/\b(DON|ERR|OFF)\b/.test(listed?.state||"");
        const paused=listed?.paused && !listed.state.includes("DON");
        el("jobLifecycle").hidden=!paused && !listed?.state?.includes("OFF");
        el("jobLifecycle").textContent=paused
            ? (listed.state.includes("RUN")?"暂停中，等待在途块保存":"已暂停，进度已保留")
            : "已取消，保留已提交块";
        const pause=el("pauseJob");
        pause.hidden=typeof refreshMemory!=="function" || action.hidden || (terminal&&!paused);
        pause.dataset.action=paused?"resume":"pause";
        pause.textContent=paused?"继续作业":"暂停作业";
        action.dataset.action=terminal&&!paused?"delete":"cancel";
        action.textContent=terminal&&!paused?"删除作业":"取消作业";
        const retired=listed?.run_status;
        const archived=Boolean(retired && retired!=="running");
        const frozen=Boolean(job && (job.run_id ? archived&&job.runStatus===retired
            : job.complete&&Date.now()-completedAt>2500));
        const peerJobs=el("timelineScope").value!=="trial"?[]:listed?.run_id
            ? jobs.filter(peer=>peer.key!==key && peer.run_id===listed.run_id && peer.trial===listed.trial &&
                (listed.preset!=="baseline"||peer.execution))
            : jobView==="workbench" && user.role==="admin"
                ? jobs.filter(peer=>peer.key!==key && (peer.execution||related.has(peer.key))) : [];
        const currentPeers=new Set(peerJobs.map(peer=>peer.key));
        for(const id of related.keys())if(!currentPeers.has(id)){related.delete(id);cachedTimeline=null;}
        const peersToRead=peerJobs.filter(peer=>!related.get(peer.key)?.finished);
        if(frozen && !peersToRead.length){
            if(workersChanged||moved)render();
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
            (item.grid_x*item.grid_y||Math.ceil(item.width/item.side)*Math.ceil(item.height/item.side))>128?"recent":"all";
        for (const [peer, addition] of peerDeltas) {
            if (!addition) continue;
            const previous=related.get(peer.key)?.events||[];
            related.set(peer.key,{job:peer,events:previous.concat(addition.events),cursor:addition.cursor,
                finished:archived||/\b(DON|ERR)\b/.test(peer.state||"")});
        }
        if(delta.events.length || peerDeltas.some(([,addition])=>addition.events.length))timelineRevision++;
        item.runStatus=retired;item.id=listed?.id??item.id;item.owner=item.owner||listed?.owner;
        job=item;cursor=delta.cursor;events.push(...delta.events);
        el("workspace").hidden=false;el("empty").hidden=true;
        if(changed||workersChanged||moved)render();
        if(moved){
            const labels=el("runLabels"), hit=labels.querySelector(".selected");
            if(hit)labels.scrollTop+=hit.getBoundingClientRect().top-labels.getBoundingClientRect().top-
                (labels.clientHeight-hit.offsetHeight)/2;
        }
        window.prepareHistory?.(job,events);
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
    if(window.historyFrame?.(job,events))return;
    drawJob(job,events,false);
}
function drawJob(job,events,playback){
    const {width,height,side,committed}=job, cols=job.grid_x||Math.ceil(width/side), rows=job.grid_y||Math.ceil(height/side);
    const total=rows*cols, done=new Set(committed), tileEvents=new Map();
    for(const e of events){
        if(!tileEvents.has(e.tile))tileEvents.set(e.tile,[]);
        tileEvents.get(e.tile).push(e);
    }
    el("title").textContent=job.filename;
    const route=job.route;
    const op=({gray:"灰度化",invert:"反色",gaussian:"高斯模糊",sobel:"Sobel 边缘检测",median:"中值去噪"})[job.operation];
    facts(el("summary"),[["用户",job.owner||"测试集群"],["作业","#"+(job.id??job.key.slice(0,8))],["原图",width+" × "+height+" px"],["算子",op],
        ["优先级",job.priority==="high"?"高":"普通"],
        ["分块",total===1?"整图处理":job.grid_x?"均分 "+cols+" × "+rows:side+" px，"+total+" 块"],
        ["优化目标",route?.goal?({eco:"节省资源",balanced:"平衡",performance:"性能优先"})[route.goal]:null],
        ["作业并发",route?("最多 "+route.planned_slots+" 端"):null],
        ["计算方式",route?(route.backend!=="cpu"?"优先使用 GPU":route.compute==="resident"?"常驻 CPU":"独立 CPU"):null]]);
    el("progress").textContent="已提交 "+done.size+" / "+total+" 块";
    el("canvasLayout").textContent=cols+" 列 × "+rows+" 行";
    el("tileProgress").setAttribute("aria-valuetext",el("progress").textContent);
    el("workspace").style.setProperty("--image-aspect",String(width/height));
    el("tileProgress").max=total;
    el("tileProgress").value=done.size;
    const extent=(size,count,index)=>Math.floor((index+1)*size/count)-Math.floor(index*size/count);
    const dimensions=job.grid_x?[extent(width,cols,selected%cols),extent(height,rows,Math.floor(selected/cols))]
        :[Math.min(side,width-(selected%cols)*side),Math.min(side,height-Math.floor(selected/cols)*side)];
    el("download").hidden=!job.complete;el("download").href=accountUrl("/api/jobs/"+key+"/download");
    el("verification").hidden=!job.complete||Boolean(job.run_id);
    if(el("verification").dataset.key!==key){
        el("verification").dataset.key=key;
        el("pixelStatus").textContent="可用原图独立复算并逐像素比对，会额外占用 CPU 和内存。";
        el("checkPixels").disabled=false;
    }
    const pick=(id,tile)=>{if(id===key){selected=tile;render();}else{choose(id,tile);}};
    const test=Boolean(job.run_id);
    el("jobTestResult").hidden=!test;
    const groupView=test||jobView==="workbench"&&user.role==="admin";
    el("timelineScopeLabel").hidden=!groupView||playback;
    el("timelineScope").options[0].textContent=test?"同轮作业":"并行作业";
    const peers=!playback&&groupView&&el("timelineScope").value==="trial" ? [...related.values()] : [];
    const scope=el("timelineScope").value;
    if(playback||cachedTimeline?.revision!==timelineRevision || cachedTimeline?.scope!==scope) {
        cachedTimeline={revision:timelineRevision,scope,model:timelineModel([{job,events},...peers])};
    }
    const model=cachedTimeline.model;
    const live=playback?false:test ? job.runStatus==="running" : !job.complete && !jobItems.find(entry=>entry.key===key)?.state?.includes("OFF");
    drawTimeline(el("timeline"),model,{key,tile:selected,range:el("timelineRange").value,pick,
        live});
    if(playback)cachedTimeline=null;
    const runs=model.attempts.filter(item=>item.job.key===key);
    for(const {start,end} of runs){
        if(end) pendingStops.delete(stopIdentity(key,start));
    }
    const assignments=tileWorkers(runs,test||playback?null:workerSnapshot,key,done,live);
    const currentTile=assignments.get(selected);
    const tileOwner=currentTile ? "，由"+workerStyle(currentTile.worker).label+"处理" : "";
    el("tileDimensions").textContent="图块 "+selected+"，"+dimensions.join(" × ")+" 像素"+tileOwner;
    const tileState=tile=>{
        const history=tileEvents.get(tile)||[];
        const assignment=assignments.get(tile);
        const running=["running","finishing","dispatched"].includes(assignment?.state);
        return {label:done.has(tile)?"已完成":running?"运行中":"等待",assignment,
                retry:history.some(e=>e.attempt>1||e.state==="requeued")};
    };
    renderCanvas({width,height,side,cols,rows,total,done,tileState,pick});
    const globalWorkers=!playback && jobView==="workbench" && user.role==="admin" && !test && workerSnapshot!==null;
    const canStop=globalWorkers;
    const workers=globalWorkers ? workerSnapshot : observedWorkers(model,job,live);
    const monitorSignature=JSON.stringify([key,selected,globalWorkers,workers,[...pendingStops]]);
    if(monitorSignature!==workerPanelSignature){
        workerPanelSignature=monitorSignature;
        el("workerScope").textContent=test?"自动测试":globalWorkers?"主集群（"+workers.length+" 端）":"当前作业";
        el("workerHint").textContent=test ? "此处显示本轮测试的执行记录。"
            : canStop ? "终止进程后，未提交的图块将重新排队。" : "";
        renderWorkerCards(el("workerCards"),workers,{key,selected,canStop,pick,
            pending:(id,event)=>pendingStops.has(stopIdentity(id,event)),stop:stopCalculation,
            name:id=>{
                const ref=jobItems.find(item=>item.key===id);
                return ref?(ref.owner||"测试集群")+" · #"+ref.id+" · "+ref.filename:"其他作业";
            }});
    }
    showTermination(tileEvents);
    const history=tileEvents.get(selected)||[], attemptsForTile=runs.filter(r=>r.start.tile===selected);
    el("attemptSummary").hidden=!attemptsForTile.length;
    el("attemptSummary").replaceChildren(...attemptsForTile.map(({start,end,commit,failure})=>{
        const result=commit?"已提交":failure?"提交失败":end?.state.startsWith("signal-")
            ? "信号 "+end.state.split("-")[1]+" 退出":end?"已退出":"计算中";
        const chip=create("span");
        chip.append(create("span","第 "+start.attempt+" 次"),create("code","PID "+start.pid),create("strong",result));
        return chip;
    }));
    el("historyTitle").textContent="图块 "+selected+" 的执行历史";
    const native=new TaskItem(null,null,selected);native.element=create("div");native.monitor={document};native.init();
    native.elName.textContent="图块 "+selected;
    native.updateProgress({state:done.has(selected)?"DON":attemptsForTile.some(r=>!r.end)?"RUN":"RDY",
                           str:attemptsForTile.length,err:history.filter(e=>e.state==="killed"||e.state==="failed").length});
    native.elState.textContent=({DON:"已提交",RUN:"计算中",RDY:"待派发"})[native.params.state];
    const listedJob=jobItems.find(item=>item.key===key);
    if(!done.has(selected) && !attemptsForTile.some(r=>!r.end)){
        if(listedJob?.state?.includes("OFF")) native.elState.textContent=listedJob.paused?"已暂停":"已取消";
        else if(listedJob?.state?.includes("ERR")) native.elState.textContent="计算失败";
    }
    native.elStarts.textContent="尝试 "+native.params.str+" 次";
    native.elErrors.textContent="失败 "+native.params.err+" 次";
    native.elName.title="图块编号";
    native.elState.title="当前状态";
    native.elStarts.title="执行尝试";
    native.elErrors.title="失败次数";
    el("nativeTask").replaceChildren(native.element);
    el("history").replaceChildren(...history.map(e=>{
        const state=labels[e.state]||e.state.replace(/^signal-/,"信号退出 ").replace(/^exit-/,"退出码 ");
        const row=create("li"), time=create("time",fmt(e.time_ms));
        time.dateTime=new Date(e.time_ms).toISOString();
        const detail=create("div");
        detail.className="event-info";
        row.dataset.state=e.state;
        if(e.attempt) detail.append(create("small","第 "+e.attempt+" 次"));
        detail.append(create("strong",state));
        if(e.worker) detail.append(create("span",workerStyle(e.worker).label));
        if(e.pid) detail.append(create("code","PID "+e.pid));
        if(e.state==="dispatched"){
            detail.append(create("span","派发序号 "+e.dispatch_sequence));
            if(e.decision) detail.append(create("p",dispatchReason(e.decision)));
        }
        row.append(time,detail);
        return row;
    }));
}

function renderCanvas({width,height,side,cols,rows,total,done,tileState,pick}) {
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
        const source=accountUrl("/api/jobs/"+key+"/tiles/"+selected);
        if(!thumbnail.hidden&&thumbnail.getAttribute("src")!==source) thumbnail.src=source;
        return;
    }
    const grid=el("canvas");grid.style.aspectRatio=width+"/"+height;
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
        b.title="图块 "+t+"，"+state+(appearance?"，"+appearance.label:"");
        b.classList.toggle("running",state==="运行中");
        b.classList.toggle("worker-outline",Boolean(appearance?.badge&&(state==="运行中"||assignment.latest)));
        b.classList.toggle("retry",retry);
        b.classList.toggle("selected",t===selected);
        if(!done.has(t)) b.querySelector("img")?.remove();
        if(done.has(t)&&!b.querySelector("img")){const img=create("img");img.alt="已处理图块 "+t;img.src=accountUrl("/api/jobs/"+key+"/tiles/"+t);b.append(img);}
    }
}
api("me").then(signedIn).catch(()=>{});
setInterval(refresh,800);
setInterval(refreshPresets,1500);
