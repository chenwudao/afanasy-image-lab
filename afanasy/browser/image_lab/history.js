"use strict";
(() => {
    const seek=el("eventSeek"),play=el("eventPlay");
    if(!seek)return;
    let selectedKey,position=null,clock=null,samples=[];
    window.isReplaying=()=>position!==null;
    function stop(){
        clearInterval(clock);
        clock=null;
        play.textContent="播放";
    }
    window.endHistory=()=>{
        stop();
        position=null;selectedKey=null;samples=[];
        el("eventPlayback").hidden=el("jobUsage").hidden=el("historyRail").hidden=true;
        if(user?.role==="admin"&&document.body.dataset.view==="workbench")el("memoryPanel").hidden=false;
    };
    window.plotUsage=(target,points,at,label,stages=false,unit="MiB")=>{
        target.hidden=!points.length;
        if(!points.length)return;
        const width=target.closest(".monitor-card")?340:680,height=88;
        const peak=points.reduce((m,p)=>Math.max(m,p.mib),1);
        const span=Math.max(1,points.at(-1).ms-points[0].ms);
        const x=p=>Math.max(0,Math.min(width,(p.ms-points[0].ms)*width/span));
        const y=p=>height-p.mib/peak*(height-6);
        const cursor=points.filter(p=>p.ms<=at).at(-1);
        const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
        svg.setAttribute("viewBox","-4 -4 "+(width+8)+" 97");
        function add(type,attrs){
            const element=document.createElementNS(svg.namespaceURI,type);
            for(const [k,v] of Object.entries(attrs))element.setAttribute(k,v);
            svg.append(element);
        }
        for(const v of [22,44,66,88]) add("line",{x1:0,x2:width,y1:v,y2:v,stroke:"var(--line)"});
        add("polyline",{points:points.map(p=>x(p)+","+y(p)).join(" "),stroke:"var(--accent)","stroke-width":2,fill:"none"});
        if(cursor){
            add("line",{x1:x(cursor),x2:x(cursor),y1:0,y2:height,stroke:"#4783ad"});
            add("circle",{cx:x(cursor),cy:y(cursor),r:4,fill:"currentColor"});
        }
        const readout=cursor?cursor.mib.toFixed(1)+" "+unit:"尚未采样";
        target.replaceChildren(create("strong",label+"　"+readout),svg,
            create("small",points.length+" 次采样　峰值 "+peak.toFixed(1)+" "+unit+(stages?"　按实验阶段":"　时长 "+(points.at(-1).ms/1000).toFixed(2)+" 秒")));
    };
    function status(){
        const i=position??events.length-1;
        seek.value=i;
        const event=events[i];
        const ms=event.time_ms-events[0].time_ms;
        const state=labels[event.state]||({"exit-0":"正常退出"})[event.state]||event.state;
        el("eventTime").replaceChildren(jobEventTime(event.time_ms,events[0].time_ms,"作业回放",state),
            create("span","图块 "+event.tile),create("span",state));
        const view=document.body.dataset.view;
        const monitor=user.role==="admin"&&!job.run_id;
        el("historyRail").hidden=!monitor || !(view==="archive" || view==="workbench"&&position!==null);
        el("memoryPanel").hidden=!monitor||view!=="workbench"||position!==null;
        el("usageEmpty").hidden=!!samples.length;
        window.plotUsage(el("jobUsage"),samples,ms,"服务内存");
        const cpu=samples.filter(p=>Number.isFinite(p.cpu)).map(p=>({ms:p.ms,mib:p.cpu}));
        window.plotUsage(el("historyCPU"),cpu,ms,"服务器 CPU",false,"%");
        const sample=samples.filter(p=>p.ms<=ms).at(-1);
        facts(el("historyReadings"),[["忙碌执行端",sample?.busy],["就绪块",sample?.ready]]);
        if(sample?.time_ms)el("historyReadings").append(timeButton(sample.time_ms,events[0].time_ms,"资源采样"));
    }
    window.prepareHistory=(record,log)=>{
        if(!record?.complete||!log.length||selectedKey===record.key)return;
        selectedKey=record.key;
        seek.max=log.length-1;
        el("eventPlayback").hidden=false;
        status();
        if(user.role==="admin"&&!record.run_id){
            el("usageEmpty").textContent="正在读取历史采样…";
            api("jobs/"+record.key+"/usage").then(points=>{
                if(selectedKey!==record.key)return;
                samples=points;
                el("usageEmpty").textContent="此作业没有资源采样";
                status();
            }).catch(()=>{
                if(selectedKey===record.key)el("usageEmpty").textContent="历史采样读取失败";
            });
        }
    };
    window.historyFrame=(record,log)=>{
        if(position===null||record.key!==selectedKey)return false;
        const shown=log.slice(0,position+1);
        const committed=[...new Set(shown.filter(e=>["committed","recovered"].includes(e.state)).map(e=>e.tile))];
        drawJob({...record,committed,complete:false},shown,true);
        return true;
    };
    function go(n){
        if(!job||!events.length)return;
        if(n>=events.length-1){stop();position=null;}
        else position=n;
        selected=events[n].tile;
        status();render();
    }
    seek.oninput=()=>{stop();go(Number(seek.value));};
    el("eventEnd").onclick=()=>go(events.length-1);
    play.onclick=()=>{
        if(clock){stop();return;}
        if(position===null)go(0);
        if(position===null)return;
        play.textContent="暂停";
        clock=setInterval(()=>go(Math.min(events.length-1,position+Math.ceil(events.length/180))),250);
    };
})();

