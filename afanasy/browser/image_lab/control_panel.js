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
        settings_pending:"正在应用配置，请稍后再试。",conflicting_mode:"请在手动模式下至少启用一项参数。",
        invalid_grid:"网格尺寸超出限制。",layout_locked:"管理员已固定分块方式。",worker_budget:"执行端数量超过可用内存预算。",
        memory_budget:"解码或共享池预算超过服务预算。",pool_budget:"每用户原图池不能超过总量。",
        maintenance_required:"当前实例处于保护模式或未托管，不能从网页调整。",
        cuda_unavailable:"当前未安装完整的 CUDA 组件。",gpu_pool_requires_cuda:"显存池需要同时选择 CUDA 和常驻进程。",
        cuda_address_space:"CUDA 驱动需要较大的虚拟地址空间，请取消手动限制。"};
    let model, fields=[], applying=false;
    function number(name,label,min,max,value,unit){
        const box=create("label"), input=create("input");
        box.className="number-field";
        Object.assign(input,{type:"number",id:"opt-"+name,min,max,step:1,value,required:true});
        input.setAttribute("aria-label",label);
        box.append(input,create("span",unit));
        return box;
    }
    function sync(){
        const manual=form.elements.mode.value==="manual";
        el("settingsGoal").disabled=manual||!isAdmin()||applying;
        el("resourceExplanation").textContent=isAdmin()
            ?(manual?"手动配置时不使用优化目标。勾选要手动管理的项目，其余参数自动分配。":"自动选择分块、每份作业的并发数和计算进程。磁盘保留原容量。")
            :"只影响你之后提交的作业。其他用户和服务器的资源配置保持不变。";
        for(const f of fields){
            const on=manual&&f.toggle.checked&&!f.locked;
            f.toggle.disabled=!manual||f.locked||applying;
            f.row.classList.toggle("chosen",on);
            f.control.disabled=!on||applying;
            if(f.name==="layout"){
                for(const k of ["side","cols","rows"]){
                    const visible=k==="side"?f.control.value==="side":f.control.value==="grid";
                    el("opt-"+k).parentElement.hidden=!visible;
                    el("opt-"+k).disabled=!on||!visible||applying;
                }
            }
        }
        el("saveSettings").disabled=applying||(manual&&!fields.some(f=>f.toggle.checked&&!f.locked))||(isAdmin()&&!model.managed);
        el("revertSettings").disabled=applying;
        for(const radio of form.querySelectorAll('input[name="mode"]')) radio.disabled=applying;
    }
    function renderSettings(){
        fields=[];
        const global=isAdmin(), state=model.settings||{mode:model.mode,manual:{}}, actual=model.effective||{};
        form.elements.mode.value=state.mode;
        el("settingsScope").textContent=global?"管理员配置，对整个服务生效":"个人偏好";
        el("settingsGoalRow").hidden=!global;
        el("settingsGoal").value=model.goal||state.goal||"balanced";
        el("autoCopy").textContent=global?"按设备资源、作业大小和负载分配":"使用管理员设置和系统推荐值";
        el("changeScope").textContent=global?"保存后本实例会短暂重启。请等所有作业结束后再应用。调整磁盘需要额外的宿主存储空间。":"并发上限不能超过服务器允许值。网格最多 128 块，管理员固定分块时优先使用全局设置。";
        el("saveSettings").textContent=global?"保存并重启服务":"保存个人设置";
        facts(el("effectiveSettings"),global?[
            ["配置方式",model.mode==="auto"?"自动":"手动"],["CPU 核心组",actual.cpu],["执行端上限",actual.workers],
            ["内存软预算",actual.memory?actual.memory+" MiB":"未限制"],["服务组硬上限",actual.hard_memory?actual.hard_memory+" MiB":"由宿主设置"],["进程地址空间",actual.virtual?actual.virtual+" MiB":"跟随 Linux"],
            ["虚拟磁盘",actual.disk+" MiB"],["共享原图",actual.pool+" MiB"],["块缓存",actual.cache?.toUpperCase()],
            ["计算设备",actual.backend?.toUpperCase()],["调度策略",policies[actual.scheduler]]
        ]:[["服务器上限",model.workers],["个人上限",state.manual.workers||"自动"],["分块方式",model.fixed_layout?"管理员指定":state.manual.layout==="grid"?state.manual.cols+" × "+state.manual.rows:state.manual.layout==="side"?state.manual.side+" px":"自动"]]);
        const target=el("settingGroups");
        target.replaceChildren();
        for(const [title,items] of sections){
            const choices=items.filter(([k])=>global||["layout","workers"].includes(k));
            if(!choices.length)continue;
            const section=create("section");
            section.className="setting-card";
            section.append(create("h2",title));
            for(const [k,label,help,range,max,unit] of choices){
                const row=create("div"),toggle=create("input"),caption=create("label"),content=create("div"),right=create("div");
                row.className="preference";
                toggle.type="checkbox";
                toggle.id="enable-"+k;
                toggle.setAttribute("aria-label","手动设置"+label);
                toggle.checked=k in state.manual;
                const locked=k==="layout"&&model.fixed_layout;
                caption.append(toggle,create("strong",label));
                content.append(caption,create("small",locked?"由管理员固定":k==="memory"&&model.limits?.ceiling?"同步限制服务组内存，最高 "+model.limits.ceiling+" MiB。":help));
                right.className="field-input";
                const v=state.manual[k]??actual[k];
                let control;
                if(typeof range==="object"){
                    control=create("select");
                    control.id="opt-"+k; control.setAttribute("aria-label",label);
                    for(const [value,txt] of Object.entries(range)){
                        const option=new Option(txt,value);
                        option.disabled=value==="cuda"&&!model.limits?.cuda;
                        control.add(option);
                    }
                    if(v in range)control.value=v;
                    right.append(control);
                    if(k==="layout"){
                        right.append(number("cols","网格列数",1,global?4096:128,state.manual.cols||2,"列"),
                                     number("rows","网格行数",1,global?4096:128,state.manual.rows||2,"行"),
                                     number("side","块边长",1,4096,state.manual.side||actual.side||512,"px"));
                    }
                }else{
                    const ceiling=k==="cpu"?model.limits?.cpu:k==="workers"&&!global?model.workers:k==="memory"&&model.limits?.ceiling?model.limits.ceiling:max;
                    const val=k==="virtual"&&!v?512:v??(k==="workers"?model.workers:range);
                    const field=number(k,label,range,ceiling||max,val,unit);
                    control=field.querySelector("input");right.append(field);
                }
                row.append(content,right);
                section.append(row);
                fields.push({name:k,row,toggle,control,locked});
            }
            target.append(section);
        }
        sync();
    }
    async function settings(){
        const role=isAdmin()?"system":"me";
        const result=await api("settings/"+role);
        if(document.body.dataset.view!=="settings")return;
        model=result;
        renderSettings();
        status(model.pending?"等待服务应用设置":model.last?.ok===false?"上一次磁盘迁移未通过校验，已保留原配置。":"",model.last?.ok===false);
    }
    form.onchange=()=>{if(model){sync();status("有未保存的修改");}};
    el("revertSettings").onclick=()=>{renderSettings();status("");};
    form.onsubmit=async e=>{
        e.preventDefault();
        if(!model||applying)return;
        const body={mode:form.elements.mode.value,manual:{}};
        if(body.mode==="auto"){
            if(isAdmin())body.goal=el("settingsGoal").value;
        }else for(const f of fields){
            if(f.control.disabled)continue;
            body.manual[f.name]=f.control.type==="number"?f.control.valueAsNumber:f.control.value;
            if(f.name==="layout")for(const k of ["side","cols","rows"]){
                if(!el("opt-"+k).disabled)body.manual[k]=el("opt-"+k).valueAsNumber;
            }
        }
        applying=true;sync();
        try{
            const path="settings/"+(isAdmin()?"system":"me");
            await post(path,body);
            if(!isAdmin()){
                await settings();status("已保存，下次提交时生效。");return;
            }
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
        const total=jobs.reduce((s,j)=>s+j.blocks*bs,0);
        el("volumeLabel").textContent=disk?"disk.img":"我的文件";
        el("diskStat").textContent=disk?"剩余 "+size(disk.free*bs)+"，总容量 "+size(disk.blocks*bs):"已分配 "+size(total);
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
