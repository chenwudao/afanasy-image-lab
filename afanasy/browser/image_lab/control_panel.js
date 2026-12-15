"use strict";
(() => {
    const form=el("resourceForm");
    const isAdmin=()=>user?.role==="admin";
    const sections=[
        ["处理器和执行端",[
            ["cpuMode","CPU 计数方式","默认每个物理核心选一个逻辑 CPU。",{groups:"物理核心组",logical:"逻辑 CPU（含超线程）"}],
            ["cpu","CPU 数量","可按所选计数方式指定数量。",1,4096,"个"],
            ["workers","执行端上限","按实际负载调整并发，空闲执行端可以等待。",1,4096,"个"],
            ["compute","计算进程","常驻进程可处理多次计算。",{isolated:"每次独立启动",resident:"复用常驻进程"}],
            ["scheduler","调度策略","额度内急件优先，策略仅决定同级次序。课堂选严格优先级。",policies],
            ["aging","同级老化阈值","用于老化调度和自适应调度。",1,2147483647,"毫秒"],
            ["maxActive","在途作业上限","计入上传后尚未完成登记的作业。",1,4096,"份"],
            ["ownerActive","每账号在途上限","提交和继续作业都计入。设为 0 时只限制全局总数。",0,4096,"份"]
        ]],
        ["图像处理",[
            ["layout","图片划分","网格均分宽高。固定边长会保留实际边缘尺寸。",{grid:"均匀网格",side:"固定边长"}],
            ["pipeline","输出与提交","按计算和存储的配合方式选择。",{fast:"事件驱动和后台提交",async:"后台批量提交",shared:"共享输出",legacy:"镜像暂存"}],
            ["png","PNG 编码","各档均为无损编码。",{fast:"快速压缩",compact:"紧凑编码",store:"不压缩"}]
        ]],
        ["运行内存与虚拟地址空间",[
            ["memory","运行内存软预算","控制运行时内存占用。接近预算时限制上传或派发。与虚拟磁盘容量无大小关系。",256,1048576,"MiB"],
            ["virtual","虚拟地址空间上限（每进程）","每个 CPU 计算子进程的地址空间上限，包含代码和映射。",128,1048576,"MiB"],
            ["decode","每用户解码预算","限制同一用户并发上传的临时用量。",8,1048576,"MiB"],
            ]],
        ["共享内存池",[
            ["pool","共享原图总上限","使用运行内存，多个进程共用解码后的原图。按需占用，设为 0 时停用。",0,65536,"MiB"],
            ["poolUser","每用户原图缓存","不能超过共享池总量。",0,65536,"MiB"],
            ]],
        ["块缓存",[
            ["cache","块置换策略","每个文件系统句柄独立管理。",{lru:"LRU 最近最少使用",fifo:"FIFO 先进先出",clock:"Clock 时钟"}],
            ["cacheBlocks","每事务缓存块数","每块 4 KiB，设为 0 时不缓存。",0,262144,"块"]
        ]],
        ["持久化磁盘",[
            ["disk","虚拟磁盘容量","新盘默认 1 GiB，自动模式按宿主机可用空间选择容量。已有磁盘保留当前容量，手动调整最高 4 GiB。",4,4096,"MiB"],
            ["uploadQuota","每用户原图配额","按原始上传文件计费，0 表示不限。",0,1048576,"MiB"]
        ]],
        ["GPU 实验",[
            ["backend","计算设备","CUDA 需配套程序和驱动，用于高斯与 Sobel。",{cpu:"CPU",cuda:"CUDA"}],
            ["gpuPool","每进程显存缓冲区","仅 CUDA 常驻模式可用，不含上下文。0 表示停用。",0,1024,"MiB"]
        ]]
    ];
    const labels={cpu:"CPU 核心组",workers:"执行端上限",memory:"运行内存软预算",virtual:"虚拟地址空间",
        disk:"磁盘容量",side:"块边长",cols:"列数",rows:"行数"};
    const status=(text,error=false)=>{
        el("settingsResult").textContent=text;
        el("settingsResult").classList.toggle("warning",error);
    };
    const issues={invalid_policy:"策略格式、条件或范围不合法。",policy_conflict:"使用规则时请将对应的调度或划分设置改为自动。",settings_busy:"正在处理作业或验收任务。请等队列清空，并先处理暂停的作业。",
        settings_pending:"正在应用配置，请稍后再试。",conflicting_mode:"请检查自选参数与优化目标。",
        invalid_grid:"网格尺寸超出限制。",layout_locked:"管理员已固定分块方式。",worker_budget:"执行端数量超过可用内存预算。",
        memory_budget:"解码或共享池预算超过服务预算。",pool_budget:"每用户原图缓存不能超过总量。",
        maintenance_required:"当前实例处于保护模式或未托管，不能从网页调整。",
        cuda_unavailable:"当前未安装完整的 CUDA 组件。",gpu_pool_requires_cuda:"显存池需要同时选择 CUDA 和常驻进程。",
        cuda_address_space:"CUDA 驱动需要较大的虚拟地址空间，请取消手动限制。"};
    let model, fields=[], applying=false, revision=0;
    const presets={
        cpu:[1,2,4,6,8,12,16,24,32,48,64], workers:[1,2,4,8,12,16,24,32,48,64],
        aging:[500,1000,2000,3000,5000,10000,30000,60000],
        memory:[256,384,512,768,1024,1536,2048,4096,8192,16384,32768],
        disk:[4,16,32,64,96,128,256,512,1024,2048,3072,4096]
    };
    function numeric(label,key,min,max,value,unit){
        const box=create("label"), input=create("input");
        box.className="number-field";
        Object.assign(input,{type:"number",id:"opt-"+key,min,max,step:1,value,required:true});
        input.setAttribute("aria-label",label);
        box.append(input,create("span",unit));
        return box;
    }
    function sync(){
        const limit=model.limits||{};
        const mem=el("opt-memory").value;
        const budget=mem==="custom"?el("opt-memoryValue").valueAsNumber:Number(mem)||768;
        const ceilings={
            cpu:el("opt-cpuMode").value==="logical"?limit.logical:limit.cpu,
            workers:Math.max(1,Math.floor((Math.min(budget||768,limit.available??768,limit.ceiling||Infinity)-128)/16)),
            memory:Math.min(limit.ceiling||1048576,limit.available??1048576),
            pool:Math.min(budget||768,limit.available??768,65536),
            poolUser:Math.min(budget||768,limit.available??768,65536)
        };
        const pool=el("opt-pool");
        if(pool.value!=="")ceilings.poolUser=Math.min(ceilings.poolUser,
            pool.value==="custom"?el("opt-poolValue").valueAsNumber:Number(pool.value));
        for(const [name,cap] of Object.entries(ceilings)){
            if(!Number.isFinite(cap))continue;
            const max=Math.min(cap,name==="memory"?1048576:name.startsWith("pool")?65536:4096);
            const select=el("opt-"+name);
            el("opt-"+name+"Value").max=max;
            for(const o of select.options)o.disabled=o.value!==""&&Number(o.value)>max;
            select.setCustomValidity(Number(select.value)>max?"请调整至 "+max+" 以内":"");
            el("cap-"+name).textContent="当前上限 "+max+(name==="memory"||name.startsWith("pool")?" MiB":"");
        }
        const overrides=el("policySource").value.trim()!==""||fields.some(f=>f.control.value!=="");
        const manualMode=el("policySource").value.trim()!==""||fields.some(f=>f.name!=="workers"&&f.control.value!=="");
        el("settingsGoal").disabled=manualMode||applying;
        el("settingsGoal").title=manualMode?"执行端以外的项目选自动后可调整目标":"";
        el("automaticAll").disabled=applying||!overrides;
        for(const {row,control} of fields){
            const value=control.value;
            row.classList.toggle("chosen",value!=="");
            control.disabled=applying;
            for(const input of row.querySelectorAll("input")){
                const k=input.id.slice(4);
                const show=k==="side"?value==="side":["cols","rows"].includes(k)?value==="grid":value==="custom";
                input.parentElement.hidden=!show;
                input.disabled=!show||applying;
            }
        }
        el("saveSettings").disabled=applying||!model.managed;
        el("revertSettings").disabled=applying;
    }
    function renderEffective(actual,chosen){
        facts(el("effectiveSettings"),[
            [chosen.cpuMode==="logical"?"逻辑 CPU":"CPU 核心组",actual.cpu],["执行端上限",actual.workers],
            ["运行内存软预算",actual.memory?actual.memory+" MiB":"未限制"],
            ["虚拟地址空间 / 进程",actual.virtual?actual.virtual+" MiB":"跟随 Linux"],
            ["共享内存池",actual.pool+" MiB"+(chosen.pool==null?" · 自动":"")],["每用户原图缓存",actual.poolUser+" MiB"+(chosen.poolUser==null?" · 自动":"")],
            ["块缓存 / 事务",blockCacheText(actual.cacheBlocks,actual.cache)],
            ["持久化磁盘",diskCapacityText(actual.disk)],
            ["计算设备",actual.backend?.toUpperCase()],["调度策略",policies[actual.scheduler]]
        ]);
    }
    function renderSettings(){
        fields=[];
        el("policyFile").value="";
        el("policySource").value=JSON.stringify(model.settings?.manual?.rules,null,2)||"";
        const chosen=model.settings?.manual||{}, actual=model.effective||{};
        el("settingsGoal").value=model.goal||model.settings?.goal||"balanced";
        el("changeScope").textContent="保存后重启服务。请先完成所有作业。";
        el("saveSettings").textContent="保存并重启";
        renderEffective(actual,chosen);
        const target=el("settingGroups");
        target.replaceChildren();
        for(const [title,items] of sections){
            const section=create("section");
            section.className="setting-card";
            section.append(create("h2",title));
            for(const [k,label,help,range,max,unit] of items){
                const row=create("div"),caption=create("label",label),right=create("div"),control=create("select");
                row.className="preference";
                right.className="field-input";
                control.id="opt-"+k;
                control.title=caption.title=help;
                caption.htmlFor=control.id;
                control.add(new Option("自动",""));
                right.append(control);
                const isNumber=typeof range==="number";
                if(!isNumber){
                    for(const [value,txt] of Object.entries(range)){
                        const option=new Option(txt,value);
                        option.disabled=value==="cuda"&&!model.limits?.cuda;
                        control.add(option);
                    }
                    if(k==="layout"){
                        right.append(numeric("网格列数","cols",1,4096,chosen.cols||2,"列"),
                                     numeric("网格行数","rows",1,4096,chosen.rows||2,"行"),
                                     numeric("块边长","side",1,4096,chosen.side||actual.side||512,"px"));
                    }
                }else{
                    const ceiling=max;
                    if(["cpu","workers","memory","pool","poolUser"].includes(k)){
                        const hint=create("small");hint.id="cap-"+k;caption.append(hint);
                    }
                    const value=chosen[k]??actual[k]??range;
                    const values=new Set([range,chosen[k],actual[k],...(presets[k]||[1,2,4,8,16,32,64,128,256,512,768,1024,2048,4096,8192])]);
                    for(const v of [...values].filter(v=>Number.isInteger(v)&&v>=range&&v<=ceiling).sort((a,b)=>a-b)){
                        const text=v===0?(["ownerActive","uploadQuota"].includes(k)?"不限":"停用"):k==="disk"?diskCapacityText(v):k==="cacheBlocks"?v+" 块 · "+blockCacheText(v):v+" "+unit;
                        control.add(new Option(text,String(v)));
                    }
                    control.add(new Option("自定义数量…","custom"));
                    right.append(numeric(label+"数值",k+"Value",range,ceiling,Math.min(ceiling,Math.max(range,value)),unit));
                }
                control.value=String(chosen[k]??"");
                if(control.selectedIndex<0)control.value="";
                row.append(caption,right);window.addSettingHelp?.(row,caption,help);section.append(row);
                fields.push({name:k,row,control,isNumber});
            }
            target.append(section);
        }
        sync();
    }
    async function settings(){
        const generation=++revision;
        el("quotaOptions").setAttribute("aria-pressed","false");
        el("quotaPanel").hidden=true;
        el("settingsTabs").hidden=!isAdmin();
        el("myAccount").setAttribute("aria-pressed","true");
        el("serverOptions").setAttribute("aria-pressed","false");
        el("accountPane").hidden=false;
        el("systemPane").hidden=true;
        el("profileStatus").textContent="";
        el("inviteCode").textContent="";
        const profile=await api("settings/me");
        if(generation!==revision)return;
        showAccount(profile);
    }
    function showAccount(profile){
        el("profileForm").elements.display_name.value=profile.display_name;
        el("accountName").textContent=profile.name;
        updateIdentity(profile);
    }
    el("myAccount").onclick=()=>settings().catch(message);
    el("quotaOptions").onclick=()=>{
        if(!isAdmin())return;
        revision++;
        el("myAccount").setAttribute("aria-pressed","false");
        el("serverOptions").setAttribute("aria-pressed","false");
        el("quotaOptions").setAttribute("aria-pressed","true");
        el("accountPane").hidden=el("systemPane").hidden=true;
        el("quotaPanel").hidden=false;
        window.loadQuotas();
    };
    let resizing=false, resizeTimer;
    window.configureWorkers=async delta=>{
        if(delta===null){
            setView("settings");
            return showServerOptions();
        }
        if(!isAdmin()||resizing)return;
        const output=el("resizeStatus");
        clearTimeout(resizeTimer);
        resizing=true;
        try{
            const current=await api("settings/system");
            if(current.resizing){output.textContent="执行端数量正在调整";return;}
            const previous=current.effective.workers;
            let workers=previous+delta;
            if(delta===0){
                const value=prompt("执行端数量",String(previous));
                if(value===null)return;
                workers=Number(value);
            }
            if(!Number.isInteger(workers)||workers<1){output.textContent="至少保留一个执行端，请输入正整数。";return;}
            if(workers===previous)return;
            output.textContent=workers>previous?"正在启动执行端…":"正在等待执行端完成当前图块…";
            const {token}=await post("workers/resize",{workers,previous});
            for(let i=0;i<90;i++){
                await new Promise(resolve=>setTimeout(resolve,500));
                const result=await api("settings/system");
                if(result.resizing)continue;
                if(result.resize?.token!==token)throw Error("配置已更新，请核对执行端数量。");
                if(result.resize.error)throw Object.assign(Error("执行端调整失败"),{reason:result.resize.error});
                output.textContent="已调整为 "+workers+" 个执行端";
                resizeTimer=setTimeout(()=>{output.textContent="";},5000);
                if(document.body.dataset.view==="settings"&&!el("systemPane").hidden){
                    model=result;
                    const select=el("opt-workers");
                    select.value=String(workers);
                    if(select.selectedIndex<0){
                        select.value="custom";
                        el("opt-workersValue").value=workers;
                    }
                    sync();
                    renderEffective(result.effective,result.settings?.manual||{});
                }
                await refreshMemory();
                await refresh();
                return;
            }
            output.textContent="调整仍在进行，请稍后查看执行端数量。";
        }catch(error){
            output.textContent=({workers_pending:"正在调整执行端，请稍后重试。",workers_changed:"执行端数量已改变，请重试。",
                last_worker:"至少保留一个在线且可接单的执行端。",worker_launch:"新执行端未能上线，请检查服务记录。",
                worker_offline:"执行端正在重新连接，请稍后重试。",settings_busy:"系统正忙，请稍后重试。"
            })[error.reason]||issues[error.reason]||error.message;
        }finally{resizing=false;}
    };
    el("serverOptions").onclick=()=>showServerOptions();
    async function showServerOptions(){
        if(!isAdmin()||applying)return;
        const generation=++revision;
        try{
            const result=await api("settings/system");
            if(generation!==revision||document.body.dataset.view!=="settings")return;
            model=result;
            el("accountPane").hidden=true;
            el("systemPane").hidden=false;
            el("myAccount").setAttribute("aria-pressed","false");
            el("serverOptions").setAttribute("aria-pressed","true");
            el("quotaOptions").setAttribute("aria-pressed","false");
            el("quotaPanel").hidden=true;
            renderSettings();
            status(model.pending?"等待重启":model.last?.ok===false?"磁盘迁移失败，已保留原配置。":"",model.last?.ok===false);
        }catch(error){message(error);}
    };
    el("profileForm").onsubmit=async e=>{
        e.preventDefault();
        try{
            const saved=await post("settings/me", {display_name:e.target.elements.display_name.value});
            showAccount(saved);
            el("profileStatus").textContent="显示名称已保存";
        }catch(error){el("profileStatus").textContent=error.message;}
    };
    el("policyExample").onclick=()=>{
        el("policySource").value=JSON.stringify({
            schedule:[{minCPU:4,minWorkers:4,use:"adaptive"},{use:"priority"}],
            tiles:[{minPeers:1,use:"auto"},{minPixels:2000000,use:[2,2]},{use:"auto"}]
        },null,2);
        sync();status("示例已填入，保存后生效");
    };
    el("policyFile").onchange=async e=>{
        const file=e.target.files[0];
        if(!file)return;
        try{
            if(file.size>8192)throw Error();
            const source=await file.text();
            JSON.parse(source);
            el("policySource").value=source;
            sync();status("已导入，保存时由服务端校验");
        }catch{status("导入失败，请选择 8 KiB 以内的 JSON 文件",true);}
    };
    form.oninput=()=>{if(model)sync();};
    form.onchange=()=>{if(model){sync();status("有未保存的修改");}};
    el("revertSettings").onclick=()=>{renderSettings();status("");};
    el("automaticAll").onclick=()=>{
        el("policySource").value=el("policyFile").value="";
        for(const f of fields) f.control.value="";
        sync();status("已恢复自动，保存后生效");
    };
    form.onsubmit=async e=>{
        e.preventDefault();
        if(!isAdmin()||!model||applying)return;
        const manual={};
        for(const f of fields){
            const value=f.control.value;
            if(!value)continue;
            manual[f.name]=value==="custom"?el("opt-"+f.name+"Value").valueAsNumber:f.isNumber?Number(value):value;
            if(f.name==="layout") for(const k of ["side","cols","rows"]){
                if(!el("opt-"+k).disabled)manual[k]=el("opt-"+k).valueAsNumber;
            }
        }
        const source=el("policySource").value.trim();
        if(source){
            try{manual.rules=JSON.parse(source);}
            catch{status("请检查策略 JSON 格式",true);return;}
        }
        const body=Object.keys(manual).some(k=>k!=="workers")?{mode:"manual",manual}:{mode:"auto",manual,goal:el("settingsGoal").value};
        applying=true;sync();
        try{
            const path="settings/system";
            await post(path,body);
            status("正在重新启动服务，当前页面会自动重新连接。");
            for(let i=0;i<60;i++){
                await new Promise(resolve=>setTimeout(resolve,1000));
                try{
                    const updated=await api(path);
                    if(updated.pending||!updated.last)continue;
                    model=updated;renderSettings();
                    status(updated.last.ok?"新配置已生效。":"磁盘迁移失败，已保留原配置。",!updated.last.ok);
                    return;
                }catch(err){if(err.status===401)break;}
            }
            status("未能确认服务恢复，请检查启动日志并刷新页面。",true);
        }catch(err){
            const k=err.reason?.replace(/^invalid_/,"");
            status(issues[err.reason]||(labels[k]?labels[k]+"超出可用范围。":err.message),true);
        }finally{applying=false;sync();}
    };

    const size=b=>b>=1048576?(b/1048576).toFixed(2)+" MiB":b>=1024?(b/1024).toFixed(1)+" KiB":b+" B";
    const palette=["#116b59","#387cab","#a477c4","#bc7220","#538483","#b75860","#707c89","#e1e8e8"];
    let volume,focusOwner=null;
    function bar(container,items){
        const total=items.reduce((n,i)=>n+i.bytes,0);
        container.replaceChildren();
        container.setAttribute("aria-label",items.map(i=>i.name+" "+size(i.bytes)).join("，"));
        if(!total)return;
        items.forEach(item=>{
            if(!item.bytes)return;
            const piece=create("span");
            piece.style.width=100*item.bytes/total+"%";
            piece.style.backgroundColor=item.color;
            piece.title=item.name+" "+size(item.bytes);
            container.append(piece);
        });
    }
    const personalInput=el("personalInput"), treeStatus=el("treeStatus");
    const fileErrors={
        folder_not_empty:"请先删除目录内的文件。",
        file_name:"文件名请控制在 58 个 UTF-8 字节以内，不能包含路径或特殊符号。",
        file_size:"请选择非空且不超过 8 MiB 的文件。",file_exists:"已有同名文件，请改名后再添加。",
        file_full:"可用数据块或 inode 不足，已保留作业所需空间。",
        file_integrity:"文件校验失败，操作已停止。请联系管理员检查备份。",
        file_unreadable:"文件读取失败，操作已停止。请联系管理员检查磁盘。"
    };
    let fileBusy=false, uploadTarget;
    const ownerSelect=el("fileOwner");
    async function fileAction(action,file,owner,folder=""){
        if(fileBusy)return;
        const removing=["remove","rmdir","photoRemove","jobDelete","albumRemove"].includes(action);
        const target=(owner??"公共图片库")+" / "+file.name;
        if(removing&&!confirm("永久删除"+(action==="jobDelete"?"整份作业及其全部文件":"")+"「"+target+"」？此操作无法撤销。"))return;
        fileBusy=true;
        ownerSelect.disabled=true;
        el("treeActions").inert=true;
        treeStatus.classList.remove("warning");
        treeStatus.textContent="正在处理「"+target+"」…";
        try{
            const query=(owner==null?"?public=1":"?owner="+encodeURIComponent(owner))+(folder?"&folder="+encodeURIComponent(folder):"");
            const url="files/"+file.id+"/"+action+query;
            if(action==="download"){
                const r=await fetch(accountUrl("/api/"+url));
                if(!r.ok)throw Object.assign(new Error("下载失败"),{status:r.status,reason:(await r.json().catch(()=>null))?.error});
                const link=create("a");
                link.href=URL.createObjectURL(await r.blob());
                link.download=file.name;link.click();
                setTimeout(()=>URL.revokeObjectURL(link.href),30000);
                treeStatus.textContent=file.name+" 校验通过，已开始下载。";
            }else if(action==="verify"){
                const result=await post(url,{});
                treeStatus.textContent=file.name+" 校验通过 · SHA-256 "+result.sha256;
            }else{
                if(action==="add"){
                    if(!file.size||file.size>8*1024*1024)throw new Error(fileErrors.file_size);
                    const form=new FormData();form.append("file",file);
                    await post("files"+query,form);
                }else if(action==="mkdir"||action==="albumCreate"){
                    const form=new FormData();form.append("name",file.name);
                    await post((action==="mkdir"?"folders":"gallery/folders")+query,form);
                }else if(action==="albumRemove"){
                    await post("gallery/folders/"+file.id+"/remove"+query,{});
                }else if(action==="rmdir"){
                    await post("folders/"+file.id+"/remove"+query,{});
                }else if(action==="photoAdd"){
                    const form=new FormData();form.append("image",file);
                    if(owner==null&&!confirm("上传到公共图片库？所有账户都能查看和使用。")){
                        treeStatus.textContent="";return;
                    }
                    await post((owner==null?"gallery/public":"gallery")+query,form);
                }else if(action==="photoRemove"){
                    await post("gallery/"+file.id+"/remove"+query,{});
                }else if(action==="jobDelete"){
                    await post("jobs/"+file.id+"/delete",{});
                }else await post(url,{});
                treeStatus.textContent=(removing?"已删除 ":"已保存 ")+target;
                try{await storage(action==="jobDelete"||owner==null?volume.file_owner:owner);}catch{treeStatus.textContent+="。列表刷新失败，请刷新用量。";}
            }
        }catch(err){
            treeStatus.classList.add("warning");
            treeStatus.textContent=fileErrors[err.reason]||(err.status===404?"文件或账号已不存在，请刷新用量。":
                action==="jobDelete"&&err.status===409?"作业仍在运行或已暂停，无法删除。":err.message);
        }finally{
            fileBusy=false;ownerSelect.disabled=false;
            el("treeActions").inert=false;
        }
    }
    function pickFile(owner,folder,action){
        uploadTarget={owner,folder,action};
        personalInput.accept=action==="photoAdd"?"image/png,image/jpeg":"";
        personalInput.click();
    }
    ownerSelect.onchange=()=>{
        treeStatus.textContent="";
        storage(ownerSelect.value).catch(err=>{ownerSelect.value=volume.file_owner;message(err);});
    };
    personalInput.onchange=()=>{
        const file=personalInput.files[0];personalInput.value="";
        const {owner,folder,action}=uploadTarget;
        if(file)fileAction(action,file,owner,folder);
    };
    function drawDisk({disk,owners,jobs=[],block_size:bs,job_count:jobCount=jobs.length},strip,legend,numbers,personalBytes=0,photoBytes=0){
        const jobOwners=owners.filter(o=>o.count);
        const items=jobOwners.slice(0,5).map((o,i)=>({name:o.owner+" · 作业",bytes:o.blocks*bs,color:palette[i]}));
        if(jobOwners.length>5)items.push({name:"其他作业",bytes:jobOwners.slice(5).reduce((a,o)=>a+o.blocks*bs,0),color:palette[5]});
        items.push({name:"个人文件",bytes:disk?disk.personal*bs:personalBytes,color:"#745aa1"});
        if(!disk&&photoBytes)items.push({name:"我的图片库",bytes:photoBytes,color:"#167880"});
        if(disk)items.push({name:"图片库",bytes:(disk.library||0)*bs,color:"#167880"},
                           {name:"系统及其他",bytes:(disk.system+disk.other-(disk.library||0)-disk.personal)*bs,color:palette[6]},
                           {name:"空闲",bytes:disk.free*bs,color:palette[7]});
        bar(strip,items);
        legend.replaceChildren(...items.map(i=>{
            const entry=create("span",i.name+" "+size(i.bytes));
            entry.style.setProperty("--key",i.color);return entry;
        }));
        facts(numbers,disk?[
            ["镜像版本","v"+disk.version],["检查点",disk.generation],["已用 inode",disk.used_inodes+" / "+disk.inodes],
            ["已分配数据块",(disk.blocks-disk.free-disk.system).toLocaleString()],["用户数",owners.length],["作业数",jobCount]
        ]:[["作业数",jobs.length],["已完成",jobs.filter(x=>x.finished).length],["数据块大小",size(bs)]]);
    }
    let mountedDisk=null;
    function showMountedDisk(){
        const other=isAdmin()&&volume?.disk&&mountedDisk?.disk?mountedDisk:null;
        el("mountedOverview").hidden=el("mountedNumbers").hidden=!other;
        const primary=el("diskNumbers");
        primary.querySelector(".volume-name")?.remove();
        if(!other)return;
        const {name,free,capacity}=other;
        uiHeading(el("mountedLabel"),"只读磁盘",name);
        el("mountedStat").textContent="剩余 "+size(free)+"，总容量 "+diskCapacityText(capacity/1048576);
        drawDisk(other,el("mountedBar"),el("mountedLegend"),el("mountedNumbers"));
        for(const [list,label] of [[primary,"disk.img"],[el("mountedNumbers"),name]]){
            const tag=create("div");
            tag.className="volume-name";
            tag.append(create("dt","磁盘"),create("dd",label));
            list.prepend(tag);
        }
    }
    window.updateMountedDisk=disk=>{
        mountedDisk=disk;
        showMountedDisk();
    };
    function drawStorage(){
        const {owners,jobs,disk,block_size:bs}=volume;
        el("fileOwnerLabel").hidden=!disk||volume.readOnly;
        el("storageCompatibility").hidden=!volume.readOnly;
        ownerSelect.replaceChildren(...volume.accounts.map(name=>new Option(name,name)));
        ownerSelect.value=volume.file_owner;
        window.drawFolders(volume,(action,owner,file,folder)=>{
            if(action==="add"||action==="photoAdd")return pickFile(owner,folder,action);
            if(action==="mkdir"||action==="albumCreate"){
                const name=prompt(action==="mkdir"?"在 "+owner+" 的个人文件中新建目录":
                    "在"+(owner==null?"公共图片库":owner+" 的图片库")+"中新建文件夹");
                if(!name)return;
                file={name};
            }
            fileAction(action,file,owner);
        });
        const personalBytes=volume.personal.reduce((s,f)=>s+f.blocks*bs,0);
        const photoBytes=(volume.library?.items||[]).filter(i=>i.private).reduce((s,f)=>s+f.blocks*bs,0);
        const total=jobs.reduce((s,j)=>s+j.blocks*bs,0);
        uiHeading(el("volumeLabel"),disk?"持久化磁盘":"我的文件",disk?"disk.img":null);
        el("diskStat").textContent=disk?"剩余 "+size(disk.free*bs)+"，总容量 "+diskCapacityText(disk.blocks*bs/1048576):"已分配 "+size(total+personalBytes+photoBytes);
        if(disk?.recommendation>disk?.blocks/256){
            const suggest=create("button","建议扩至 "+diskCapacityText(disk.recommendation));
            suggest.onclick=async()=>{
                try{await post("capacity",{action:"recommend"});await window.refreshCapacity();window.scrollTo(0,0);}
                catch(e){message("请检查已有的扩容申请。");}
            };
            el("diskStat").append(" ",suggest);
        }
        drawDisk(volume,el("usageBar"),el("diskLegend"),el("diskNumbers"),personalBytes,photoBytes);
        showMountedDisk();
        el("ownerPanel").hidden=!disk;
        el("storagePanel").classList.toggle("personal-files",!disk);
        const list=el("storageOwners");
        list.replaceChildren();
        const userBlocks=owners.reduce((sum,o)=>sum+o.blocks+(o.file_blocks||0),0);
        for(const row of [{owner:null,blocks:userBlocks,count:jobs.length},...owners]){
            const button=create("button");
            button.setAttribute("aria-pressed",String(focusOwner===row.owner));
            button.append(create("strong",row.owner||"全部用户"),create("span",size((row.blocks+(row.file_blocks||0))*bs)),
                          create("small",row.count+" 份作业"));
            button.onclick=()=>{focusOwner=row.owner;drawStorage();};
            list.append(button);
        }
        drawFiles();
    }
    function drawFiles(){
        if(!volume)return;
        const search=el("storageSearch").value.trim().toLowerCase();
        const jobs=volume.jobs.filter(j=>(!focusOwner||(j.owner||"未归属")===focusOwner)&&
            [j.filename,j.key,j.owner].some(x=>x?.toLowerCase().includes(search)));
        const list=el("storageJobs");
        el("storageCount").textContent=jobs.length?"共 "+jobs.length+" 份作业 · 按占用空间降序":"没有匹配的作业";
        list.replaceChildren();
        const categories={original:"上传文件",source:"解码原图",tiles:"正式图块",result:"PNG 成品",temporary:"暂存",metadata:"作业信息"};
        for(const job of jobs){
            const details=create("details"),title=create("summary"),name=create("span");
            details.dataset.job=job.key;
            name.append(create("strong",job.filename&&job.filename!==job.key?job.filename:"未命名作业"),create("small",
                (volume.disk?(job.owner||"未归属")+"，":"")+"已提交 "+job.committed+" 块，"+(job.finished?"已生成成品":"尚无成品")));
            title.append(name,create("strong",size(job.blocks*volume.block_size)));
            details.append(title);
            details.ontoggle=()=>{
                if(!details.open||details.children.length>1)return;
                const header=create("p",job.files.length+" 个文件 · "+size(job.size));
                header.className="muted";
                const entries=Object.entries(categories).filter(([k])=>job.sizes[k]);
                const strip=create("div");strip.className="file-bar";
                bar(strip,entries.map(([k,label],i)=>({name:label,bytes:job.sizes[k],color:palette[i]})));
                const values=create("div");values.className="file-legend";
                entries.forEach(([k,label],i)=>{
                    const value=create("span",label+" "+size(job.sizes[k]));
                    value.style.setProperty("--key",palette[i]);values.append(value);
                });
                const box=create("div"),table=create("table"),heading=table.createTHead().insertRow();
                box.className="file-list";
                for(const col of ["文件名","内容大小","占用块数",...(volume.disk?["首块"]:[])])heading.append(create("th",col));
                const body=table.createTBody();
                for(const f of [...job.files].sort((a,b)=>a.name.localeCompare(b.name,"zh-CN",{numeric:true}))){
                    const row=body.insertRow();
                    for(const v of [f.name,size(f.size),f.blocks,...(volume.disk?[f.first??"—"]:[])])row.insertCell().textContent=v;
                }
                box.append(table);details.append(header,strip,values,box);
            };
            list.append(details);
        }
    }
    let storageVersion=0;
    let polling=false,lastInventory="";
    async function storage(owner=volume?.file_owner,background=false){
        if(!background)window.refreshVault?.();
        const version=++storageVersion;
        const [result,library]=await Promise.all([api("storage"+(owner?"?owner="+encodeURIComponent(owner):"")),
            user.role==="admin"?null:api("gallery").catch(()=>null)]);
        if(version!==storageVersion||document.body.dataset.view!=="storage")return;
        if(!Array.isArray(result?.owners)||!Array.isArray(result.jobs))
            throw new Error("磁盘快照不完整，请刷新用量。");
        el("liveTree").textContent="实时同步 · "+new Date().toLocaleTimeString("zh-CN");
        const inventory=JSON.stringify([result,library]);
        if(background&&(fileBusy||inventory===lastInventory))return;
        lastInventory=inventory;
        const expanded=new Set([...el("storageJobs").querySelectorAll("details[open]")].map(d=>d.dataset.job));
        // Static assets can update while an older Web process still serves the inventory.
        const complete=["accounts","personal","directories","roots"].every(k=>Array.isArray(result[k]))
            &&result.accounts.includes(result.file_owner)&&result.file_owner===(owner||user.name);
        volume={...result,library:Array.isArray(library?.items)?library:null,readOnly:!complete,
            accounts:complete?result.accounts:[user.name],file_owner:complete?result.file_owner:user.name,
            personal:Array.isArray(result.personal)?result.personal:[],
            directories:Array.isArray(result.directories)?result.directories:[],
            roots:Array.isArray(result.roots)?result.roots:[],
            disk:result.disk?{library:0,personal:0,...result.disk}:null};
        if(!result.owners.some(x=>x.owner===focusOwner))focusOwner=null;
        drawStorage();
        for(const d of el("storageJobs").querySelectorAll("details"))if(expanded.has(d.dataset.job))d.open=true;
    }
    setInterval(async()=>{
        if(polling||fileBusy||document.hidden||document.body.dataset.view!=="storage"||!volume)return;
        polling=true;
        try{await storage(volume.file_owner,true);}
        catch{el("liveTree").textContent="同步中断 · 正在重试";}
        finally{polling=false;}
    },4000);
    el("settingsNav").onclick=()=>setView("settings");
    el("storageNav").onclick=()=>setView("storage");
    el("storageSearch").oninput=drawFiles;
    el("reloadStorage").onclick=()=>storage().catch(message);
    window.openControlPanel=view=>(view==="settings"?settings():storage()).catch(message);
})();
