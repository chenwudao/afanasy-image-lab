"use strict";

// Follow one job key or PID/start-tick pair for the lifetime of the dialog.
const controlBlocks=(()=>{
    const dialog=el("blockDetail");
    let body,stop=()=>{};
    const ops={gray:"灰度化",invert:"反色",gaussian:"高斯模糊",sobel:"Sobel 边缘检测",median:"中值去噪"};
    const bytes=n=>n==null?"—":n<1024?n+" B":n<1048576?+(n/1024).toFixed(2)+" KiB":+(n/1048576).toFixed(2)+" MiB";
    const date=ms=>new Date(ms).toLocaleString("zh-CN",{hour12:false});
    dialog.addEventListener("close",()=>{
        if(dialog.open)return;
        stop();
        el("blockBody").replaceChildren();
    });

    function section(title,rows){
        const group=create("section"),dl=create("dl");
        facts(dl,rows);
        group.append(Array.isArray(title)?uiHeading("h3",...title):create("h3",title),dl);
        body.append(group);
    }
    function table(title,head,rows){
        const group=create("section"),table=create("table");
        const header=table.createTHead().insertRow();
        for(const h of head)header.append(create("th",h));
        const tbody=table.createTBody();
        for(const row of rows){
            const tr=tbody.insertRow();
            for(const val of row)tr.insertCell().textContent=val;
        }
        group.append(create("h3",title),table);
        body.append(group);
    }
    function job(j){
        const disk=j.storage, plan=j.route;
        const cols=j.grid_x||Math.ceil(j.width/j.side), rows=j.grid_y||Math.ceil(j.height/j.side);
        const state=j.state.includes("DON")?"已完成":j.state.includes("ERR")?"失败":j.paused?"已暂停":
            j.state.includes("RUN")?"运行中":j.state.includes("OFF")?"已取消":"等待中";
        section(["作业","#"+j.id,state],[
            ["图像算子",ops[j.operation]||j.operation],["优先级",j.priority==="high"?"急件":"普通"],
            ["提交人",j.owner],["提交时间",j.created?date(j.created*1000):null],
            ["原图尺寸",j.width+" × "+j.height+" px"],["分块网格",cols+" 列 × "+rows+" 行"],
            ["已提交图块",disk.committed+" / "+cols*rows],["成品",disk.finished?"已写入":"未生成"],
            ["计算设备",plan.backend?.toUpperCase()],["计算模式",({resident:"常驻复用",isolated:"独立进程",auto:"自适应"})[plan.compute]],
            ["计划并发",plan.planned_slots],["目录 inode",disk.inode],["作业标识",j.key]
        ]);
        const allocated=disk.blocks*j.block_size;
        section(["持久化磁盘",disk.files.length+" 个文件"],[
            ["文件内容",bytes(disk.size)],["实际占块",bytes(allocated)+" · "+disk.blocks+" 块"]
        ]);
        table("文件明细",["文件名","inode","内容","占用块数"],disk.files.map(f=>[f.name,f.inode,bytes(f.size),f.blocks]));
        body.append(create("p","按 disk.img 数据块统计，每块 "+bytes(j.block_size)+"。占块包含块链指针和块内余量，不含镜像外的日志和数据库。"));
    }
    function process(p,member){
        const task=p.assignment, w=member.worker;
        const state=({R:"运行或就绪",S:"睡眠",D:"等待 I/O",T:"已停止",t:"跟踪停止",I:"空闲"})[p.state]||p.state;
        section(["进程","PID "+p.pid,state],[
            ["父进程 PID",p.ppid],["存活时间",Math.floor(p.elapsed)+" 秒"],
            ["线程数",p.threads],["打开的描述符",p.fds],
            ["CPU 最近采样",p.cpu_pct==null?"—":p.cpu_pct.toFixed(1)+"%"],["累计 CPU 时间",p.cpu_seconds.toFixed(2)+" 秒"],
            ["次缺页次数",p.minor],["主缺页次数",p.major]
        ]);
        if(task){
            section("当前计算",[
                ["关联作业",task.filename||task.key],["图像算子",ops[task.operation]||task.operation||"—"],
                ["图块编号",task.tile],["执行尝试",task.attempt]
            ]);
        }else if(p.name==="af-image-worker")body.append(create("p","当前未关联活动图块。"));
        if(w&&(!task||task.key!==member.jobKey||task.tile!==w.tile||task.attempt!==w.attempt))
            body.append(create("p","该进程已切换任务或完成原图块。上方显示当前状态。"));
        section("进程内存",[
            ["分摊驻留 PSS",bytes(p.pss)],["驻留 RSS",bytes(p.rss)],
            ["虚拟地址空间",bytes(p.virtual)],["已换出",bytes(p.swap)]
        ]);
        table("堆与栈",["区域","映射大小","驻留 RSS"],[["堆","heap"],["主线程栈","stack"]].map(([label,key])=>{
            const area=p.regions[key];
            return [label,bytes(area?.size),bytes(area?.rss)];
        }));
        body.append(create("p","仅统计 Linux 标记的 [heap] 和 [stack]，不含匿名分配区和其他线程的栈。驻留量已计入 RSS，无法识别的区域显示为 —。"));
    }
    // Keep unchanged cells in place across updates, including selection and scroll.
    function reconcile(current,next){
        let i=0;
        for(const child of [...next.childNodes]){
            const old=current.childNodes[i++];
            if(!old)current.append(child);
            else if(old.nodeName!==child.nodeName)old.replaceWith(child);
            else if(old.nodeType===Node.TEXT_NODE){
                if(old.data!==child.data)old.data=child.data;
            }else if(!old.isEqualNode(child))reconcile(old,child);
        }
        while(current.childNodes.length>i)current.lastChild.remove();
    }

    function show(title,j,member){
        stop();
        const path=j?"jobs/"+j.key+"/jcb":"memory/"+member.pid+"/pcb?started="+member.started;
        const label=el("blockLive");
        const target=el("blockBody");
        let timer, pending, failures=0, lastTime="";
        function status(text,mode){
            label.dataset.mode=mode;
            label.textContent=text+(lastTime?" · "+lastTime:"");
        }
        function pause(){
            clearTimeout(timer);
            pending?.abort();
            pending=null;
        }
        function dispose(){
            pause();
            document.removeEventListener("visibilitychange",visibility);
        }
        function visibility(){
            if(document.hidden){
                pause();
                status("后台暂停","paused");
            }else poll();
        }
        async function poll(){
            if(!dialog.open||document.hidden||pending)return;
            const controller=new AbortController();
            pending=controller;
            const timeout=setTimeout(()=>controller.abort(),10000);
            const start=performance.now();
            let delay=1000;
            try{
                const info=await api(path,{signal:controller.signal,cache:"no-store"});
                if(pending!==controller||!dialog.open)return;
                failures=0;
                lastTime=fmt(info.time_ms);
                if(j)el("blockTitle").textContent=info.filename;
                body=document.createDocumentFragment();
                if(j)job(info);else process(info,member);
                reconcile(target,body);
                if(j&&jobEnded(info)){
                    status("作业已结束，停止更新","stopped");
                    return dispose();
                }
                status("实时更新","live");
            }catch(error){
                if(pending!==controller||!dialog.open)return;
                failures++;
                if(error.status===401||error.status===403){
                    target.replaceChildren();
                    status("访问权限已失效","stopped");
                    return dispose();
                }
                if(error.status===404||(!j&&error.status===409&&failures>=3)){
                    if(!lastTime)target.replaceChildren();
                    status(j?"作业已不可用":"进程已退出或无法继续跟踪","stopped");
                    return dispose();
                }
                if(!lastTime)target.replaceChildren();
                status("更新中断，正在重试","retry");
                delay=Math.min(5000,1000*failures);
            }finally{
                clearTimeout(timeout);
                if(pending===controller)pending=null;
            }
            timer=setTimeout(poll,Math.max(250,delay-(performance.now()-start)));
        }
        stop=dispose;
        uiHeading(el("blockKind"),j?"作业控制块":"进程控制块",j?"JCB":"PCB");
        el("blockTitle").textContent=title;
        status("正在连接","loading");
        target.replaceChildren();
        dialog.showModal();
        dialog.scrollTop=0;
        document.addEventListener("visibilitychange",visibility);
        poll();
    }
    return {show};
})();
