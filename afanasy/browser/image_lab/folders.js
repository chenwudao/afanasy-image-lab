"use strict";
(() => {
    let generation=0;
    const tree=el("folderTree"), path=el("filePath"), info=el("allocationInfo"), diagram=el("blockDiagram");
    const pages=el("blockPages");
    const actions=el("treeActions");
    const map=el("inodeMap");
    function lineage(button){
        const nodes=[button];
        for(let d=button.parentElement.closest("details");d;d=d.parentElement.closest("details")){
            if(d.firstChild!==button)nodes.unshift(d.firstChild);
        }
        if(nodes[0]!==tree.firstChild)nodes.unshift(tree.firstChild);
        return nodes;
    }
    const identity=b=>JSON.stringify(lineage(b).map(n=>[n.dataset.ino,n.firstChild.textContent]));
    function position(button){
        const route=lineage(button);
        const current=button.tagName==="SUMMARY"?button.parentElement:null;
        const host=current?.children[1]||(button===tree.firstChild?tree:null);
        const children=host?[...host.children].filter(c=>c!==button&&c.matches("details,button"))
            .map(c=>c.matches("details")?c.firstChild:c):[];
        map.replaceChildren();
        const trail=create("div");trail.className="inodeTrail";
        function card(n){
            const b=create("button");
            b.type="button";
            const ino=n.dataset.ino;
            const isRoot=n===tree.firstChild;
            const type=isRoot?"主盘":n.tagName==="SUMMARY"?"目录":"文件";
            b.append(create("small",ino!=null?type+" #"+ino:n.dataset.virtual?"逻辑分组":type),
                create("strong",isRoot?"根目录":n.firstChild.textContent));
            if(n.dataset.virtual)b.classList.add("logical");
            if(n===button)b.setAttribute("aria-current","true");
            b.onclick=()=>{
                if(n.matches("summary")){
                    n.parentElement.open=true;
                    n.parentElement.populate();
                    n.activate();
                }else n.click();
                n.scrollIntoView({block:"nearest"});
            };
            return b;
        }
        for(const n of route)trail.append(card(n));
        map.append(trail);
        if(children.length){
            const group=create("div");group.className="inodeChildren";
            let offset=0;
            const draw=()=>{
                group.replaceChildren(...children.slice(offset,offset+6).map(card));
                if(children.length>6){
                    const next=create("button",Math.floor(offset/6)+1+" / "+Math.ceil(children.length/6)+"  ›");
                    next.type="button";next.title="下一组子节点";
                    next.onclick=()=>{offset=offset+6>=children.length?0:offset+6;draw();};
                    group.append(next);
                }
            };
            draw();map.append(group);
        }
    }
    function select(title,details,button){
        generation++;
        tree.querySelectorAll("[aria-current]").forEach(b=>b.removeAttribute("aria-current"));
        if(button)button.setAttribute("aria-current","true");
        path.textContent=title;
        if(button)position(button);
        info.textContent=details;
        diagram.replaceChildren();
        actions.replaceChildren();
        pages.hidden=true;
        return generation;
    }
    function node(title,detail,handler,ino){
        const b=create("button");
        b.append(create("span",title),create("small",detail));
        if(ino!=null)b.dataset.ino=ino;
        b.onclick=()=>handler(b);
        return b;
    }
    function branch(title,detail,build,onSelect,ino){
        const d=create("details"),heading=create("summary");
        heading.append(create("span",title),create("small",detail));
        if(ino!=null)heading.dataset.ino=ino;
        else heading.dataset.virtual="1";
        heading.activate=()=>onSelect?onSelect(heading):select(title,detail,heading);
        heading.onclick=()=>{d.populate();heading.activate();};
        d.append(heading);
        d.ontoggle=()=>{if(d.open)d.populate();};
        d.populate=()=>{
            if(d.children.length===1) {
                const children=create("div");
                build(children);
                d.append(children);
            }
        };
        return d;
    }
    function chain(blocks){
        let start=0;
        function draw(){
            const items=blocks.slice(start,start+48);
            diagram.replaceChildren(...items.map((b,i)=>{
                const tile=create("span",String(b));
                tile.title="第 "+(start+i+1)+" 块，块号 "+b;
                return tile;
            }));
            pages.hidden=blocks.length<=48;
            el("prevBlocks").disabled=start===0;
            el("nextBlocks").disabled=start+48>=blocks.length;
            el("blockIndex").textContent=(start+1)+"–"+(start+items.length)+" / "+blocks.length;
        }
        el("prevBlocks").onclick=()=>{start-=48;draw();};
        el("nextBlocks").onclick=()=>{start+=48;draw();};
        draw();
    }
    window.drawFolders=(volume,operate)=>{
        const {disk,jobs,owners,block_size:bs}=volume;
        el("treeModeLabel").hidden=!disk;
        const bytes=n=>n>=1048576?(n/1048576).toFixed(2)+" MiB":(n/1024).toFixed(1)+" KiB";
        function action(label,op,owner,file,folder){
            if(volume.readOnly)return;
            const button=create("button",label);
            button.type="button";
            if(["remove","photoRemove","jobDelete","rmdir","albumRemove"].includes(op))button.className="danger";
            button.onclick=()=>operate(op,owner,file,folder);
            actions.append(button);
        }
        const jobName=job=>job.filename&&job.filename!==job.key?job.filename:"未命名作业";
        function jobActions(job){
            if(job.owner && job.finished)
                action("删除已完成作业","jobDelete",job.owner,{id:job.key,name:jobName(job)});
        }
        const fileNode=(job,file)=>node(file.name,bytes(file.size),async b=>{
            const message=bytes(file.size)+" 内容，分配 "+file.blocks+" 块（"+bytes(file.blocks*bs)+"）";
            const version=select(file.name,message,b);
            jobActions(job);
            if(!disk)return;
            try{
                const result=await api("storage/"+job.key+"/"+encodeURIComponent(file.name));
                if(version!==generation)return;
                if(result.generation!==disk.generation || result.inode!==file.inode){
                    info.textContent="镜像已变化，请刷新用量后再查看。";return;
                }
                info.textContent=message;
                chain(result.chain);
            }catch{
                if(version===generation)info.textContent="无法读取数据块，请刷新用量。";
            }
        },file.inode);
        function directory(job){
            return branch(jobName(job),bytes(job.blocks*bs),list=>{
                for(const file of [...job.files].sort((a,b)=>a.name.localeCompare(b.name,"zh",{numeric:true})))
                    list.append(fileNode(job,file));
            },b=>{
                select(jobName(job),(job.owner||"我的作业")+" · "+job.files.length+" 个文件 · "+(job.finished?"已完成":"未完成"),b);
                jobActions(job);
            },job.inode);
        }
        function folderActions(kind,owner,sub){
            if(kind==="public"&&!disk)return;
            if(kind==="public" || (kind==="gallery"&&owner)){
                const target=kind==="public"?null:owner;
                action(kind==="public"?"添加公共图片":"添加图片","photoAdd",target,null,sub?.id);
                if(sub)action("删除空文件夹","albumRemove",target,sub);
                else action(kind==="public"?"新建公共图片文件夹":"新建图片文件夹","albumCreate",target);
            }
            if(!owner)return;
            if(kind==="files"){
                action("添加文件","add",owner,null,sub?.id);
                if(sub)action("删除空目录","rmdir",owner,sub);
                else action("新建目录","mkdir",owner);
            }
        }
        function storedDirectory(dir,kind,owner,title,parent="",sub=null){
            const entries=dir.children||[];
            const full=parent+"/"+(dir.name||title);
            const ownerTag=disk&&!parent&&owner&&(kind==="files"||kind==="gallery");
            const manage=b=>{
                const dirs=entries.filter(f=>f.kind===1).length;
                select(title,dirs+" 个子目录 · "+(entries.length-dirs)+" 个文件"+(kind==="public"&&!disk?" · 只读":""),b);
                if(ownerTag)uiHeading(path,title,owner);
                folderActions(kind,owner,sub);
            };
            const folder=branch(title,entries.length+" 项",list=>{
                if(kind!=="public" || !dir.datasets){
                    appendFiles(list,entries,title);
                    return;
                }
                // These branches are views. All actions still use the real path and inode.
                const groups=new Map(Object.keys(dir.datasets).map(name=>[name,[]]));
                for(const f of entries){
                    if(f.kind===1){appendFiles(list,[f],title);continue;}
                    const names=Object.keys(f.datasets||{});
                    if(!names.length)names.push(f.group||"其他公共图片");
                    for(const name of names){
                        if(!groups.has(name))groups.set(name,[]);
                        groups.get(name).push(f);
                    }
                }
                for(const [name,files] of groups){
                    const total=dir.datasets[name];
                    if(total)files.sort((a,b)=>a.datasets[name]-b.datasets[name]);
                    const count=files.length+(total?" / "+total:"")+" 张";
                    list.append(branch(name,count,children=>{
                        if(!files.length)children.append(create("small","公共图库中暂无此样本集的图片"));
                        appendFiles(children,files,title+" / "+name);
                    },b=>select(title+" / "+name,count,b)));
                }
            },manage,dir.inode);
            if(ownerTag)uiHeading(folder.querySelector("summary > span"),title,owner);
            return folder;
            function appendFiles(list,files,label){
                for(const f of files){
                    const managed=kind==="files" || (kind==="gallery"&&owner) || (kind==="public"&&/^[0-9a-f]{16}-/.test(f.name));
                    const name=f.displayName??(managed?f.name.slice(17):f.name);
                    const item={id:f.gallery_id||f.folderId||f.name.slice(0,16),name};
                    if(f.kind===1){
                        list.append(storedDirectory(f,kind,owner,name,full,item));
                        continue;
                    }
                    list.append(node(name,f.blocks+" 块",async b=>{
                        const message=bytes(f.size)+" · "+f.blocks+" 块";
                        const version=select(name,message,b);
                        if(kind==="files"&&owner){
                            action("校验","verify",owner,item);
                            if(owner===user.name)action("下载","download",owner,item);
                            action("删除文件","remove",owner,item);
                        }
                        if(f.gallery_id&&(disk||kind!=="public"))action(kind==="public"?"删除公共图片":"删除图片","photoRemove",owner,item);
                        if(!disk)return;
                        try{
                            const result=await api("storage/inode/"+f.inode+"?generation="+disk.generation);
                            if(version!==generation)return;
                            if(result.inode!==f.inode||result.generation!==disk.generation)throw Error();
                            info.textContent=message;
                            chain(result.chain);
                        }catch{
                            if(version===generation)info.textContent="镜像已变化或文件不可读，请刷新用量。";
                        }
                    },f.inode));
                }
            }
        }
        function extraRoots(container,filter){
            const owner=volume.file_owner;
            if(!disk){
                const entries=volume.personal.map(f=>({...f,kind:2,name:f.id+"-"+f.name}));
                const dirs=volume.directories.map(d=>({name:d.id+"-"+d.name,kind:1,
                    children:entries.filter(f=>f.folder===d.id)}));
                tree.append(storedDirectory({name:"个人文件",children:[...dirs,...entries.filter(f=>!f.folder)]},
                    "files",owner,"个人文件"));
                if(volume.library)for(const shared of [false,true]){
                    const {items,folders=[],datasets}=volume.library;
                    const photos=items.filter(i=>i.private!==shared).map(i=>({...i,kind:2,displayName:i.name,gallery_id:i.id}));
                    const albums=folders.filter(i=>i.private!==shared).map(d=>({kind:1,displayName:d.name,folderId:d.id,
                        children:photos.filter(i=>i.folder===d.id)}));
                    const dir={datasets:shared?datasets:null,children:[...albums,...photos.filter(i=>!i.folder)]};
                    tree.append(storedDirectory(dir,shared?"public":"gallery",shared?null:owner,shared?"公共图片库":"我的图片库"));
                }
                return;
            }
            if(filter===undefined || filter===owner){
                for(const [kind,label] of [["files","个人文件"],["gallery","图片库"]]){
                    if(volume.roots.some(dir=>dir.owner===owner&&dir.name.startsWith(kind+"-")))continue;
                    container.append(storedDirectory({name:label},kind,owner,label));
                }
            }
            // Put the selected account first without changing the disk snapshot.
            const selected=dir=>dir.owner===owner&&dir.name.startsWith("files-");
            for(const dir of [...volume.roots].sort((a,b)=>Number(selected(b))-Number(selected(a)))){
                if(filter!==undefined && dir.owner!==filter)continue;
                const kind=dir.name==="gallery-public"?"public":dir.name.startsWith("gallery-")?"gallery":dir.name.startsWith("files-")?"files":"other";
                const title=dir.name==="gallery-public"?"公共图片库":dir.owner?
                    (kind==="files"?"个人文件":"图片库"):dir.name;
                if(dir.kind===1)container.append(storedDirectory(dir,kind,dir.owner,title));
                else container.append(storedDirectory({name:"",children:[dir]},"other",null,"根目录文件"));
            }
        }
        function render(){
            const root=node(disk?"disk.img /":"我的文件",jobs.length+" 份作业",b=>{
                select(disk?"根目录 /":"我的文件","",b);
                const summary=[];
                folderActions("files",volume.file_owner);
                if(disk){
                    folderActions("gallery",volume.file_owner);
                    if(!volume.roots.some(dir=>dir.name==="gallery-public"))folderActions("public",null);
                }
                if(disk)uiHeading(path,"根目录","操作账号 "+volume.file_owner);
                if(disk)summary.push(["系统区",disk.system]);
                summary.push(["作业目录",jobs.reduce((a,j)=>a+j.blocks,0)]);
                if(disk){
                    summary.push(["图片库",disk.library],["个人文件",disk.personal]);
                    const other=disk.other-disk.personal-disk.library;
                    if(other)summary.push(["其他文件",other]);
                    summary.push(["空闲块",disk.free]);
                }
                for(const [name,count] of summary){
                    const area=create("section");
                    area.append(create("strong",name),create("p",count.toLocaleString()+" 块　"+bytes(count*bs)));
                    diagram.append(area);
                }
            });
            const old=tree.querySelector("[aria-current]");
            const selected=old&&identity(old), scroll=tree.scrollTop;
            const open=new Set([...tree.querySelectorAll("details[open]")].map(d=>identity(d.firstChild)));
            if(disk)root.dataset.ino=0;
            tree.replaceChildren(root);
            if(disk && el("treeMode").value==="owner"){
                extraRoots(tree,null);
                for(const o of owners)tree.append(branch(o.owner,o.count+" 份作业",list=>{
                    extraRoots(list,o.owner);
                    for(const j of jobs.filter(j=>(j.owner||"未归属")===o.owner)) list.append(directory(j));
                }));
            }else{
                extraRoots(tree);
                for(const job of jobs)tree.append(directory(job));
            }
            function restore(host){
                for(const d of host.children)if(d.tagName==="DETAILS"&&open.has(identity(d.firstChild))){
                    d.open=true;d.populate();restore(d.children[1]);
                }
            }
            restore(tree);
            const target=selected&&[...tree.querySelectorAll("button,summary")].find(n=>identity(n)===selected);
            if(target?.activate)target.activate();else (target||root).click();
            tree.scrollTop=scroll;
            if(!jobs.length&&!volume.personal.length&&!volume.directories.length&&!disk)
                tree.append(create("p","暂无个人文件"));
        }
        el("treeMode").onchange=render;
        render();
    };
})();
