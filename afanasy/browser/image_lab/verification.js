"use strict";
window.Verification=(()=>{
    const node=(tag,text="")=>{const n=document.createElement(tag);n.textContent=text;return n;};
    const names={passed:"通过",failed:"失败",running:"验证中",waiting:"等待执行",cancelled:"已停止",missing:"未验证",skipped:"未启用"};
    function panel(title,scope){
        const box=node("section");
        box.className="verification";
        const header=node("h3",title),tag=node("span",scope);
        tag.className="ui-meta";header.append(tag);box.append(header);
        return box;
    }
    function line(box,title,state,detail=""){
        const p=node("p"),badge=node("strong",names[state]);
        badge.dataset.state=state;
        p.append(badge);
        if(title)p.append(document.createTextNode("　"+title));
        if(detail)p.append(node("span","　"+detail));
        box.append(p);
    }
    function workload(jobs,trial,live,options,fault,finished,offset=Infinity){
        const box=panel("功能验证","当前组次");
        const accepted=jobs.filter(j=>["queued","running","done","error"].includes(j.state));
        const done=accepted.filter(j=>j.state==="done"||j.state==="error");
        const rejected=jobs.some(j=>j.state==="rejected");
        const pending=finished?"missing":"running";
        line(box,"作业受理",rejected?"failed":jobs.length&&accepted.length===jobs.length?"passed":pending,accepted.length+" / "+jobs.length);
        const counted=jobs.filter(j=>j.tiles>0&&j.committed===j.tiles);
        line(box,"图块提交",jobs.length&&counted.length===jobs.length?"passed":pending,counted.length+" / "+jobs.length+" 份作业已齐");
        const enabled=options?.verifyPixels??live?.verifyPixels;
        const errors=done.some(j=>j.state==="error");
        line(box,"逐像素比对",enabled===false?"skipped":errors?"failed":
            finished&&trial?.verified>0&&trial.verified===jobs.length&&trial.pixelErrors===0?"passed":
            live&&enabled&&jobs.length&&done.length===jobs.length?"passed":pending,done.length+" 份已完成");
        const count=fault?.count??live?.faultCount;
        if(count){
            const injections=(trial?.injections||live?.faults||[]).filter(inj=>(inj.ms??Infinity)<=offset);
            const recovered=injections.filter(inj=>inj.recoveredMs!=null&&inj.recoveredMs<=offset);
            const passed=finished&&trial?.status==="passed"&&injections.length===count;
            line(box,"中断与重派",passed||recovered.length===count?"passed":
                finished&&trial?.error?.includes("重派")?"failed":pending,injections.length+" / "+count+" 次中断");
            for(const inj of injections){
                const job=jobs.find(j=>j.key===inj.key);
                const owner=job?"client"+job.user+" · ":"";
                box.append(node("p",owner+"图块 "+inj.tile+" · PID "+inj.pid+
                    (passed||recovered.includes(inj)?" · 已重派并提交":" · 已中断，等待重派证据")));
            }
        }
        if(finished&&trial?.error)box.append(node("p",trial.error));
        return box;
    }
    function comparison(data,title){
        const box=node("section"), controls=node("div"), chart=node("div");
        box.className="experiment-view";controls.className="tc-buttons";
        box.append(node("h3",title),controls,chart);
        if(!data?.length)return box;
        const fields=Object.keys(data[0].metrics);
        function draw(field){
            const max=Math.max(...data.map(row=>row.metrics[field]),1e-6);
            chart.replaceChildren();
            for(const b of controls.children)b.setAttribute("aria-pressed",String(b.textContent===field));
            for(const row of data){
                const meter=node("progress"),line=node("div");
                meter.max=max;meter.value=row.metrics[field];
                meter.setAttribute("aria-label",row.label+" · "+field+" "+meter.value);
                line.className="measure-row";
                line.append(node("b",row.label),meter,node("span",meter.value));
                chart.append(line);
            }
        }
        for(const field of fields){
            const b=node("button",field);b.type="button";b.onclick=()=>draw(field);controls.append(b);
        }
        draw(fields[0]);
        return box;
    }
    function measurements(run){
        const rows=run.analysis?.measurements;
        const box=panel("核心实验",run.matrix.execution.repetitions+" 轮");
        if(rows?.length){
            box.append(comparison(rows,"通过轮次的中位数"));
            const counts=[...new Set(rows.map(r=>r.rounds))];
            box.append(node("small","每组有效轮数 "+counts.join(" / ")+" · 单轮过程见独立窗口"));
        }else{
            const events=run.verification||[],last=events.at(-1);
            const check=run.matrix.checks.find(c=>c.id===last?.id);
            if(check)box.append(fixed([check],events));
        }
        return box;
    }
    function experiment(data){
        const box=node("section"), rows=data.rows;
        box.className="experiment-view";
        function compare(name,value,total,caption){
            const line=node("div"),meter=node("progress");
            line.className="measure-row";
            meter.max=Math.max(total,1);meter.value=value;meter.setAttribute("aria-label",name+" "+caption);
            line.append(node("b",name),meter,node("span",caption));
            box.append(line);
        }
        const stage=node("div");stage.className="experiment-stage";
        function tile(text,tone){
            const cell=node("span",text);cell.className=tone;stage.append(cell);
        }
        if(data.kind==="contention"){
            const values=rows.map(({cells:c})=>({label:c[1]+"% · "+c[0],
                metrics:Object.fromEntries(data.columns.slice(3).map((k,i)=>[k,c[i+3]]))}));
            values.sort((a,b)=>parseInt(a.label)-parseInt(b.label)||a.label.localeCompare(b.label));
            const chart=comparison(values,"反向申请比例 · 每档 "+rows[0].cells[2]+" 次请求");
            chart.append(node("small","双线程 · 1 个上传通道、1 个登记锁。申请耗时含同步等待与重试，吞吐按完成请求数计算。"));
            return chart;
        }
        if(data.kind==="paging"){
            const select=node("select"),seek=node("input"),label=node("output"),play=node("button","逐页播放");
            select.setAttribute("aria-label","页置换策略");
            rows.forEach((row,i)=>select.append(new Option(row.cells[0],i)));
            seek.type="range";seek.min=0;seek.value=0;seek.max=rows[0].steps.length-1;
            seek.setAttribute("aria-label","访问序号");
            let timer;
            function draw(){
                const steps=rows[select.value].steps;
                seek.max=steps.length-1;
                const step=steps[seek.value];
                trace.replaceChildren(...steps.map((item,i)=>{
                    const b=node("button",item.page);
                    b.dataset.hit=String(item.hit);
                    b.title="第 "+(i+1)+" 次 · P"+item.page+(item.hit?" 命中":" 缺页");
                    b.setAttribute("aria-pressed",String(i===+seek.value));
                    b.onclick=()=>{stop();seek.value=i;draw();};
                    return b;
                }));
                stage.replaceChildren();
                step.frames.forEach((p,i)=>tile("框 "+i+" · "+(p==null?"空":"P"+p),p===step.page?"accent":""));
                label.textContent="第 "+(+seek.value+1)+" 次 · P"+step.page+(step.hit?" 命中":" 缺页")+
                    (step.victim==null?"":" · 淘汰 P"+step.victim)+" · 累计写回 "+step.writes;
            }
            function stop(){clearInterval(timer);timer=null;play.textContent="逐页播放";}
            play.onclick=()=>{
                if(timer)return stop();
                if(seek.value===seek.max)seek.value=0;
                draw();play.textContent="暂停";
                timer=setInterval(()=>{
                    if(!box.isConnected||!box.getClientRects().length||seek.value===seek.max)return stop();
                    seek.stepUp();draw();
                },650);
            };
            select.onchange=seek.oninput=draw;
            const trace=node("div");trace.className="page-trace";
            box.append(node("h3","页框状态 · 4 KiB"),select,play,seek,label,stage,
                node("h4","访问序列 · 绿色命中，橙色缺页"),trace,node("h4","各策略缺页率"));
            draw();
            for(const row of rows)compare(row.cells[0],row.cells[2],row.steps.length,row.cells[3]);
            return box;
        }else if(data.kind==="blocks"){
            box.append(node("h3","文件块命中率 · "+rows[0].cells[1]+" 个缓存块"));
            let sequence;
            for(const {cells:c} of rows){
                if(sequence!==c[2]){
                    sequence=c[2];
                    const strip=node("div");strip.className="page-trace";
                    for(const ch of sequence)strip.append(node("b",ch));
                    box.append(strip);
                }
                compare(c[0],c[3],sequence.length,c[3]+" / "+sequence.length+" · "+c[4]);
            }
        }else if(data.kind==="snapshot"){
            box.append(node("h3","在线镜像 → 独立副本 → 内容核验"),stage);
            for(const {cells:c} of rows)tile("✓ "+c[0]+" · "+c[2],"accent");
            const peak=Math.max(...rows.map(r=>Number(r.cells[1])||0));
            for(const {cells:c} of rows)if(typeof c[1]==="number")compare(c[0],c[1],peak,c[1]+" ms");
            if(rows.at(-1).digest){
                const hash=node("details");hash.append(node("summary","PNG SHA-256"),node("code",rows.at(-1).digest));box.append(hash);
            }
            return box;
        }else if(data.kind==="restart"){
            box.append(node("h3","图块恢复 · 蓝色保留，橙色重算"));
            for(const row of rows){
                const grid=node("div");grid.className="experiment-grid";
                grid.append(node("strong",row.cells[0]+" · "+row.cells[3]+" ms"));
                for(let i=0;i<9;i++){
                    const kept=row.saved.includes(i);
                    const cell=node("span",i+" "+(kept?"保留":"重算"));
                    cell.className=kept?"accent":"retry";grid.append(cell);
                }
                stage.append(grid);
            }
        }
        box.append(stage);return box;
    }
    // Representative inputs, in photo_set.photo order. Old reports only contain measurements.
    const inputs={
        images:[0,24,4,2],priority:[3,0,1],recovery:[82],storage:[0],sessions:[0,1],
        load:[8,0],baseline:[0,24,63,101],shares:[0,24,44,63,82,101],competition:[8,48],
        joint:[25,65],modes:[9,65,73],ownership:[96,1],capacity:[0],resume:[7],verify:[3],
        upload:[8],instance_snapshot:[99],resources:[0],hardware:[0,2],fallback:[7],
        oom:[1],services:[47],memory:[47],quota:[0,1],routing:[0],pool:[0,1,2],
        paging:[0],blocks:[0],cache:[0,24,63,101],snapshot:[0,1],backup:[0,1],restart:[1],crash:[1]
    };
    function sourceIndex(id,j){
        if(id==="joint")return j.width%120;
        if(id==="images")return ({384:0,160:24,65:4,1:2})[j.width];
        if(id==="priority")return j.high?Number(j.name.includes("灯塔")):3;
        if(id==="sessions")return Number(j.width===128);
        if(id==="quota")return Number(j.high);
        if(id==="backup"||id==="snapshot")return Number(j.width!==128);
        return inputs[id]?.[0];
    }
    function sample(index,alt){
        const img=node("img"),path="photos/"+(index+1);
        img.alt=alt;
        img.src=typeof urlFor==="function"?urlFor(path):accountUrl("/api/"+path);
        return img;
    }
    function visual(check,history,evidence){
        const view=node("div");view.className="spec-view";
        const id=check.source||check.id, jobs=new Map(), dispatches=[];
        for(const frame of history)for(const j of frame.updates||[]){
            if(j.companion)continue;
            if(!jobs.has(j.key))jobs.set(j.key,{...j,tiles:new Map()});
            const job=jobs.get(j.key);
            for(const e of j.events){
                if(e.state==="dispatched"){
                    job.last=e.decision;
                    if(e.decision)dispatches.push(e);
                }
                const t=job.tiles.get(e.tile)||{};
                job.tiles.set(e.tile,{state:e.state,worker:e.worker||t.worker,pid:e.pid||t.pid,attempt:e.attempt});
            }
        }
        function block(label,cls=""){
            const box=node("div");box.className="spec-block "+cls;
            box.append(node("h4",label));view.append(box);return box;
        }
        function grid(box,x,y,state){
            const g=node("div");g.className="spec-grid";g.style.setProperty("--cols",x);
            for(let i=0;i<x*y;i++){
                const [phase,caption,title]=state(i);
                const cell=node("span",caption);cell.dataset.phase=phase;cell.title=title||caption;
                g.append(cell);
            }
            box.append(g);
        }
        if(!jobs.size&&inputs[id]&&!(id==="routing"&&evidence?.rows?.length)){
            const strip=block("演示样图","spec-inputs");
            for(const [i,index] of inputs[id].entries()){
                const img=sample(index,check.title+" · 样图 "+(i+1));
                if(id==="paging"||id==="blocks"||id==="storage")img.style.filter="grayscale(1)";
                strip.append(img);
            }
        }
        if(jobs.size){
            const stage=block("原图分块 · 绿色已提交，橙色执行中，红色重试","spec-jobs");
            stage.style.setProperty("--count",jobs.size===4?2:Math.min(3,jobs.size));
            for(const j of [...jobs.values()].slice(-6)){
                const x=j.cols||Math.ceil(j.width/j.side),y=j.rows||Math.ceil(j.height/j.side);
                if(!x||!y||x*y>128)continue;
                const box=node("div"),values=[...j.tiles.values()];
                const done=values.filter(t=>["committed","recovered"].includes(t.state)).length;
                box.append(node("b",(j.high&&j.name!=="急件"?"急件 · ":"")+j.name+"　"+done+" / "+x*y));
                const frame=node("div"),index=sourceIndex(id,j);
                frame.className="spec-frame";
                const op={gray:"灰度",invert:"反色",median:"中值滤波",gaussian:"高斯模糊",sobel:"Sobel"}[j.operation];
                frame.title=j.width+" × "+j.height+" px · "+(op?op+" · ":"")+"原图参考";
                frame.style.aspectRatio=j.width+" / "+j.height;
                frame.style.maxWidth=Math.min(480,260*j.width/j.height)+"px";
                if(index!=null){
                    const img=sample(index,j.name+" · 原图参考");
                    if(id==="storage")img.style.filter="grayscale(1)";
                    frame.append(img);
                }
                box.append(frame);
                grid(frame,x,y,i=>{
                    const t=j.tiles.get(i)||{},s=t.state;
                    const phase=["committed","recovered"].includes(s)?"done":!s||s==="queued"?"waiting":
                        /failed|killed|requeued|signal/.test(s)?"retry":"busy";
                    return [phase,(t.attempt>1?"↻ ":"")+i,"图块 "+i+(t.pid?" · PID "+t.pid:"")+(t.attempt?" · 第 "+t.attempt+" 次":"")];
                });
                // The final row/column may be a single pixel, not a full tile.
                const tracks=(n,size)=>Array.from({length:n},(_,i)=>Math.min(j.side,size-i*j.side)+"fr").join(" ");
                const layout=frame.lastChild.style;
                layout.gridTemplateColumns=tracks(x,j.width);
                layout.gridTemplateRows=tracks(y,j.height);
                if(j.width*j.height===1)box.append(node("small","原图参考 · 实测输入 1 × 1 px"));
                else if(j.last?.slots)box.append(node("small","最近派发 · "+(j.last.quota_limited?"普通件保留位":j.high?"急件优先":"普通件")+" · "+j.last.slots+" 个执行端"));
                stage.append(box);
            }
        }
        if(dispatches.length&&(id==="quota"||id==="priority")){
            dispatches.sort((a,b)=>a.dispatch_sequence-b.dispatch_sequence);
            const box=block("派发顺序 · 橙色为急件，绿色为普通件","spec-dispatch");
            const strip=node("div"),desc=node("small");
            strip.className="spec-strip";
            function select(button,e){
                strip.querySelector("[aria-pressed=true]")?.setAttribute("aria-pressed","false");
                button.setAttribute("aria-pressed","true");
                const d=e.decision;
                const why=d.quota_limited?"普通件保留位":d.both_ready?"额度内急件优先":"仅一类就绪";
                desc.textContent="第 "+e.dispatch_sequence+" 次派发 · "+(d.priority==="high"?"急件":"普通件")+"图块 "+e.tile+
                    (d.slots?" · 派发前急件占用 "+d.urgent_running+" / "+d.urgent_limit+" · "+why:"");
            }
            for(const e of dispatches){
                const b=node("button",e.dispatch_sequence);
                b.dataset.kind=e.decision.priority;
                b.setAttribute("aria-pressed","false");
                b.onclick=()=>select(b,e);
                strip.append(b);
            }
            select(strip.lastChild,dispatches.at(-1));
            box.append(strip,desc);
            return view;
        }
        if(!evidence||evidence.kind===id)return view;
        const {columns}=evidence, rows=evidence.rows.map(r=>r.cells||r);
        if(!rows.length)return view;
        const colors=["var(--accent)","#4487be","#c78633"];
        function bars(title,data,fields,labels,unit=""){
            const box=block(title);
            const legend=node("div");legend.className="spec-legend";
            fields.forEach((k,i)=>{
                const label=node("span",columns[k]);label.style.setProperty("--inkbar",colors[i]);legend.append(label);
            });
            box.append(legend);
            const max=Math.max(1,...data.flatMap(r=>fields.map(k=>Number(r[k])||0)));
            data.forEach((r,index)=>{
                const line=node("div"),tracks=node("div");
                line.className="spec-bar";line.append(node("span",labels?labels[index]:r[0]),tracks);
                fields.forEach((k,i)=>{
                    const track=node("div"),fill=node("i");
                    fill.style.background=colors[i];fill.style.width=100*Number(r[k])/max+"%";
                    track.append(fill);tracks.append(track);
                });
                line.append(node("b",fields.map(k=>r[k]).join(" / ")+unit));box.append(line);
            });
        }
        if(id==="modes"){
            const box=block("真实派发顺序 · A 和 B 为普通件，C 为急件","spec-orders");
            for(const [index,[label,order,rules,count]] of rows.entries()){
                const line=node("div");
                line.className="spec-order";
                line.append(node("b",label));
                [...order].forEach((letter,i)=>{
                    const cell=node("span",letter);
                    cell.dataset.job=letter;
                    cell.title="第 "+(i+1)+" 块 · "+(evidence.decisions?.[index]?.[i]||rules);
                    line.append(cell);
                });
                line.append(node("small",count+" 份成品一致"));box.append(line);
            }
            box.append(node("small","单端连续派发 3 个急件块后，第 4 次为普通件保留。悬停查看各次派发采用的同级规则。"));
            const adaptive=rows.findIndex(r=>r[0]==="自适应");
            if(adaptive>=0&&evidence.decisions?.[adaptive]){
                const rules=evidence.decisions[adaptive];
                box.append(node("p","自适应 · 本轮同级规则依次为 "+rules.filter((r,i)=>r!==rules[i-1]).join(" → ")));
            }
        }else if(id==="virtual"){
            const data=rows.map(r=>r.map((v,i)=>i===1||i===2?Number((v-rows[0][i]).toFixed(2)):v));
            bars("相对映射前的内存增量 · MiB",data,[1,2]);
            bars(evidence.pages+" 页 × "+evidence.pageBytes/1024+" KiB",rows,[3,4]);
        }else if(id==="pool"){
            bars("原图缓存和解码预留 · MiB",rows,[1,2]);
            bars("预算保护 · 累计次数",rows,[3,4]);
        }else if(id==="lru"){
            bars("每组读取 16 次",rows,[1,3],rows.map(r=>r[0]+" 块"));
            const box=block("相同访问序列 · 4 KiB 块");
            grid(box,8,2,i=>["letter",evidence.sequence[i]]);
            box.append(node("p","数据读取指系统调用，Linux 页缓存仍可能命中。"));
        }else if(id==="cache"){
            for(const seq of new Set(rows.map(r=>r[0]))){
                const box=block(seq);
                const map=node("div");map.className="spec-heat";
                for(const v of ["容量",0,1,2,3,4])map.append(node("small",v));
                for(const name of ["LRU","FIFO","CLOCK"]){
                    map.append(node("b",name));
                    for(const row of rows.filter(r=>r[0]===seq&&r[1]===name)){
                        const cell=node("span",row[3]);cell.title=row[3]+" / 16 次命中";
                        cell.style.background="color-mix(in srgb,var(--accent) "+(row[3]*5)+"%,var(--wash))";
                        if(row[3]>=9)cell.style.color="white";map.append(cell);
                    }
                }
                box.append(map,node("small","单元格为命中次数，每组读取 16 次"));
            }
        }else if(id==="routing"){
            const box=block("同一张 3072 × 2048 图像 · 高斯模糊 · 固定资源快照","spec-route");
            const photo=node("div"),img=sample(0,"鹦鹉样图的分块布局"),choices=node("div"),overlay=node("div");
            photo.className="spec-photo";choices.className="spec-choices";
            photo.append(img,overlay);box.append(choices,photo);
            for(const [slots,mib,x,y,n,parallel] of rows){
                const button=node("button");
                button.append(node("b",slots+" 个执行端 · 可用 "+mib+" MiB"),
                    node("span",x+" 列 × "+y+" 行 · "+n+" 块 · 计划并行 "+parallel));
                button.setAttribute("aria-pressed","false");
                button.onclick=()=>{
                    choices.querySelector("[aria-pressed=true]")?.setAttribute("aria-pressed","false");
                    button.setAttribute("aria-pressed","true");
                    overlay.style.gridTemplateColumns="repeat("+x+",1fr)";
                    overlay.style.gridTemplateRows="repeat("+y+",1fr)";
                    overlay.replaceChildren(...Array.from({length:n},(_,i)=>node("span",i)));
                };
                choices.append(button);
            }
            choices.firstChild.click();
        }else if(id==="priority"||id==="quota"){
            const box=block("按真实派发序号排列 · 橙色急件，绿色普通件");
            grid(box,Math.min(8,rows.length),Math.ceil(rows.length/8),i=>{
                const r=rows[i];return r?[r[1]==="普通"?"done":"busy",r[0],r.join(" · ")]:["blank",""];
            });
        }else if(id==="crash")bars("已提交图块保持不变",rows,[1,2]);
        else if(id==="memory")bars("峰值内存对照",rows,[1,2],rows.map(r=>r[0]+" MiB 池"));
        else if(id==="competition")bars("两类作业等待对照",rows,[1,2]);
        else if(id==="services")bars("服务恢复 · 保留块与重试次数",rows,[1,3]);
        else if(id==="baseline"){
            const labels=rows.map(r=>"第 "+r[0]+" 轮 · "+r[1]+" 端");
            bars("吞吐量",rows,[3],labels);bars("完成时间",rows,[4],labels);
        }else if(id==="load"){
            const data=rows.map(r=>[r[0]+" 端 · "+r[1],r[1],parseFloat(r[2]),parseFloat(r[3])]);
            if(data.every(r=>Number.isFinite(r[2])&&Number.isFinite(r[3])))bars("负载对照 · 秒",data,[2,3]);
        }else if(["banker","waitgraph","deadlock"].includes(id)){
            const box=block(id==="waitgraph"?"资源等待关系":"资源申请与释放");
            const snapshots=evidence.allocations||[];
            if(snapshots.length){
                const display=node("div"),buttons=[];
                display.className="gate-state";
                box.append(display);
                function select(index){
                    const values=snapshots[index];
                    display.replaceChildren(...[["upload","上传通道"],["registration","登记锁"]].map(([key,title])=>{
                        const cell=node("span",title);
                        cell.dataset.owner=values[key]||"空闲";
                        cell.append(node("b",cell.dataset.owner));
                        return cell;
                    }));
                    buttons.forEach((b,i)=>b.setAttribute("aria-pressed",String(i===index)));
                }
                box.append(node("small","选择步骤查看操作时的资源持有者"));
                snapshots.forEach((_,i)=>{
                    const b=node("button");
                    b.className="gate-step";b.append(node("b",rows[i][0]),node("span",rows[i][1]));
                    b.onclick=()=>select(i);
                    buttons.push(b);box.append(b);
                });
                select(0);
            }
            for(const r of rows.slice(snapshots.length)){
                const line=node("div");line.className="check-flow";
                line.append(node("b",r[0]));
                const text=r.slice(1).join(" · ");
                for(const segment of text.split(/(甲 → 乙 → 甲|甲 → 乙|乙 → 甲或丙)/).filter(Boolean)){
                    const item=node("span",segment);
                    if(segment.includes("→"))item.className=segment==="甲 → 乙 → 甲"?"cycle":"path";
                    line.append(item);
                }
                box.append(line);
            }
        }else{
            const k=columns.findIndex((_,i)=>i>0&&rows.every(r=>typeof r[i]==="number"&&Number.isFinite(r[i])));
            if(k>0)bars(columns[k],rows.slice(0,12),[k]);
            if(k<0||columns.length>2){
                const box=block("实测结果"),pick=node("div"),detail=node("dl");
                pick.className="result-steps";detail.className="result-values";
                function show(index){
                    [...pick.children].forEach((b,i)=>b.setAttribute("aria-pressed",String(i===index)));
                    detail.replaceChildren();
                    rows[index].forEach((value,i)=>{
                        if(!i)return;
                        const cell=node("div");
                        cell.append(node("dt",columns[i]),node("dd",value));
                        detail.append(cell);
                    });
                }
                rows.forEach((r,i)=>{
                    const label=["sessions","joint"].includes(id)?r[0]+" · "+r[1]:r[0];
                    const b=node("button",label);
                    b.type="button";b.onclick=()=>show(i);pick.append(b);
                });
                box.append(pick,detail);show(rows.length-1);
            }
        }
        return view;
    }
    function fixed(checks=[],events=[],time=Infinity,ended=false){
        const box=panel("功能验证",checks.length===1?"":"整份计划");
        if(!checks.length){
            box.append(node("p","本次没有功能验证记录。"));
            return box;
        }
        for(const check of checks){
            const history=events.filter(e=>e.id===check.id&&e.ms<=time);
            const last=history.findLast(e=>e.state!=="sample");
            let state=["step","evidence","tiles"].includes(last?.state)?"running":last?.state||"waiting";
            if(ended&&["waiting","running"].includes(state))state="missing";
            const part=node("section");part.className="spec-check";
            box.append(part);
            const inspecting=document.body.classList.contains("inspection");
            line(part,inspecting?check.title:document.body.classList.contains("special-only")?"":check.title,state,
                last?.error||(!inspecting&&((state==="running"&&check.scenario)||check.expected)));
            const snapshot=history.findLast(e=>e.evidence)?.evidence;
            const chart=visual(check,history,snapshot);
            if(chart.children.length)part.append(chart);
            const steps=history.filter(e=>e.state==="step");
            if(inspecting&&!chart.children.length&&!snapshot){
                const flow=node("div");flow.className="check-flow";
                flow.append(node("b","启动"),node("span","→"),node("b",steps.at(-1)?.text||names[state]));
                part.append(flow);
            }
            if(steps.length&&!inspecting){
                const list=node("ol");
                for(const event of steps)list.append(node("li","+"+(event.ms/1000).toFixed(2)+" s　"+event.text));
                if(steps.length>4){
                    const log=node("details");log.append(node("summary","执行步骤 · "+steps.length+" 条"),list);part.append(log);
                }else part.append(list);
            }
            const evidence=snapshot;
            if(evidence){
                if(evidence.kind===(check.source||check.id)&&evidence.rows.length)part.append(experiment(evidence));
                const wrapper=node("div"),table=node("table"),head=table.createTHead().insertRow();
                wrapper.style.overflowX="auto";
                for(const name of evidence.columns)head.append(node("th",name));
                const body=table.createTBody();
                for(const row of evidence.rows){
                    const tr=body.insertRow();
                    for(const value of row.cells||row)tr.append(node("td",value));
                }
                wrapper.append(table);
                const details=node("details");details.open=!inspecting&&!chart.children.length&&!evidence.kind;
                details.append(node("summary","实测明细 · "+evidence.rows.length+" 条"),wrapper);part.append(details);
            }
        }
        return box;
    }
    function trial(t,row,options){
        return workload((t.rows||[]).map(j=>({...j,state:t.partial?j.state:j.rejected?"rejected":j.pixelErrors?"error":"done",
            tiles:j.route?.tiles,committed:j.events?.filter(e=>e.state==="committed").length})),t,null,options,row.fault,true);
    }
    function summary(run,status){
        if(run.matrix.core)return measurements(run);
        if(run.plan?.special)return fixed(run.matrix.checks,run.verification,Infinity,status!=="running");
        const box=panel("功能验证","已记录组次");
        const trials=run.trials;
        const verified=trials.reduce((n,t)=>n+(t.verified||0),0);
        box.append(node("p",trials.filter(t=>t.status==="passed").length+" / "+trials.length+" 组次通过 · "+verified+" 份成品逐像素一致"));
        if(run.matrix.checks?.length)box.append(fixed(run.matrix.checks,run.verification,Infinity,status!=="running"));
        else box.append(node("p","本次没有功能验证记录。"));
        return box;
    }
    return {workload,fixed,trial,summary,measurements};
})();
