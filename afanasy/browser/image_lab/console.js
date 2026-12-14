"use strict";
const el = id => document.getElementById(id);
const create = (tag, text) => Object.assign(document.createElement(tag), {textContent:text || ""});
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
function uiIcon(host,kind){
    const paths={
        workbench:"M3 4h18v16H3z M3 16l5-5 4 4 3-3 6 6 M15 8h1",
        gallery:"M7 3h14v14H7z M3 7v14h14 M7 14l5-5 3 3 2-2 4 4",
        archive:"M4 7h16v14H4z M3 3h18v4H3z M9 11h6",
        report:"M9 3h6v4H9z M9 5H5v16h14V5h-4 M8 14l3 3 5-6",
        storage:"M3 7a9 4 0 1 0 18 0a9 4 0 1 0-18 0 M3 7v10a9 4 0 0 0 18 0V7 M3 12a9 4 0 0 0 18 0",
        settings:"M3 7h4m4 0h10 M7 5h4v4H7z M3 17h10m4 0h4 M13 15h4v4h-4z",
        templates:"M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
        records:"M9 6h12M9 12h12M9 18h12M3 6h1M3 12h1M3 18h1",
        cases:"M3 11a9 9 0 1 1 2 7 M3 5v6h6 M10 8l6 4-6 4z",
        workload:"M8 4a4 4 0 1 0 0 8a4 4 0 1 0 0-8M2 21v-2a6 5 0 0 1 12 0v2 M16 5a4 4 0 0 1 0 7 M17 15q5 1 5 6",
        fault:"M12 3 2 20h20z M12 9v4m0 3v.5",
        stats:"M3 3v18h18M8 16v-5m5 5V5m5 11V9",
        goal:"M12 3a9 9 0 1 0 9 9 M12 8a4 4 0 1 0 4 4 M12 12l9-9m-4 0h4v4"
    };
    if(!host||!paths[kind])return;
    const ns="http://www.w3.org/2000/svg";
    const svg=document.createElementNS(ns,"svg"),path=document.createElementNS(ns,"path");
    svg.setAttribute("class","ui-icon");
    svg.setAttribute("aria-hidden","true");
    svg.setAttribute("viewBox","0 0 24 24");
    path.setAttribute("d",paths[kind]);svg.append(path);host.prepend(svg);
}
for(const nav of document.querySelectorAll("#viewNav button"))uiIcon(nav,nav.id.replace(/Nav$/,""));

let user, key, cursor = 0, events = [], selected = 0, job, busy = false, version = 0, listSignature;
let scrollToJob=false;
let jobRunFilter, jobView="workbench";
function scopedJobs() {
    if(jobView==="trace") return jobItems.filter(item=>item.run_id===jobRunFilter);
    return jobItems.filter(item=>!item.run_id && (jobView==="archive" || item.in_workbench));
}
let jobItems = [], queueOffset = 0, queueSignature, lastQueueQuery;
let related = new Map();
let focusAttempt = false, lastJobDetail = 0, completedAt = 0, timelineRevision = 0, cachedTimeline;
let workerSnapshot = null;
let lastTermination;
const pendingStops = new Set();
const labels = {saving:"写入镜像","source-shared":"读取共享原图","source-inode":"从镜像读取原图",queued:"进入队列",dispatched:"派发", started:"开始", killed:"已终止", failed:"失败", requeued:"重新入队，等待自动重试",
                "cuda-fallback":"CUDA 不可用，转 CPU 计算","cuda-computed":"CUDA 计算完成", committed:"提交完成", recovered:"已恢复提交", commit_failed:"提交失败"};
