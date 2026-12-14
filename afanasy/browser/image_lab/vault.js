"use strict";
(()=>{
    const labels={manual:"手动备份",auto:"自动备份",safety:"回滚前保护"};
    const errors={settings_busy:"系统仍有作业、暂停任务或维护操作，请在空闲时重试。",
        backup_space:"剩余空间不足，已保留主盘工作空间。",backup_mismatch:"作业目录或主盘容量已变化，已阻止覆盖。请使用完整实例快照恢复。",
        backup_corrupt:"版本校验失败，不能用于恢复。",backup_failed:"磁盘读取或校验失败，请检查镜像和可用空间。"};
    const bytes=n=>(n/1073741824>=1?(n/1073741824).toFixed(2)+" GiB":(n/1048576).toFixed(1)+" MiB");
    const stamp=n=>new Date(n).toLocaleString("zh-CN",{hour12:false});
    const msg=el("vaultMessage");
    let busy=false,revision=0;
    async function change(action,key="now",notice=""){
        if(busy||notice&&!confirm(notice))return;
        busy=true;revision++;
        el("vaultPanel").setAttribute("aria-busy","true");
        msg.textContent="正在处理，请稍候…";
        try{
            await post("vault/"+action+"/"+encodeURIComponent(key),{});
            msg.textContent=({save:"已备份并校验主盘。",restore:"已恢复主盘，并保存回滚前的版本。",verify:"内容摘要与磁盘结构校验通过。",remove:"已移除备份。",mount:"已通过校验并只读挂载。",unmount:"已卸载，镜像文件保留。"})[action]||"自动备份设置已更新。";
            if(action==="browse")el("mounts").open=true;
            if(action==="restore"){
                window.chooseLibrary?.([]);
                el("reloadStorage").click();
            }
        }catch(e){msg.textContent=errors[e.reason]||e.message;}
        finally{busy=false;el("vaultPanel").removeAttribute("aria-busy");await refresh();}
    }
    function mounted(disk){
        window.updateMountedDisk(disk);
        const tree=el("mountTree");
        tree.replaceChildren();
        if(!disk)return;
        tree.append(create("p",disk.name+" · 只读 · 已用 "+bytes(disk.capacity-disk.free)+" / "+bytes(disk.capacity)));
        const children=new Map();
        for(const n of disk.nodes){
            if(!children.has(n.parent))children.set(n.parent,[]);
            children.get(n.parent).push(n);
        }
        function build(host,parent){
            for(const n of children.get(parent)||[]){
                if(!n.folder){host.append(create("div",n.name+" · "+n.size.toLocaleString()+" B"));continue;}
                const d=create("details");d.append(create("summary",n.name));
                d.ontoggle=()=>{if(d.open&&d.children.length===1)build(d,n.id);};
                host.append(d);
            }
        }
        build(tree,0);
    }
    let previous="";
    async function refresh(background=false){
        const admin=user?.role==="admin";
        el("vaultPanel").hidden=!admin;
        if(!admin){revision++;previous="";mounted(null);return;}
        if(busy)return;
        const token=++revision;
        try{
            const data=await api("vault");
            if(token!==revision||user?.role!=="admin")return;
            const state=JSON.stringify([data.rows,data.volumes,data.mounted?.name,data.mounted?.disk,data.auto,data.busy,data.problem]);
            if(background&&previous===state)return;
            previous=state;
            el("backupAuto").disabled=!data.managed;
            el("vaultUsage").textContent=data.rows.length+" 个版本 · 占用 "+bytes(data.used)+" · 所在卷可用 "+bytes(data.free);
            const mix=el("vaultMix"),legend=el("vaultLegend");
            mix.replaceChildren();legend.replaceChildren();
            mix.hidden=legend.hidden=!data.used;
            for(const [kind,label] of Object.entries(labels)){
                const size=data.rows.filter(r=>r.kind===kind).reduce((n,r)=>n+r.size,0);
                if(!size)continue;
                const bar=create("span"),entry=create("span",label+" "+bytes(size));
                bar.className=entry.className="vault-"+kind;
                bar.style.width=(size/data.used*100)+"%";
                bar.title=entry.textContent;
                mix.append(bar);legend.append(entry);
            }
            el("backupNow").onclick=()=>change("save");
            el("backupAuto").textContent=data.auto?"关闭自动备份":"开启自动备份";
            el("backupAuto").onclick=()=>change(data.auto?"disable":"enable");
            if(data.problem)msg.textContent=errors[data.problem];
            if(data.busy==="auto")msg.textContent="正在创建自动备份…";
            else if(msg.textContent==="正在创建自动备份…")msg.textContent="";
            const rows=el("versions");rows.replaceChildren();
            for(const v of data.rows){
                const line=create("div"),when=stamp(v.time);
                const title=create("div");
                title.append(uiHeading("strong",labels[v.kind]||"未知版本",when),
                    create("small",bytes(v.size)+(v.valid?" · 上次校验 "+stamp(v.checked):" · 版本异常")));
                line.append(title);
                for(const [action,label,notice] of [
                    ["browse","查看",""],["verify","校验",""],["restore","回滚","恢复 "+when+" 的主盘？将覆盖所有用户此后更改的文件和图片。系统会先保存当前版本，账号和调度记录保持不变。"],
                    ["remove","删除","永久删除 "+when+" 的备份？"]]){
                    const button=create("button",label);
                    button.type="button";button.disabled=(action==="restore"||action==="browse")&&!v.valid;
                    button.onclick=()=>change(action,v.id,notice);line.append(button);
                }
                rows.append(line);
            }
            if(!data.rows.length)rows.append(create("p","暂无备份"));
            const select=el("mountName");
            select.replaceChildren(...data.volumes.map(v=>new Option(v,v)));
            if(!data.volumes.length)select.add(new Option("未发现可挂载镜像",""));
            el("mountDisk").disabled=!data.volumes.length;
            el("mountDisk").onclick=()=>change("mount",select.value);
            el("unmountDisk").hidden=!data.mounted;
            el("unmountDisk").onclick=()=>change("unmount");
            mounted(data.mounted);
        }catch(e){if(token===revision)msg.textContent="读取备份区失败，请刷新重试。";}
    }
    setInterval(()=>{
        if(!document.hidden&&document.body.dataset.view==="storage")refresh(true);
    },15000);
    window.refreshVault=refresh;
})();