// Job overview. Only visible cards fetch events. A closed dialog holds no previews.
(()=>{
    const dialog=el("jobThumbs"), groups=el("thumbGroups"), owner=el("thumbOwner");
    const replay=window.replayThumbs;
    const active=j=>replay?replay.active(j):j.key===key;
    const activeTile=()=>replay?replay.tile():selected;
    let signature="",cards=new Map(),controller,waiting=[],running=0;
    function queue(fn){
        waiting.push(fn);
        pump();
    }
    function pump(){
        while(running<3&&waiting.length){
            const task=waiting.shift();
            running++;
            task().finally(()=>{running--;pump();});
        }
    }
    function clear(){
        controller?.abort();
        controller=null;
        observer.disconnect();
        cards.clear();
        waiting=[];
        signature="";
        groups.replaceChildren();
    }
    function openTile(item,tile){
        dialog.close();
        if(replay)return replay.pick(item,tile);
        if(jobView==="workbench"&&!item.in_workbench)setView("archive");
        choose(item.key,tile,true);
        el("resumeFollow").hidden=jobView==="archive";
    }
    function cardFor(item){
        const card=create("article"), title=create("button","#"+item.id+"　"+item.filename);
        card.className="job-thumb";
        card.dataset.key=item.key;
        title.type="button";
        title.className="thumb-name";
        title.title=item.filename;
        title.onclick=()=>openTile(item,active(item)?activeTile():item.execution?.tile??0);
        const surface=create("div"),line=create("div","正在读取…");
        surface.className="thumb-surface";
        line.className="thumb-timeline";
        card.append(title,surface,line);
        // The same worker can process several tiles. Match by tile, not by worker.
        function highlight(target){
            const tile=target?.closest("button[data-tile]")?.dataset.tile;
            for(const b of card.querySelectorAll(".linked"))b.classList.remove("linked");
            if(tile!=null)for(const b of card.querySelectorAll('button[data-tile="'+tile+'"]'))b.classList.add("linked");
        }
        card.onpointerover=e=>highlight(e.target);
        card.onpointerleave=()=>highlight(null);
        card.addEventListener("focusin",e=>highlight(e.target));
        card.addEventListener("focusout",()=>highlight(null));
        const state={card,title,surface,line,item,log:[],cursor:0,done:new Set(),signal:controller.signal};
        cards.set(item.key,state);
        observer.observe(card);
        return card;
    }
    function drawTiles(s,model,live){
        const {item:j,done,surface}=s;
        const cols=j.grid_x||Math.ceil(j.width/j.side),rows=j.grid_y||Math.ceil(j.height/j.side);
        const total=cols*rows;
        const assignments=tileWorkers(model.attempts,replay?null:workerSnapshot,j.key,done,live);
        const selectedHere=active(j);
        const grid=s.grid;
        if(!grid){
            s.grid=create(total>64?"canvas":"div");
            s.grid.className="thumb-grid";
            s.grid.style.aspectRatio=j.width+"/"+j.height;
            s.grid.style.width="min(100%, "+(168*j.width/j.height)+"px)";
            surface.append(s.grid);
        }
        const g=s.grid;
        // Dense grids are a progress map. Never issue thousands of image requests.
        if(total>64){
            g.width=640;
            g.height=Math.min(480,Math.max(96,Math.round(640*j.height/j.width)));
            const ctx=g.getContext("2d"),w=g.width/cols,h=g.height/rows;
            for(let t=0;t<total;t++){
                const x=t%cols*w,y=Math.floor(t/cols)*h;
                ctx.fillStyle=done.has(t)?"#228675":assignments.has(t)?"#d89932":"#879aad55";
                ctx.fillRect(x,y,Math.max(1,w-1),Math.max(1,h-1));
                if(selectedHere&&activeTile()===t){ctx.strokeStyle="#ffcc56";ctx.lineWidth=3;ctx.strokeRect(x,y,w,h);}
            }
            g.onclick=e=>{
                const r=g.getBoundingClientRect();
                const at=(pixel,size,count)=>Math.min(count-1,Math.max(0,Math.floor(pixel/size*count)));
                openTile(j,at(e.clientY-r.top,r.height,rows)*cols+at(e.clientX-r.left,r.width,cols));
            };
            return;
        }
        if(!g.children.length){
            const tracks=(length,count)=>Array.from({length:count},(_,i)=>
                "minmax(0,"+(j.grid_x?Math.floor((i+1)*length/count)-Math.floor(i*length/count):Math.min(j.side,length-i*j.side))+"fr)").join(" ");
            g.style.gridTemplateColumns=tracks(j.width,cols);
            g.style.gridTemplateRows=tracks(j.height,rows);
        }
        for(let t=0;t<total;t++){
            let tile=g.children[t];
            if(!tile){
                tile=create("button");tile.type="button";tile.dataset.tile=t;
                tile.onclick=()=>openTile(j,t);
                tile.append(create("span"));g.append(tile);
            }
            const a=assignments.get(t),style=a&&workerStyle(a.worker);
            tile.dataset.phase=done.has(t)?"done":a?.state||"waiting";
            tile.setAttribute("aria-current",String(selectedHere&&activeTile()===t));
            tile.title="#"+j.id+" · 图块 "+t+(style?" · "+style.label:"");
            tile.setAttribute("aria-label",tile.title);
            const badge=tile.firstElementChild;
            badge.textContent=style?.badge||"";
            badge.hidden=!badge.textContent||cols>6||rows>6;
            if(style)badge.style.background=style.color;
            if(replay){
                replay.preview(tile,j,t,cols,rows,done.has(t));
                continue;
            }
            if(!done.has(t)||tile.dataset.loaded)continue;
            tile.dataset.loaded="1";
            queue(async()=>{
                if(!s.visible||s.signal.aborted){delete tile.dataset.loaded;return;}
                try{
                    const url=accountUrl("/api/jobs/"+j.key+"/tiles/"+t+"?thumbnail=1");
                    const response=await fetch(url,{signal:s.signal});
                    if(!response.ok)throw Error();
                    const bitmap=await createImageBitmap(await response.blob());
                    const canvas=create("canvas");
                    canvas.width=bitmap.width;
                    canvas.height=bitmap.height;
                    canvas.getContext("2d").drawImage(bitmap,0,0);
                    bitmap.close();
                    if(!s.signal.aborted)tile.append(canvas);
                }catch{delete tile.dataset.loaded;}
            });
        }
    }
    function drawRuns(s,model,live){
        const {line,item}=s;
        line.replaceChildren();
        if(!model.attempts.length){line.textContent=item.paused?"已暂停":"暂无执行记录";return;}
        const from=model.first,to=Math.max(from+1,model.last,live?(replay?item.now:Date.now()):0);
        const lanes=new Map();
        for(const run of model.attempts){
            if(!lanes.has(run.worker))lanes.set(run.worker,[]);
            lanes.get(run.worker).push(run);
        }
        for(const [worker,runs] of [...lanes].sort(([a],[b])=>a.localeCompare(b,"zh-CN",{numeric:true}))){
            const style=workerStyle(worker),row=create("div"),track=create("div");
            row.className="thumb-lane";
            row.append(create("span",style.badge||"W"+(line.children.length+1)),track);
            for(const run of runs){
                const button=create("button"),start=run.start.time_ms,end=run.end?.time_ms??to;
                button.type="button";
                button.dataset.tile=run.tile;
                button.style.left=100*(start-from)/(to-from)+"%";
                button.style.width=100*(end-start)/(to-from)+"%";
                button.style.background=attemptPhase(run,live)==="failed"?"#b73838":style.color;
                button.title=style.label+" · 图块 "+run.tile+" · "+((start-from)/1000).toFixed(3)+" 秒";
                button.setAttribute("aria-label",button.title);
                button.setAttribute("aria-current",String(active(item)&&run.tile===activeTile()));
                button.onclick=()=>openTile(item,run.tile);
                track.append(button);
            }
            line.append(row);
        }
        const axis=create("div");
        axis.className="thumb-axis";
        axis.append(create("span","0 秒"),create("span",((to-from)/1000).toFixed(2)+" 秒"));
        line.append(axis);
    }
    function update(s,force=false){
        if(!s.visible||s.pending||s.signal.aborted)return;
        const j=s.item,final=!j.paused&&/\b(DON|OFF|ERR)\b/.test(j.state||"")&&!j.state.includes("RUN");
        if(replay){
            const live=j.state==="running";
            const frame=[j.events.length,j.state,j.preview,live?Math.floor(j.now/250):0,active(j)?activeTile():-1].join("/");
            if(!force&&frame===s.frame)return;
            s.frame=frame;
            s.done=new Set(j.events.filter(e=>e.state==="committed"||e.state==="recovered").map(e=>e.tile));
            const model=timelineModel([{job:j,events:j.events}]);
            drawTiles(s,model,live);
            drawRuns(s,model,live);
            return;
        }
        if(!force&&s.finished&&final)return;
        s.pending=true;
        queue(async()=>{
            try{
                if(!s.visible||s.signal.aborted)return;
                if(s.finished&&final){
                    drawTiles(s,timelineModel([{job:j,events:s.log}]),false);
                    return;
                }
                const path="jobs/"+j.key;
                const opts={signal:s.signal};
                const delta=await api(path+"/events?cursor="+s.cursor,opts);
                if(!s.initialized||final){
                    const detail=await api(path,opts);
                    s.done=new Set(detail.committed);
                    Object.assign(j,{width:detail.width,height:detail.height,grid_x:detail.grid_x,grid_y:detail.grid_y,side:detail.side});
                    s.initialized=true;
                }
                if(s.signal.aborted)return;
                for(const e of delta.events){
                    s.log.push(e);
                    if(e.state==="committed"||e.state==="recovered")s.done.add(e.tile);
                }
                s.cursor=delta.cursor;
                const model=timelineModel([{job:j,events:s.log}]);
                drawTiles(s,model,!final&&!j.paused);
                drawRuns(s,model,!final&&!j.paused);
                s.finished=final;
            }catch(error){
                if(!s.signal.aborted)s.line.textContent="暂时无法读取作业";
            }finally{s.pending=false;}
        });
    }
    const observer=new IntersectionObserver(entries=>{
        for(const e of entries){
            const s=cards.get(e.target.dataset.key);
            if(s&&s.card===e.target){
                s.visible=e.isIntersecting;
                if(s.visible)update(s,true);
            }
        }
    },{root:dialog,rootMargin:"100px"});
    window.updateThumbs=()=>{
        if(!dialog.open)return;
        const items=replay?replay.items():jobView==="trace"?scopedJobs():jobItems.filter(j=>!j.run_id);
        const next=JSON.stringify(items.map(j=>[j.key,j.owner,j.filename,j.in_workbench]));
        if(next!==signature){
            // Preserve decoded tiles and event cursors when a new job arrives.
            controller??=new AbortController();
            const keys=new Set(items.map(j=>j.key));
            for(const [id,s] of cards){
                if(keys.has(id))continue;
                observer.unobserve(s.card);
                s.visible=false;
                cards.delete(id);
            }
            groups.replaceChildren();
            signature=next;
            const grouped=new Map();
            for(const item of items){
                const name=item.owner||"测试集群";
                if(!grouped.has(name))grouped.set(name,[]);
                grouped.get(name).push(item);
            }
            const previous=owner.value;
            owner.replaceChildren(new Option("全部用户",""));
            for(const [name,jobs] of grouped){
                owner.add(new Option(name,name));
                const section=create("section"),grid=create("div");
                section.dataset.owner=name;
                grid.className="thumb-cards";
                const heading=create("h3",name),count=create("span",jobs.length+" 份作业");
                count.className="ui-meta";
                heading.append(count);
                section.append(heading,grid);
                for(const j of jobs){
                    const prior=cards.get(j.key);
                    if(prior&&prior.item.filename!==j.filename){
                        prior.title.textContent="#"+j.id+"　"+j.filename;
                        prior.title.title=j.filename;
                    }
                    grid.append(prior?.card||cardFor({...j}));
                }
                groups.append(section);
            }
            owner.hidden=grouped.size<2;
            owner.value=grouped.has(previous)?previous:"";
            if(!items.length)groups.append(create("p","暂无作业"));
            else filterOwners();
        }
        for(const j of items){
            const s=cards.get(j.key);
            Object.assign(s.item,j);
            s.card.classList.toggle("current",active(j));
            update(s);
        }
    };
    function filterOwners(){
        for(const section of groups.children)section.hidden=!!owner.value&&section.dataset.owner!==owner.value;
    }
    owner.onchange=()=>{
        filterOwners();
        dialog.scrollTop=0;
    };
    el("openThumbs").onclick=()=>{
        replay?.showControls();
        dialog.showModal();
        dialog.scrollTop=0;
        window.updateThumbs();
    };
    el("closeThumbs").onclick=()=>dialog.close();
    dialog.onclose=()=>{replay?.restoreControls();clear();owner.replaceChildren();};
})();