const fmt = ms => new Date(ms).toLocaleTimeString("zh-CN", {hour12:false, fractionalSecondDigits:3,hour:"2-digit",minute:"2-digit",second:"2-digit"});
function jobEventTime(ms,origin,caption,state){
    return timeButton(ms,origin,caption,null,state);
}
function timeButton(ms,origin,caption,label,state){
    const button=create("button");
    button.type="button";button.className="time-point";
    const date=new Date(ms);
    const exact=date.toLocaleDateString("zh-CN",{year:"numeric",month:"2-digit",day:"2-digit"})+" "+fmt(ms);
    const delta=Number.isFinite(origin)?((ms-origin)/1000).toFixed(3)+" 秒":null;
    const time=create("time",label||delta||fmt(ms));
    time.dateTime=date.toISOString();
    button.append(time);
    button.title=[caption,state||label,state&&delta?"距作业开始 "+delta:null,exact].filter(Boolean).join("\n");
    button.setAttribute("aria-haspopup","dialog");
    button.onclick=()=>{
        uiHeading(el("timeHeading"),caption,state);
        facts(el("timeValues"),[[state?"距作业开始":"相对时间",delta],["本地时间",exact],["时区",Intl.DateTimeFormat().resolvedOptions().timeZone]]);
        el("timeDetail").showModal();
    };
    return button;
}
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
const accountMenu=el("accountMenu"), identityButton=el("identity"), switchButton=el("switchAccount");
function disclosure(button,open){
    button.setAttribute("aria-expanded",String(open));
    el(button.getAttribute("aria-controls")).hidden=!open;
}
function closeAccountMenu(restore=false){
    disclosure(switchButton,false);
    disclosure(identityButton,false);
    if(restore)identityButton.focus();
}
identityButton.onclick=()=>{
    if(el("accountOptions").hidden)disclosure(identityButton,true);
    else closeAccountMenu();
};
switchButton.onclick=()=>disclosure(switchButton,el("switchOptions").hidden);
accountMenu.onkeydown=event=>{
    if(event.key==="Escape"){
        if(el("switchOptions").hidden)closeAccountMenu(true);
        else {disclosure(switchButton,false);switchButton.focus();}
    }
};
for(const type of ["click","focusin"])document.addEventListener(type,event=>{
    if(!el("accountOptions").hidden&&!accountMenu.contains(event.target))closeAccountMenu();
});
function openAccount(popup){
    const slot=crypto.randomUUID().replaceAll("-","");
    const width=Math.min(screen.availWidth,Math.max(720,Math.floor(screen.availWidth/2)));
    const features=popup?"noopener,popup,width="+width+",height="+Math.max(600,screen.availHeight-100)+",left="+(screen.availWidth-width):"noopener";
    closeAccountMenu(true);
    window.open("/?window="+slot,"_blank",features);
}
el("newWindow").onclick=()=>openAccount(true);
el("newTab").onclick=()=>openAccount(false);
const switchDialog=el("switchDialog"), switchForm=el("switchForm");
el("switchHere").onclick=()=>{
    closeAccountMenu(true);
    switchDialog.showModal();
};
switchDialog.onclose=()=>{
    switchForm.reset();
    el("switchError").textContent="";
};
switchDialog.oncancel=e=>{if(switchForm.querySelector("button").disabled)e.preventDefault();};
switchForm.onsubmit=async event=>{
    event.preventDefault();
    const submit=switchForm.querySelector("button"), close=switchDialog.querySelector("[data-close]");
    submit.disabled=close.disabled=true;
    el("switchError").textContent="";
    try{
        await post("login",Object.fromEntries(new FormData(switchForm)));
        location.reload();
    }catch(error){
        el("switchError").textContent=error.status===401?"用户名或密码不正确，请重试。":error.message;
        submit.disabled=close.disabled=false;
    }
};
async function api(path, options={}) {
    const r = await fetch(accountUrl("/api/"+path), options);
    if (!r.ok) {
        const error=new Error(({400:"输入或图片格式无效",401:"请登录或检查账号密码",403:"权限不足",404:"作业或图块不可用",409:"当前尝试已结束或结果尚未完成",413:"图片超过上传大小限制",429:"急件名额已满。可申请提额，或等急件结束后再提交。"})[r.status] || "服务暂时不可用");
        const problem=await r.json().catch(()=>null);
        if(problem?.error==="library_full")error.message="图片库剩余空间不足，请释放空间或申请扩容。";
        if(problem?.error==="library_write")error.message="图片未保存，请检查虚拟磁盘状态。";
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
        if(problem?.error==="upload_quota") error.message="账号存储额度不足，请清理个人文件、图片库或已完成的作业。";
        error.status=r.status;
        error.reason=problem?.error;
        throw error;
    }
    return r.json();
}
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
function updateIdentity(info){
    const role=info.role==="admin"?"管理员":"普通用户";
    const name=info.display_name||info.name;
    el("identityName").textContent=name;
    identityButton.title=info.name+"（"+role+"）";
    identityButton.setAttribute("aria-label",name+"，"+role+"，账户菜单");
    const avatar=el("avatar");
    avatar.replaceChildren(identityButton.querySelector("svg").cloneNode(true));
    avatar.title=role;
    avatar.setAttribute("role","img");
    avatar.setAttribute("aria-label",role);
}
function signedIn(info) {
    el("registration").hidden=true; el("initialSetup").hidden=true; el("invitePanel").hidden=info.role!=="admin";
    user=info; el("login").hidden=true; el("console").hidden=false; accountMenu.hidden=false;
    updateIdentity(info);
    window.applyPreferences?.(info.name);
    el("jobsTitle").textContent="当前作业";
    el("viewNav").hidden=false;
    el("reportNav").hidden=info.role!=="admin";
    el("memoryPanel").hidden=info.role!=="admin";refreshMemory();

    document.body.dataset.role=info.role;
    window.refreshQuota?.();
    el("listHint").textContent="新提交的作业会自动加入。移出只影响自己的列表，作业记录、文件和运行状态都会保留。";
    refresh();
}
async function refreshSetup() {
    const {pending,demo}=await api("setup");
    if(demo){
        el("experience").hidden=false;
        const range=(prefix,n)=>prefix+"1"+(n>1?" – "+prefix+n:"");
        facts(el("demoCredentials"),[["默认管理员",range("manager",demo.managers)],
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
el("guideButton").onclick=el("helpLogin").onclick=()=>{
    if(user)closeAccountMenu(true);
    for(const doc of guide.querySelectorAll("details"))doc.open=false;
    guide.showModal();
    guide.scrollTop=0;
};
for(const doc of el("guideDocs").querySelectorAll("details")){
    const title=doc.querySelector("summary").textContent;
    const download=create("button","下载文档（Markdown）");
    download.type="button";
    download.onclick=()=>{
        const paragraphs=Array.from(doc.querySelectorAll("article > *"),node=>
            (node.tagName==="H4"?"## ":"")+node.textContent);
        const file=new Blob([["# "+title,...paragraphs].join("\n\n")],{type:"text/markdown;charset=utf-8"});
        const link=create("a");
        link.href=URL.createObjectURL(file);
        link.download="ImageNexus-"+title+".md";
        link.click();
        setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    };
    doc.append(download);
    doc.ontoggle=()=>{
        if(doc.open)doc.scrollIntoView({block:"start"});
    };
}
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
        output.textContent=({last_admin:"请先添加另一位管理员。",account_has_jobs:"请先处理并删除自己的作业。",account_has_photos:"请先清空个人文件和图片库中的我的图片。"})[error.reason]||
            (error.status===403?(id==="forgot"?"用户名或恢复码无效。":"当前密码不正确。"):error.message);
    }finally{submitting=false;el("accountSubmit").disabled=false;}
};
const accountMessage=sessionStorage.getItem("accountMessage");
if(accountMessage){
    sessionStorage.removeItem("accountMessage");
    el("notice").textContent=accountMessage;
    el("notice").dataset.kind="success";
}
el("logout").onclick=async()=>{closeAccountMenu(true);try{await post("logout",{});location.reload();}catch(e){message(e);}};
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
    const button=el("submitJob");
    if (button.disabled) return;
    button.disabled=true;
    const data=new FormData(uploadForm);
    const library=window.gallerySelection||[];
    const files=library.length?library:data.getAll("image");
    for(const id of ["sourceLibrary","sourceLocal","selectedLibrary","pickImages"])el(id).disabled=true;
    const confirmed=new Set(), duplicates=new Map();
    const viewer=user.name;
    let next=0, failure;
    const submit=async(index)=>{
        const file=files[index];
        const digest=library.length?new TextEncoder().encode(file.id):await crypto.subtle.digest("SHA-256",await file.arrayBuffer());
        const pending=JSON.stringify(["image-upload",viewer,file.name,data.get("operation"),
            data.get("priority"),Array.from(new Uint8Array(digest))]);
        // Identical files share the retry key. Serialize them, even in a parallel batch.
        const previous=duplicates.get(pending)||Promise.resolve();
        const task=previous.then(async()=>{
            if(failure || user?.name!==viewer)throw Error("提交已中止");
            const id=sessionStorage.getItem(pending)||crypto.randomUUID();
            sessionStorage.setItem(pending,id);
            const body=new FormData();
            for(const [k,v] of data)if(k!=="image")body.set(k,v);
            if(library.length)body.set("library_id",file.id);
            else body.set("image",file);
            body.set("request_id",id);
            const result=await post("jobs",body);
            sessionStorage.removeItem(pending);
            confirmed.add(index);
            if(user?.name!==viewer)return;
            if(confirmed.size===1){
                if(document.body.dataset.view!=="workbench")setView("workbench");
                if(!jobItems.some(item=>item.in_workbench&&item.execution))choose(result.key,0,true);
            }
        });
        duplicates.set(pending,task);
        return task;
    };
    const lane=async()=>{
        while(!failure && next<files.length){
            try{await submit(next++);}
            catch(error){failure??=error;}
        }
    };
    uploadForm.elements.image.disabled=true;
    try {
        await Promise.all(Array.from({length:Math.min(files.length,4)},lane));
        if(user?.name!==viewer)return;
        if(data.get("priority")==="high")window.refreshQuota?.();
        refresh();
        if(failure)throw failure;
        uploadForm.reset();
        el("notice").textContent="";
    } catch(err) {
        const accepted=confirmed.size;
        if(accepted && library.length){
            window.chooseLibrary(library.filter((file,i)=>!confirmed.has(i)));
        }else if(accepted){
            const remaining=new DataTransfer();
            files.forEach((file,i)=>{if(!confirmed.has(i))remaining.items.add(file);});
            uploadForm.elements.image.files=remaining.files;
            uploadForm.elements.image.dispatchEvent(new Event("change"));
        }
        const detail=err.status===503 || err instanceof TypeError
            ? "尚未收到提交确认。用相同图片和设置再次提交，可继续原作业。" : err.message;
        message(new Error((accepted ? "已提交 "+accepted+" 张。":"")+detail));
    } finally {
        for(const id of ["sourceLibrary","sourceLocal","selectedLibrary","pickImages"])el(id).disabled=false;
        uploadForm.elements.image.disabled=!!window.gallerySelection?.length;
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
const renameDialog=el("renameDialog"), renameForm=el("renameForm");
el("renameJob").onclick=()=>{
    const item=jobItems.find(j=>j.key===key);
    if(!item)return;
    renameForm.dataset.key=item.key;
    renameForm.elements.title.value=item.filename;
    uiHeading(el("renameTitle"),"重命名作业",item.owner,"#"+item.id);
    el("renameError").textContent="";
    renameDialog.showModal();
    renameForm.elements.title.select();
};
renameForm.onsubmit=async event=>{
    event.preventDefault();
    const id=renameForm.dataset.key, button=renameForm.querySelector("button");
    button.disabled=true;
    try{
        const result=await post("jobs/"+id+"/rename",{name:renameForm.elements.title.value});
        if(job?.key===id){
            job.filename=result.filename;
            el("title").textContent=result.filename;
        }
        renameDialog.close();
        await refresh();
    }catch(error){
        el("renameError").textContent=error.reason==="job_name"?"请填写有效名称，不能包含斜杠或换行。":error.message;
    }finally{button.disabled=false;}
};
el("addFromArchive").onclick=()=>setView("archive");
function membershipButton(button,item){
    button.hidden=!item || item.run_id!=null || typeof item.in_workbench!=="boolean";
    if(button.hidden)return;
    const remove=item.in_workbench;
    button.textContent=remove?"移出当前作业":"加入当前作业";
    button.title=remove?"仅移出自己的列表，保留作业记录、文件和运行状态":"在图像处理中显示这份作业，不会重新计算";
    button.onclick=async()=>{
        button.disabled=true;
        try{
            await post("jobs/"+item.key+(remove?"/unpin":"/pin"),{});
            version++;
            if(remove && key===item.key && jobView==="workbench")choose(null);
            await refresh();
        }catch(error){message(error);}
        finally{button.disabled=false;}
    };
}
el("ownJobAction").onclick=async()=>{
    const id=key, button=el("ownJobAction"), action=button.dataset.action;
    const item=jobItems.find(j=>j.key===id);
    if(!item)return;
    if(!confirm(action==="delete"?"永久删除 "+item.owner+" 的作业「"+item.filename+"」、原图和成品？":"取消这份作业并停止后续计算？")) return;
    button.disabled=true;
    try {
        await post("jobs/"+id+"/"+action,{});
        if(action==="delete"){
            if(key===id)choose(null);
        }
        await refresh();
    } catch(err){message(err);}
    finally{button.disabled=false;}
};
window.startRecoveryDemo=async({currentTarget:button})=>{
    button.disabled=true;
    try {
        const result=await post("jobs/demo",{});
        el("notice").textContent="";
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
    el("resumeFollow").hidden=true;
    window.endHistory?.();
    el("toolsToggle").setAttribute("aria-expanded","false");
    el("workbenchAction").hidden=el("renameJob").hidden=el("manageJob").hidden=el("pauseJob").hidden=el("ownJobAction").hidden=el("jobLifecycle").hidden=true;
    if(!id)el("empty").hidden=false;
    key=id;version++;cursor=0;events=[];selected=tile;job=null;listSignature=null;related=new Map();
    focusAttempt=focus;lastJobDetail=0;completedAt=0;cachedTimeline=null;
    workerSnapshot=null;
    el("equalTiles").checked=false;
    const preset=Boolean(jobItems.find(item=>item.key===id)?.run_id);
    el("queueScopeLabel").hidden=!preset;
    el("queueScope").value=preset?"test":"regular";
    el("queueFilter").value="";
    queueOffset=0;
    queueSignature=null;
    lastQueueQuery=null;
    scrollToJob=scroll;
    el("jobDetails").hidden=el("workspace").hidden=true;el("canvas").replaceChildren();refresh();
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
    const target="图块 "+selected;
    let result="已发送终止请求，等待执行端确认";
    if (commit) result=(next?"PID "+next.pid+" 已接手，":"")+"完成提交";
    else if (next) result="PID "+next.pid+" 已接手，等待提交";
    else if (queued) result="已重新入队，等待下一次派发";
    else if (exit) result="尝试已结束，等待调度结果";
    const status=target+"　"+result+(job.complete?"。整图已完成。":"");
    if (el("terminateStatus").textContent!==status) el("terminateStatus").textContent=status;
    const steps=[
        [start,"开始计算"], [exit,exit?.state.startsWith("signal-")?"信号 "+exit.state.slice(7)+" 退出":"执行失败"],
        [queued,"重新入队"], [dispatch,"重新派发"+(dispatch?.worker?"至"+workerStyle(dispatch.worker).label:"")],
        [next,"新 PID 接手"], [commit,"持久化提交"],
    ].filter(([event])=>event);
    el("recoverySteps").replaceChildren(...steps.map(([event,label])=>{
        const item=create("li");
        item.append(jobEventTime(event.time_ms,events[0]?.time_ms,"故障恢复",label),create("span",label));
        if(event.pid) item.append(create("code","PID "+event.pid));
        return item;
    }));

}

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
        if(owner) metadata.append(Object.assign(create("small",owner),{title:owner}));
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
    const empty=!result.total;
    el("queuePanel").hidden=empty && (el("queueScopeLabel").hidden || jobView==="trace");
    if(el("queuePanel").hidden) el("queueDetails").open=false;
    queueOffset=result.offset;
    const signature=JSON.stringify(result);
    if (queueSignature===signature) return;
    queueSignature=signature;
    const scope=result.scope==="test"?"本轮":"全局";
    const policyName=policies[result.policy];
    el("policyControl").hidden=result.scope==="test";
    el("currentPolicy").textContent=policies[result.policy]||result.policy;
    const threshold=["aging","adaptive"].includes(result.policy) ? " 提级阈值 "+result.aging_ms+" ms。" : "";
    el("policyHint").textContent=result.scope==="test"?"":(policyHints[result.policy]||"")+threshold;
    const wait=result.normal_wait;
    el("queueWait").hidden=!wait?.count;
    if(wait?.count) {
        el("queueWait").textContent="普通块最长等待 "+(wait.oldest_ms/1000).toFixed(1)+" 秒，"+wait.over+" / "+wait.count+" 块达到 "+(result.aging_ms/1000)+" 秒。";
        el("queueWait").classList.toggle("warning",wait.over>0);
    }
    el("queueCount").textContent=scope+"待派发 "+result.total+" 块"+(result.high?" · 急件 "+result.high+" 块":"");
    el("queueSummary").textContent="";
    if (policyName && result.scope==="test") el("queueSummary").prepend(create("strong",policyName));
    if (result.policy==="weighted" && result.total)
        el("queueSummary").append(create("span","按优先级派发，同级先进先出"));
    el("queueRows").hidden=empty;
    const filter=el("queueFilter"), previous=filter.value;
    filter.replaceChildren(new Option("全部作业",""),...result.groups.map(
        group=>new Option(group.filename+"（"+group.count+" 块）",group.key)));
    if (result.groups.some(group=>group.key===previous)) filter.value=previous;
    if (["sjf","fair","aging","adaptive"].includes(result.policy) && result.total) el("queueSummary").append(create("span","按入队时间排列"));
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
    const report=view==="report";
    version++;
    const changedScope=["archive","trace","workbench"].includes(view) && view!==jobView;
    document.body.dataset.view=view;
    if(!report) window.stopReplay?.();
    if(!changedScope && job?.complete && !el("eventPlayback").hidden)el("eventEnd").click();
    if(changedScope) {
        jobView=view;
        const trace=view==="trace", archive=view==="archive";
        el("workspaceTitle").textContent=trace?"自测作业":archive?"作业记录":"图像处理";
        el("jobsTitle").textContent=trace?"本轮作业":archive?"作业记录":"当前作业";
        el("listHint").textContent=trace?"仅显示本次自测":archive?"包括已结束和已暂停的作业":"新提交的作业会自动加入。移出只影响自己的列表，作业记录、文件和运行状态都会保留。";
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
    el("historyRail").hidden=true;
    el("memoryPanel").hidden=view!=="workbench"||user?.role!=="admin";
    if(!el("memoryPanel").hidden)refreshMemory();
    el("workbenchNav").setAttribute("aria-current",view==="workbench"?"page":"false");
    el("reportNav").setAttribute("aria-current",report||view==="trace"?"page":"false");
    if (view==="settings"||view==="storage") {
        el(view+"Title").focus({preventScroll:true});
        window.openControlPanel(view);

    } else if (report) {
        el("reportHeading").focus({preventScroll:true});
        window.openLab();
    } else {
        el(view==="trace"?"reportNav":view+"Nav").focus({preventScroll:true});
    }
    window.scrollTo(0,0);
}
el("workbenchNav").onclick=()=>setView("workbench");
el("archiveNav").onclick=()=>setView("archive");
el("reportNav").onclick=()=>setView("report");
el("manageJob").onclick=()=>manageSelectedJob(jobItems.find(item=>item.key===key),el("manageJob"));
el("manageShortcut").onclick=()=>focusMonitor(key);
el("pickImages").onclick=()=>{
    el("toolsToggle").setAttribute("aria-expanded","true");
    window.chooseLibrary([]);
    uploadForm.elements.image.click();
};
el("queueScope").onchange=()=>{
    el("queueFilter").value="";queueOffset=0;queueSignature=null;refresh();
};
el("queueFilter").onchange=()=>{queueOffset=0;queueSignature=null;refresh();};
el("queuePrev").onclick=()=>{queueOffset=Math.max(0,queueOffset-16);refresh();};
el("queueNext").onclick=()=>{queueOffset+=16;refresh();};
el("timelineScope").onchange=()=>{if (job) {render();refresh();}};
el("timelineRange").onchange=()=>{if (job) render();};
el("equalTiles").onchange=()=>{if(job)render();};

// A submission may sit in the queue for a long time. Track actual attempts,
// never infer execution order from job IDs, filenames or queue positions.
let followedAttempt="",followScope="",startWatermark=0;
el("resumeFollow").onclick=()=>{
    el("resumeFollow").hidden=true;
    followedAttempt="";
    refresh();
};
function followExecution(jobs){
    const scope=jobView==="trace"?jobRunFilter:jobView;
    if(scope!==followScope){
        followScope=scope;followedAttempt="";startWatermark=0;
    }
    if(jobView==="archive"||window.isReplaying?.()||!el("resumeFollow").hidden||el("jobThumbs").open)return false;
    const candidates=jobs.filter(j=>jobView==="trace"?j.run_id===scope&&j.run_status==="running":!j.run_id && j.in_workbench);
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
    if(key!==target.key){
        const snapshot=workerSnapshot;
        choose(target.key,target.tile);
        workerSnapshot=snapshot;
    }else selected=target.tile;
    return true;
}
async function refresh() {
    if (!user || busy || (document.body.dataset.view==="report") || ["settings","storage","memory"].includes(document.body.dataset.view)) return;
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
        const jobPath=jobView==="trace"?"jobs?follow="+encodeURIComponent(jobRunFilter):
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
        if(ready) {lastQueueQuery=queueQuery;renderQueue(ready);}
        const previouslyPinned=jobItems.find(j=>j.key===key)?.in_workbench;
        jobItems=jobs;
        if(user.role==="admin" && typeof renderDispatch==="function")renderDispatch(jobs);
        const moved=!inReport && followExecution(jobs);
        if(moved)at=version;
        const regular=scopedJobs();
        if(key && (!jobs.some(j=>j.key===key) ||
            (jobView==="workbench" && previouslyPinned && !regular.some(j=>j.key===key)))){
            choose(null);
        }
        el("jobCount").textContent=regular.length;
        el("activeCount").textContent=regular.filter(item=>item.state?.includes("RUN") && !item.state.includes("OFF")).length;
        el("completeCount").textContent=regular.filter(item=>item.state?.includes("DON")).length;
        renderJobs();
        if(el("jobThumbs").open)window.updateThumbs();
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
        membershipButton(el("workbenchAction"),listed);
        const action=el("ownJobAction");
        const managed=user.role==="admin";
        const terminal=/\b(DON|ERR|OFF)\b/.test(listed?.state||"");
        const paused=listed?.paused && !listed.state.includes("DON");
        const finished=terminal&&!paused;
        const editable=jobView==="archive" && listed && listed.run_id==null && finished &&
            !listed.state.includes("RUN") && (listed.owner===user.name || (managed&&listed.state.includes("DON")));
        el("renameJob").hidden=!editable;
        action.hidden=finished?!editable:(!listed||listed.run_id!=null||listed.owner!==user.name||managed);
        if(listed&&job?.key===listed.key&&job.filename!==listed.filename){
            job.filename=listed.filename;
            el("title").textContent=listed.filename;
        }
        el("jobLifecycle").hidden=!paused && !listed?.state?.includes("OFF");
        el("jobLifecycle").textContent=paused
            ? (listed.state.includes("RUN")?"暂停中，等待在途块保存":"已暂停，进度已保留")
            : "已取消，保留已提交块";
        const pause=el("pauseJob");
        pause.hidden=managed || typeof refreshMemory!=="function" || !listed || listed.run_id!=null || (action.hidden && user.role!=="admin") || (terminal&&!paused);
        pause.dataset.action=paused?"resume":"pause";
        pause.textContent=paused?"恢复作业":"暂停作业";
        el("manageJob").hidden=!managed || !listed || listed.run_id!=null ||
            finished;
        action.dataset.action=terminal&&!paused?"delete":"cancel";
        action.textContent=terminal&&!paused?"删除作业":"取消作业";
        const retired=listed?.run_status;
        const archived=Boolean(retired && retired!=="running");
        const frozen=Boolean(job && (job.run_id ? archived&&job.runStatus===retired
            : job.complete&&job.recovery_check!=="deferred"&&Date.now()-completedAt>2500));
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
            || job.committed.length!==item.committed.length || job.complete!==item.complete || job.recovery_check!==item.recovery_check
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
        el("jobDetails").hidden=el("workspace").hidden=false;el("empty").hidden=true;
        if(changed||workersChanged||moved)render();
        if(moved){
            const labels=el("runLabels"), hit=labels.querySelector(".selected");
            if(hit)labels.scrollLeft+=hit.getBoundingClientRect().left-labels.getBoundingClientRect().left-
                (labels.clientWidth-hit.offsetWidth)/2;
        }
        window.prepareHistory?.(job,events);
        if(scrollToJob){
            if (document.body.dataset.view!=="report") el("workspace").scrollIntoView({block:"start"});
            scrollToJob=false;
        }
    } catch(e){
        if(at===version){
            if (workerSnapshot!==null) {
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
    const layout=showLayoutDecision(job,events,cols,rows,op,playback);
    facts(el("summary"),[["用户",job.owner||"测试集群"],["作业","#"+(job.id??job.key.slice(0,8))],["原图",width+" × "+height+" px"],["处理方式",op],
        ["优先级",job.priority==="high"?"高":"普通"],
        ["分块",layout],
        ["优化目标",route?.goal?({eco:"节省资源",balanced:"平衡",performance:"性能优先"})[route.goal]:null],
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
    const verdict=job.recovery_check;
    el("download").hidden=!job.complete||verdict==="failed"||verdict==="deferred";
    el("download").href=accountUrl("/api/jobs/"+key+"/download");
    const check=el("recoveryCheck");
    check.hidden=!job.complete||!verdict;
    check.dataset.state=verdict||"";
    check.textContent=({passed:"故障恢复完成 · 成品与原图复算结果一致",
        deferred:"故障恢复后等待可用内存，系统将自动重试校验。",
        failed:"故障恢复后成品校验未通过，已暂停下载。请重新提交或联系管理员。"}[verdict]||"");
    const pick=(id,tile)=>{if(id===key){selected=tile;render();}else{choose(id,tile);}};
    const test=Boolean(job.run_id);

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
    showTermination(tileEvents);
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
    const listedJob=jobItems.find(item=>item.key===key);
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
            if(e.decision) detail.append(window.helpNote("派发依据",dispatchReason(e.decision)));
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
