"use strict";
window.TestReport=(()=>{
    const labels={
        workers:"执行端",cpu:"CPU 数量",cpuMode:"CPU 模式",memory:"内存 MiB",virtual:"虚拟内存 MiB",
        scheduler:"调度策略",layout:"图块布局",side:"块边长 px",cols:"网格列",rows:"网格行",compute:"计算进程",
        pipeline:"提交流水线",backend:"计算后端",cache:"置换策略",cacheBlocks:"缓存块数",disk:"镜像 MiB",
        pool:"共享池 MiB",poolUser:"用户池 MiB",decode:"解码 MiB",maxActive:"全局在途",ownerActive:"用户在途",
        uploadQuota:"上传限额 MiB",aging:"老化 ms",gpuPool:"GPU 池 MiB",png:"PNG 编码",rules:"自定义规则",
        users:"用户数",jobsPerUser:"每人作业",urgentRatio:"急件比例 0–1",operation:"算子",rate:"到达率 张/秒",
        thinkMs:"思考间隔 ms",batchSize:"每批数量",periodMs:"周期 ms",faultCount:"中断次数",dataset:"样本集",
        resolution:"分辨率",selection:"选图",seed:"随机种子",arrival:"到达方式",auto:"自动",grid:"行列网格",
        "closed-loop":"闭环",batch:"突发",periodic:"周期",random:"随机", "fixed-rate":"固定速率",
        gaussian:"高斯模糊",gray:"灰度",median:"中值滤波",sobel:"Sobel",invert:"反色",operationWeights:"算子权重",
        passed:"已完成",failed:"未通过",running:"运行中",cancelled:"已停止",interrupted:"意外中断"
    };
    function operationLabel(work){
        if(work.assignments)return "逐用户安排";
        const weights=work.operationWeights;
        if(!weights)return labels[work.operation]||work.operation||"—";
        const items=Object.entries(weights).filter(([,n])=>n>0);
        if(items.length===5&&items.every(([,n])=>n===items[0][1]))return "五种算子等比例混合（各 20%）";
        return items.map(([k,n])=>labels[k]+" × "+n).join(" · ");
    }
    function format(v){
        if(v==null)return "自动";
        if(typeof v==="object")return JSON.stringify(v);
        return String(v);
    }
    function node(tag,cls="",text=""){
        const obj=document.createElement(tag);
        obj.className=cls;obj.textContent=text;return obj;
    }
    function button(name,click,cls=""){
        const b=node("button",cls,name);b.type="button";b.onclick=click;return b;
    }
    function libraryAction(kind,key,label,prompt,refresh,keepOther){
        const action=button(label,async()=>{
            if(prompt&&!confirm(prompt))return;
            action.disabled=true;
            try{
                await request(kind+"/"+encodeURIComponent(key)+(prompt?"/delete":"/restore"),{keepOther});
                await refresh();
            }catch(e){action.disabled=false;alert(e.message);}
        },prompt?"tc-delete":"tc-link");
        return action;
    }
    function restoreList(kind,items,refresh){
        const pane=node("details","tc-restore");
        pane.append(node("summary","","已删除的"+(kind==="presets"?"预设":"内置回放")+" · "+items.length));
        for(const item of items){
            const row=node("div","tc-line");
            row.append(node("span","",item.title),libraryAction(kind,item.code||item.id,"恢复",null,refresh));
            pane.append(row);
        }
        return pane;
    }
    function download(name,data){
        const a=node("a");a.download=name+".json";
        a.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
        a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
    }
    async function request(path,body){
        const resp=await fetch(accountUrl("/api/testing/"+path),body===undefined?{}:{
            method:"POST",headers:{"Content-Type":"application/json","X-Image-Lab":"1"},body:JSON.stringify(body)});
        const data=await resp.json().catch(()=>null);
        if(!resp.ok)throw Error(data?.error||({403:"仅管理员可访问",409:"当前记录状态已变化",413:"计划不能超过 64 KiB"}[resp.status]||"读取测试数据失败"));
        return data;
    }
    function table(head,rows){
        const wrap=node("div","tc-table"),t=node("table");
        wrap.tabIndex=0;
        const tr=t.createTHead().insertRow();
        head.forEach(name=>tr.append(node("th","",name)));
        const body=t.createTBody();
        for(const row of rows){
            const line=body.insertRow();
            for(const v of row)line.insertCell().textContent=v??"—";
        }
        wrap.append(t);return wrap;
    }
    function bars(rows,title,unit){
        const chart=node("div","tc-bars"),max=Math.max(...rows.map(r=>r[1]),.001);
        chart.append(uiHeading("h3",title,unit));
        for(const [key,value] of rows){
            const line=node("div"),bar=node("i"),track=node("span");
            bar.style.width=(100*value/max)+"%";
            track.append(bar);line.append(node("span","",key),track,node("strong","",value));chart.append(line);
        }
        return chart;
    }
    function detail(title,content,...tags){
        const d=node("details","tc-section");
        d.append(uiHeading("summary",title,...tags),content);return d;
    }
    function trialView(t,workload={}){
        const box=node("div","tc-trial");
        if(t.error)box.append(node("p","tc-error",t.error));
        if(!t.rows)return box;
        const trace=node("div","tc-trace");
        if(t.trace.length&&window.plotUsage)window.plotUsage(trace,t.trace,Infinity,"实例内存（MiB）");
        if(t.partial)box.append(node("p","muted","保留至中止时刻的作业和资源采样。"),trace);
        else box.append(node("p","muted","实际 CPU "+t.mask+" · "+t.effective.workers+" 端 · "+t.effective.memory+" MiB · "+t.effective.pipeline+
            " · 通过像素校验 "+t.verified+" 张 · 完成率 "+(t.completion*100).toFixed(1)+"%"),trace);
        if(t.maxLagMs!=null)box.append(node("p","muted","最大提交偏差 "+t.maxLagMs+" ms · 拒绝 "+t.rejected+" 份"));
        const byOp=new Map();
        for(const row of t.rows){
            const op=row.operation||workload.operation;
            if(!byOp.has(op))byOp.set(op,[]);
            byOp.get(op).push(row);
        }
        if(workload.operationWeights||workload.assignments||byOp.size>1){
            box.append(node("h3","","本轮算子分布"),table(["算子","提交","急件","完成","校验通过","拒绝","平均完成 ms"],
                [...byOp].map(([op,rows])=>{
                    const done=rows.filter(r=>Number.isFinite(r.wall_ms));
                    const avg=done.length? (done.reduce((n,r)=>n+r.wall_ms,0)/done.length).toFixed(1):"—";
                    return [labels[op]||"—",rows.length,rows.filter(r=>r.urgent).length,done.length,
                        done.some(r=>r.pixelErrors!=null)?done.filter(r=>r.pixelErrors===0).length:"—",
                        rows.filter(r=>r.rejected).length,avg];
                })));
        }
        if(t.injections.length)box.append(table(["触发 ms","作业","图块","尝试","原 PID"],t.injections.map(f=>[f.ms,f.key.slice(0,8),f.tile,f.attempt,f.pid])));
        box.append(table(["用户","图片","算子","优先级","首派 ms","完成 ms","图块","差异像素"],t.rows.map(r=>
            ["client"+r.user,r.filename||r.reason,labels[r.operation||workload.operation]||"—",r.urgent?"急件":"普通",r.wait_ms,r.wall_ms,r.route?.tiles,r.pixelErrors])));
        const jobs=t.rows.filter(r=>r.events?.length);
        if(!jobs.length)return box;
        const pick=node("select"),viewer=node("div");
        pick.setAttribute("aria-label","作业调度事件");
        jobs.forEach((r,i)=>pick.add(new Option("client"+r.user+" · "+r.filename,i)));
        pick.onchange=()=>{
            const r=jobs[Number(pick.value)];
            const timeline=table(["相对时间","图块","尝试","PID","状态","调度规则"],r.events.map(e=>
                ["",e.tile,e.attempt,e.pid,e.state,e.decision?.rule]));
            timeline.querySelectorAll("tbody tr").forEach((line,i)=>{
                const ms=r.events[i].time_ms;
                const relative=((ms-r.events[0].time_ms)/1000).toFixed(3)+" s";
                const date=new Date(ms);
                const absolute=date.toLocaleString("zh-CN",{hour12:false})+"."+String(date.getMilliseconds()).padStart(3,"0");
                const toggle=button(relative,()=>{toggle.textContent=toggle.textContent===relative?absolute:relative;},"tc-time");
                toggle.title="切换相对时间与完整日期时间";
                line.cells[0].append(toggle);
            });
            viewer.replaceChildren(timeline);
        };
        box.append(node("h3","","图块与进程事件"),pick,viewer);pick.onchange();
        return box;
    }
    function heatmap(matrix,groups){
        const [a,b]=matrix.variables;
        const x=[...new Set(matrix.rows.map(row=>format(row.values[a])))];
        const y=[...new Set(matrix.rows.map(row=>format(row.values[b])))];
        const rates=matrix.rows.map(row=>groups[row.id-1].throughput);
        const max=Math.max(...rates.filter(Number.isFinite),.001);
        const grid=table([(labels[b]||b)+" / "+(labels[a]||a),...x],
            y.map(value=>[value,...x.map(()=>null)]));
        const rows=grid.querySelectorAll("tbody tr");
        matrix.rows.forEach((row,i)=>{
            if(rates[i]==null)return;
            const cell=rows[y.indexOf(format(row.values[b]))].cells[x.indexOf(format(row.values[a]))+1];
            cell.textContent=rates[i];cell.title="方案 "+row.id;
            cell.style.backgroundColor="rgba(14,137,112,"+(.08+.4*rates[i]/max)+")";
        });
        return grid;
    }
    function compare(box,data,system,fail){
        const id=data.analysis.recommendation;
        if(!id)return;
        const next=structuredClone(data.matrix.rows[id-1].settings);
        delete next.manual.disk;
        const current={...system.effective,...system.settings?.manual};
        const diff=node("div","tc-trial");
        const keys=new Set([...Object.keys(system.settings?.manual||{}),...Object.keys(next.manual)]);
        keys.delete("disk");
        diff.append(window.helpNote("应用范围","按测试方案替换手动设置。未指定项恢复自动或默认值。测试镜像、故障与负载不会写入正式配置。"),
            table(["参数","当前设置 / 实际值","推荐设置"],[...keys].map(k=>[labels[k]||k,format(current[k]),format(next.manual[k])])));
        const actions=node("div","tc-buttons");
        actions.append(button("导出系统设置",()=>download("settings",next)));
        const apply=button("确认应用到正式系统",async()=>{
            if(!confirm("将用方案 "+id+" 替换正式系统设置，保存旧配置快照，并在空闲时重启服务。是否继续？"))return;
            try{
                apply.disabled=true;
                await api("settings/system",{method:"POST",headers:{"Content-Type":"application/json",
                    "X-Image-Lab":"1","X-Test-Run":data.id},body:JSON.stringify(next)});
                diff.append(node("p","tc-note","已提交，请在系统设置复核生效状态。"));
            }catch(e){apply.disabled=false;fail(e);}
        });
        apply.disabled=!system.managed||system.pending||next.mode==="manual"&&!Object.keys(next.manual).length;
        actions.append(apply);diff.append(actions);
        box.append(detail("正式配置对比",diff,"方案 "+id));
    }
    function report(box,data,system,load,records,fail){
        const {status:s,report:r,plan}=data;
        box.append(node("h2","",s.name),node("p","muted",labels[s.status]+(s.special?"":" · "+s.completed+" / "+(s.total??"—")+" 组次")+" · "+(s.elapsed_s??0)+" 秒"));
        const actions=node("div","tc-buttons");
        if(s.status==="running"){
            const progress=node("progress");progress.max=s.total||1;progress.value=s.completed;
            if(s.phase==="verification"||s.special){
                progress.max=r?.matrix.checks.length||1;
                progress.value=(r?.verification||[]).filter(e=>["failed","passed"].includes(e.state)).length;
                if(!s.special)box.append(progress,node("p","",(s.core?"核心实验 ":"矩阵已结束 · 功能验证 ")+progress.value+" / "+progress.max));
            }else box.append(progress,node("p","","第 "+(s.rep||1)+" 轮　方案 "+(s.group||1)+"　已处理 "+(s.processed||0)+" / "+(s.jobs||"—")+" 张"));
            const stop=button("停止测试",async()=>{
                try{await request("records/"+s.id+"/stop",{});stop.disabled=true;stop.textContent="正在回收实例…";}catch(e){fail(e);}
            });
            if(s.stopping){
                stop.disabled=true;
                stop.textContent="正在回收实例…";
            }
            actions.append(stop);
        }
        if(s.error)box.append(node("p","tc-error",s.error));
        if(s.core){
            actions.append(button("修改计划",()=>load(plan)),button("导出计划",()=>download("plan",plan)));
            if(r)actions.append(button("下载报告",()=>download(s.id,r)));
            box.append(actions);return;
        }
        if(s.special){
            if(r)actions.append(button("导出实测数据",()=>download(s.id,r)));
            box.append(actions);
            return;
        }
        actions.append(button("修改计划",()=>load(plan)),button("导出计划",()=>download("plan",plan)));
        if(r)actions.append(button("下载报告",()=>download(s.id,r)));
        box.append(actions);
        if(!r)return;
        const env=r.environment,m=r.matrix;
        const modes=new Set(m.rows.map(row=>operationLabel(row.workload)));
        box.append(node("p","muted","算子 · "+[...modes].join(" / ")));
        box.append(node("p","muted",env.host+" · "+env.time.slice(0,19).replace("T"," ")+" UTC · "+(env.version?.slice(0,9)||"源码指纹见报告")));
        if(env.load[0]>=env.hardware.logical)box.append(node("p","tc-warning","开始时主机负载偏高，其他任务可能影响结果。"));
        if(s.status==="passed"){
            box.append(node("p","tc-note",r.analysis.note));compare(box,r,system,fail);
        }
        if(m.warnings.length)box.append(node("p","tc-warning",m.warnings.join(" ")));
        const groups=r.analysis.groups, measured=groups.filter(g=>g.throughput!=null);
        const names=m.rows.map(row=>m.variables.map(k=>(labels[k]||k)+" "+format(row.values[k])).join(" / ")||"固定配置");
        if(measured.length){
            const plot=node("div","tc-plots");
            plot.append(bars(measured.map(g=>["方案 "+g.id,g.throughput]),"吞吐量","↑ 张/秒"),
                        bars(measured.map(g=>["方案 "+g.id,g.p95]),"完成 P95","↓ ms"));
            if(m.design==="full"&&m.variables.length===2){
                box.append(uiHeading("h3","双因素吞吐量","张/秒"),heatmap(m,groups));
            }
            box.append(plot);
        }
        box.append(uiHeading("h3","逐项中位数","仅通过轮次"),
            table(["方案","对照条件","轮次","吞吐范围","张/秒 ↑","P95 ms ↓","峰值 MiB","CPU 秒","普通最长等待 ms","急件等待中位 ms","约束"],
                groups.map(g=>[g.id,names[g.id-1],g.rounds,g.range?.join(" – "),g.throughput,g.p95,g.memory,g.cpu,g.wait,g.urgentWait,g.reasons.join("、")||"满足"])));
        const other=records.filter(item=>item.id!==s.id&&item.status==="passed");
        if(other.length){
            const choose=node("select"),area=node("div");
            choose.setAttribute("aria-label","历史测试对比");
            choose.add(new Option("与另一条记录对照…",""));
            other.forEach(o=>choose.add(new Option(o.name+" · "+new Date(o.created*1000).toLocaleString(),o.id)));
            choose.onchange=async()=>{
                try{
                    area.replaceChildren();
                    if(!choose.value)return;
                    const previous=(await request("records/"+choose.value)).report;
                    area.append(node("p","tc-warning","历史数据独立展示。请核对输入、预算和代码版本，不能跨条件合并排名。"),
                        table(["历史方案","配置","张/秒","P95 ms","峰值 MiB"],previous.analysis.groups.map(g=>
                            [g.id,JSON.stringify(g.settings.manual),g.throughput,g.p95,g.memory])));
                }catch(e){fail(e);}
            };
            box.append(choose,area);
        }
        box.append(node("h3","","逐轮记录与故障时间线"));
        for(const t of r.trials){
            const content=node("div");
            const d=detail("第 "+t.rep+" 轮",content,"方案 "+t.id,labels[t.status],t.throughput!=null?t.throughput+" 张/秒":null);
            d.ontoggle=()=>{if(d.open&&!content.children.length)content.append(trialView(t,m.rows.find(row=>row.id===t.id)?.workload));};
            box.append(d);
        }
    }
    return {libraryAction,restoreList,node,button,table,download,bars,report,trialView,labels,format,request,operationLabel};
})();
