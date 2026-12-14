"use strict";
(() => {
    const form=el("resourceForm");
    const isAdmin=()=>user?.role==="admin";
    const sections=[
        ["处理器和执行端",[
            ["cpu","CPU 核心组","每个核心组选一个逻辑 CPU。",1,4096,"组"],
            ["workers","Worker 上限","按实际负载调整并发，空闲执行端可以等待。",1,4096,"个"],
            ["compute","计算进程","常驻进程可处理多次计算。",{isolated:"每次独立启动",resident:"复用常驻进程"}],
            ["scheduler","调度策略","课堂演示建议使用严格优先级。",policies],
            ["aging","等待提级阈值","用于老化调度和自适应调度。",1,2147483647,"毫秒"],
            ["maxActive","在途作业上限","计入上传后尚未完成登记的作业。",1,4096,"份"],
            ["ownerActive","每账号在途上限","提交和继续作业都计入。设为 0 时只限制全局总数。",0,4096,"份"]
        ]],
        ["图像处理",[
            ["layout","图片划分","网格均分宽高。固定边长会保留实际边缘尺寸。",{grid:"均匀网格",side:"固定边长"}],
            ["pipeline","输出与提交","按计算和存储的配合方式选择。",{fast:"事件驱动和后台提交",async:"后台批量提交",shared:"共享输出",legacy:"镜像暂存"}],
            ["png","PNG 编码","各档均为无损编码。",{fast:"快速压缩",compact:"紧凑编码",store:"不压缩"}]
        ]],
        ["内存与缓存",[
            ["memory","物理内存软预算","按服务 PSS 控制上传和派发。硬上限由 Linux 设置。",256,1048576,"MiB"],
            ["virtual","虚拟地址空间","每个 CPU 计算子进程的地址空间上限，包含代码和映射。",128,1048576,"MiB"],
            ["decode","每用户解码预算","限制同一用户并发上传的临时用量。",8,1048576,"MiB"],
            ["pool","共享原图池","只读缓存，设为 0 时停用。",0,65536,"MiB"],
            ["poolUser","每用户原图池","不能超过共享池总量。",0,65536,"MiB"],
            ["cache","镜像缓存置换","每个文件系统句柄独立管理。",{lru:"LRU 最近最少使用",fifo:"FIFO 先进先出",clock:"Clock 时钟"}],
            ["cacheBlocks","镜像缓存容量","每块 4 KiB，设为 0 时不缓存。",0,262144,"块"]
        ]],
        ["虚拟磁盘",[
            ["disk","disk.img 容量","变更前保留原镜像。若新容量不足会保留原配置。",4,1024,"MiB"],
            ["uploadQuota","每用户原图配额","按原始上传文件计费，0 表示不限。",0,1048576,"MiB"]
        ]],
        ["GPU 实验",[
            ["backend","计算设备","CUDA 需配套程序和驱动，用于高斯与 Sobel。",{cpu:"CPU",cuda:"CUDA"}],
            ["gpuPool","每进程显存缓冲区","仅 CUDA 常驻模式可用，不含上下文。0 表示停用。",0,1024,"MiB"]
        ]]
    ];
    const labels={cpu:"CPU 核心组",workers:"Worker 上限",memory:"物理内存软预算",virtual:"虚拟地址空间",
        disk:"磁盘容量",side:"块边长",cols:"列数",rows:"行数"};
    const status=(text,error=false)=>{
        el("settingsResult").textContent=text;
        el("settingsResult").classList.toggle("warning",error);
    };
    const issues={settings_busy:"正在处理作业或验收任务。请等队列清空，并先处理暂停的作业。",
        settings_pending:"正在应用配置，请稍后再试。",conflicting_mode:"请检查自选参数与优化目标。",
        invalid_grid:"网格尺寸超出限制。",layout_locked:"管理员已固定分块方式。",worker_budget:"执行端数量超过可用内存预算。",
        memory_budget:"解码或共享池预算超过服务预算。",pool_budget:"每用户原图池不能超过总量。",
        maintenance_required:"当前实例处于保护模式或未托管，不能从网页调整。",
        cuda_unavailable:"当前未安装完整的 CUDA 组件。",gpu_pool_requires_cuda:"显存池需要同时选择 CUDA 和常驻进程。",
        cuda_address_space:"CUDA 驱动需要较大的虚拟地址空间，请取消手动限制。"};
    let model, fields=[], applying=false, revision=0;
    const presets={
        cpu:[1,2,4,6,8,12,16,24,32,48,64], workers:[1,2,4,8,12,16,24,32,48,64],
        aging:[500,1000,2000,3000,5000,10000,30000,60000],
        memory:[256,384,512,768,1024,1536,2048,4096,8192,16384,32768],
        disk:[4,16,32,64,96,128,256,512,1024]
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
        const overrides=fields.some(f=>f.control.value!=="");
        el("settingsGoal").disabled=overrides||applying;
        el("settingsGoal").title=overrides?"所有项目选自动后可调整目标":"";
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
    function renderSettings(){
        fields=[];
        const chosen=model.settings?.manual||{}, actual=model.effective||{};
        el("settingsGoal").value=model.goal||model.settings?.goal||"balanced";
        el("changeScope").textContent="保存后重启服务。请先完成所有作业。";
        el("saveSettings").textContent="保存并重启";
        facts(el("effectiveSettings"),[
            ["CPU 核心组",actual.cpu],["执行端上限",actual.workers],
            ["内存软预算",actual.memory?actual.memory+" MiB":"未限制"],
            ["进程地址空间",actual.virtual?actual.virtual+" MiB":"跟随 Linux"],
            ["虚拟磁盘",actual.disk+" MiB"],["共享原图",actual.pool+" MiB"],["块缓存",actual.cache?.toUpperCase()],
            ["计算设备",actual.backend?.toUpperCase()],["调度策略",policies[actual.scheduler]]
        ]);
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
                    const ceiling=(k==="cpu"?model.limits?.cpu:k==="memory"?model.limits?.ceiling:max)||max;
                    const value=chosen[k]??actual[k]??range;
                    const values=new Set([range,chosen[k],actual[k],...(presets[k]||[1,2,4,8,16,32,64,128,256,512,768,1024,2048,4096,8192])]);
                    for(const v of [...values].filter(v=>Number.isInteger(v)&&v>=range&&v<=ceiling).sort((a,b)=>a-b)){
                        const text=v===0?(["ownerActive","uploadQuota"].includes(k)?"不限":"停用"):v+" "+unit;
                        control.add(new Option(text,String(v)));
                    }
                    control.add(new Option("其他数值…","custom"));
                    right.append(numeric(label+"数值",k+"Value",range,ceiling,Math.min(ceiling,Math.max(range,value)),unit));
                }
                control.value=String(chosen[k]??"");
                if(control.selectedIndex<0)control.value="";
                row.append(caption,right);section.append(row);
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
        el("accountRole").textContent=profile.role==="admin"?"管理员":"普通用户";
        el("avatar").textContent=Array.from(profile.display_name)[0].toUpperCase();
        el("identity").firstChild.textContent=profile.display_name;
        el("identity").firstChild.title=profile.name;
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
    el("serverOptions").onclick=async()=>{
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
    form.onchange=()=>{if(model){sync();status("有未保存的修改");}};
    el("revertSettings").onclick=()=>{renderSettings();status("");};
    el("automaticAll").onclick=()=>{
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
        const body=Object.keys(manual).length?{mode:"manual",manual}:{mode:"auto",goal:el("settingsGoal").value};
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
    function drawStorage(){
        const {owners,jobs,disk,block_size:bs}=volume;
        window.drawFolders(volume);
        const total=jobs.reduce((s,j)=>s+j.blocks*bs,0);
        el("volumeLabel").textContent=disk?"disk.img":"我的文件";
        el("diskStat").textContent=disk?"剩余 "+size(disk.free*bs)+"，总容量 "+size(disk.blocks*bs):"已分配 "+size(total);
        if(disk?.recommendation>disk?.blocks/256){
            const suggest=create("button","建议扩至 "+disk.recommendation+" MiB");
            suggest.onclick=async()=>{
                try{await post("capacity",{action:"recommend"});await window.refreshCapacity();window.scrollTo(0,0);}
                catch(e){message("请检查已有的扩容申请。");}
            };
            el("diskStat").append(" ",suggest);
        }
        const items=owners.slice(0,5).map((o,i)=>({name:o.owner,bytes:o.blocks*bs,color:palette[i]}));
        if(owners.length>5)items.push({name:"其他用户",bytes:owners.slice(5).reduce((a,o)=>a+o.blocks*bs,0),color:palette[5]});
        if(disk)items.push({name:"系统及其他",bytes:(disk.system+disk.other)*bs,color:palette[6]},
                           {name:"空闲",bytes:disk.free*bs,color:palette[7]});
        bar(el("usageBar"),items);
        el("diskLegend").replaceChildren(...items.map(i=>{
            const entry=create("span",i.name+" "+size(i.bytes));
            entry.style.setProperty("--key",i.color);return entry;
        }));
        facts(el("diskNumbers"),disk?[
            ["镜像版本","v"+disk.version],["检查点",disk.generation],["已用 inode",disk.used_inodes+" / "+disk.inodes],
            ["已分配数据块",(disk.blocks-disk.free-disk.system).toLocaleString()],["用户数",owners.length],["作业数",jobs.length]
        ]:[["作业数",jobs.length],["已完成",jobs.filter(x=>x.finished).length],["数据块大小",size(bs)]]);
        el("ownerPanel").hidden=!disk;
        el("storagePanel").classList.toggle("personal-files",!disk);
        const list=el("storageOwners");
        list.replaceChildren();
        for(const row of [{owner:null,blocks:total/bs,count:jobs.length},...owners]){
            const button=create("button");
            button.setAttribute("aria-pressed",String(focusOwner===row.owner));
            button.append(create("strong",row.owner||"全部用户"),create("span",size(row.blocks*bs)),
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
        el("storageCount").textContent=jobs.length?"共 "+jobs.length+" 份作业，按分配空间从大到小排列。展开查看文件。":"没有匹配的作业";
        list.replaceChildren();
        const categories={original:"上传文件",source:"解码原图",tiles:"正式图块",result:"PNG 成品",temporary:"暂存",metadata:"作业信息"};
        for(const job of jobs){
            const details=create("details"),title=create("summary"),name=create("span");
            name.append(create("strong",job.filename||job.key),create("small",
                (volume.disk?(job.owner||"未归属")+"，":"")+"已提交 "+job.committed+" 块，"+(job.finished?"已生成成品":"尚无成品")));
            title.append(name,create("strong",size(job.blocks*volume.block_size)));
            details.append(title);
            details.ontoggle=()=>{
                if(!details.open||details.children.length>1)return;
                const header=create("p","作业 "+job.key+(job.inode?"，目录 inode "+job.inode:""));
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
                for(const col of ["文件名","内容大小","占用块数",...(volume.disk?["inode","首块"]:[])])heading.append(create("th",col));
                const body=table.createTBody();
                for(const f of [...job.files].sort((a,b)=>a.name.localeCompare(b.name,"zh-CN",{numeric:true}))){
                    const row=body.insertRow();
                    for(const v of [f.name,size(f.size),f.blocks,...(volume.disk?[f.inode,f.first??"—"]:[])])row.insertCell().textContent=v;
                }
                box.append(table);details.append(header,strip,values,box);
            };
            list.append(details);
        }
    }
    async function storage(){
        const result=await api("storage");
        if(document.body.dataset.view!=="storage")return;
        volume=result;
        if(!result.owners.some(x=>x.owner===focusOwner))focusOwner=null;
        drawStorage();
    }
    el("settingsNav").onclick=()=>setView("settings");
    el("storageNav").onclick=()=>setView("storage");
    el("storageSearch").oninput=drawFiles;
    el("reloadStorage").onclick=()=>storage().catch(message);
    window.openControlPanel=view=>(view==="settings"?settings():storage()).catch(message);
})();
