"use strict";
(() => {
    let generation=0;
    const tree=el("folderTree"), path=el("filePath"), info=el("allocationInfo"), diagram=el("blockDiagram");
    const pages=el("blockPages");
    function select(title,details,button){
        generation++;
        tree.querySelectorAll("[aria-current]").forEach(b=>b.removeAttribute("aria-current"));
        if(button)button.setAttribute("aria-current","true");
        path.textContent=title;
        info.textContent=details;
        diagram.replaceChildren();
        pages.hidden=true;
        return generation;
    }
    function node(title,detail,handler){
        const b=create("button");
        b.append(create("span",title),create("small",detail));
        b.onclick=()=>handler(b);
        return b;
    }
    function branch(title,detail,build){
        const d=create("details"),heading=create("summary");
        heading.append(create("span",title),create("small",detail));
        d.append(heading);
        d.ontoggle=()=>{
            if(d.open && d.children.length===1) {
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
    window.drawFolders=volume=>{
        const {disk,jobs,owners,block_size:bs}=volume;
        el("treeModeLabel").hidden=!disk;
        const bytes=n=>n>=1048576?(n/1048576).toFixed(2)+" MiB":(n/1024).toFixed(1)+" KiB";
        const fileNode=(job,file)=>node(file.name,bytes(file.size),async b=>{
            const message=bytes(file.size)+" 内容，分配 "+file.blocks+" 块（"+bytes(file.blocks*bs)+"）";
            const version=select("/"+job.key+"/"+file.name,message,b);
            if(!disk)return;
            try{
                const result=await api("storage/"+job.key+"/"+encodeURIComponent(file.name));
                if(version!==generation)return;
                if(result.generation!==disk.generation || result.inode!==file.inode){
                    info.textContent="镜像已变化，请刷新用量后再查看。";return;
                }
                info.textContent="inode "+result.inode+"　"+message+"，下方按文件顺序显示真实块号。";
                chain(result.chain);
            }catch{
                if(version===generation)info.textContent="无法读取数据块，请刷新用量。";
            }
        });
        function directory(job){
            return branch(job.filename||job.key,bytes(job.blocks*bs),list=>{
                const key=create("code","/"+job.key+(disk?"　inode "+job.inode:""));
                list.append(key);
                for(const file of [...job.files].sort((a,b)=>a.name.localeCompare(b.name,"zh",{numeric:true})))
                    list.append(fileNode(job,file));
            });
        }
        function render(){
            const root=node(disk?"disk.img /":"我的文件",jobs.length+" 份作业",b=>{
                select(disk?"根目录 /":"我的文件",disk?"根 inode 0　每块 4 KiB　用户分组为逻辑视图。":"仅显示本账号的文件。",b);
                const summary=[];
                if(disk)summary.push(["系统区",disk.system,"超级块、位图、inode 表与检查点"]);
                summary.push(["作业目录",jobs.reduce((a,j)=>a+j.blocks,0),"原图、像素、图块和成品"]);
                if(disk)summary.push(["空闲块",disk.free,"可用于新作业"]);
                for(const [name,count,desc] of summary){
                    const area=create("section");
                    area.append(create("strong",name),create("p",count.toLocaleString()+" 块　"+bytes(count*bs)),create("small",desc));
                    diagram.append(area);
                }
            });
            tree.replaceChildren(root);
            root.click();
            if(disk && el("treeMode").value==="owner"){
                for(const o of owners)tree.append(branch(o.owner,o.count+" 份作业",list=>{
                    for(const j of jobs.filter(j=>(j.owner||"未归属")===o.owner)) list.append(directory(j));
                }));
            }else for(const job of jobs)tree.append(directory(job));
            if(!jobs.length)tree.append(create("p","还没有作业目录"));
        }
        el("treeMode").onchange=render;
        render();
    };
})();
