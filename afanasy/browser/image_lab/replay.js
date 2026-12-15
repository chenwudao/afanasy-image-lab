"use strict";
window.TestReplay=(()=>{
    const {node,button,download,trialView,bars,table,labels,format}=window.TestReport;
    let timer,playing;
    function stop(){
        clearInterval(timer);
        if(playing)playing.textContent="播放";
        playing=null;
    }
    function observerUrl(type,id,variant){
        const path="/assets/testing/observer.html?"+type+"="+encodeURIComponent(id)+(variant?"&variant="+Number(variant):"");
        return accountUrl(path+(document.documentElement.dataset.mode==="dark"?"&mode=dark":""));
    }
    function observe(type,id,variant){
        window.open(observerUrl(type,id,variant),"_blank","popup,noopener,width=1220,height=850,resizable,scrollbars");
    }
    function player(box,data,openWindow,full=data){
        const {matrix,environment,trials}=data;
        const events=(data.verification||[]).filter(e=>e.state!=="sample");
        if(!environment.dispatchVersion)box.append(node("p","tc-warning","旧版调度记录 · 当时的全局 FIFO、跨级轮转和自适应结果仅用于历史复盘。"));
        const count=trials.length+events.length;
        const rows=new Map(matrix.rows.map(row=>[row.id,row]));
        const title=node("div","tc-line");
        title.append(node("h2","",matrix.name));
        const stamp=new Date(environment.time).toLocaleString("zh-CN",{hour12:false});
        const bar=node("div","tc-buttons"),frame=node("section","tc-frame");
        const seek=node("input"),position=node("output"),previous=button("上一步",()=>jump(index-1)),
              next=button("下一步",()=>jump(index+1));
        let index=0;
        const play=button("播放",()=>{
            if(playing)return stop();
            if(index===count-1)render(0);
            play.textContent="暂停";playing=play;
            timer=setInterval(()=>{
                if(!box.isConnected||el("presetPanel").hidden)return stop();
                render(index+1);
                if(index===count-1)stop();
            },2500);
        },"tc-primary");
        function jump(i){stop();render(i);}
        function render(i){
            index=i;seek.value=i;
            previous.disabled=i===0;next.disabled=i===count-1;
            if(i>=trials.length){
                const at=i-trials.length,event=events[at];
                position.textContent=(i+1)+" / "+count;
                position.textContent+="　+"+(event.ms/1000).toFixed(2)+" 秒";
                frame.replaceChildren(Verification.fixed(matrix.core?matrix.checks.filter(c=>c.id===event.id):matrix.checks,events.slice(0,at+1),event.ms));
                return;
            }
            const t=trials[i],row=rows.get(t.id),w=row.workload;
            position.textContent=(i+1)+" / "+count;
            const values=matrix.variables.map(k=>(labels[k]||k)+" "+format(row.values[k])).join("，");
            const heading=uiHeading("h3","第 "+t.rep+" 轮","方案 "+t.id,values);
            const info=node("p","muted",[w.dataset,w.resolution.join(" × "),window.TestReport.operationLabel(w),
                w.users+" 人 · "+row.jobs+" 份作业",labels[w.arrival]||w.arrival].join(" · "));
            const facts=node("dl","tc-facts");
            for(const [name,value] of [["吞吐量（张/秒）",t.throughput],["完成 P95（ms）",t.p95],
                    ["内存峰值（MiB）",t.memory],["CPU（秒）",t.cpu]]){
                const cell=node("div");cell.append(node("dt","",name),node("dd","",format(value)));facts.append(cell);
            }
            frame.replaceChildren(heading,info);
            if(t.status==="passed")frame.append(facts);
            frame.append(Verification.trial(t,row,matrix.execution),trialView(t,w));
            if(matrix.checks?.length&&i===trials.length-1&&!events.length)frame.append(node("p","muted","暂未记录功能验证事件。"));
            else if(!matrix.checks?.length)frame.append(node("p","muted","本次没有功能验证记录。"));
        }
        seek.type="range";seek.min=0;seek.max=Math.max(0,count-1);seek.value=0;
        seek.setAttribute("aria-label","定位测试组次或验证步骤");seek.oninput=()=>jump(Number(seek.value));
        play.disabled=seek.disabled=count<2;
        bar.append(play,previous,seek,position,next);
        const special=events.findLastIndex(e=>e.evidence?.kind);
        if(special>=0)bar.append(button("查看功能验证",()=>jump(trials.length+special)));
        if(matrix.core)box.append(Verification.measurements(data));
        const measured=data.analysis.groups.filter(g=>g.throughput!=null);
        box.append(title,node("p","muted",stamp+" · "+(environment.version?.slice(0,9)||"版本指纹见报告")+
            (openWindow?"":" · 离线回放按组次展示，每步间隔 2.5 秒")));
        const condition=id=>matrix.variables.map(k=>(labels[k]||k)+" "+format(rows.get(id).values[k])).join(" / ")||"固定配置";
        if(measured.length){
            box.append(bars(measured.map(g=>["方案 "+g.id,g.throughput]),"通过轮次的吞吐量中位数","张/秒"),
                table(["方案","对照条件","通过轮数","P95 ms","峰值 MiB","普通最长等待 ms","急件等待中位 ms","故障注入次数"],
                    measured.map(g=>[g.id,condition(g.id),g.rounds,g.p95,g.memory,g.wait,g.urgentWait,
                        trials.filter(t=>t.id===g.id).reduce((n,t)=>n+(t.injections?.length||0),0)])));
        }
        for(const warning of matrix.warnings)box.append(node("p","tc-warning",warning));
        const offline=node("div","tc-offline");
        offline.append(bar,frame);
        box.append(offline,button("下载实测数据",()=>download(data.id,full)));
        if(openWindow){
            offline.hidden=true;
            const local=button("本地离线回放",()=>{
                stop();
                offline.hidden=!offline.hidden;
                local.setAttribute("aria-expanded",String(!offline.hidden));
                if(!offline.hidden){
                    render(0);
                    bar.scrollIntoView({block:"nearest"});
                }
            });
            local.disabled=!count;
            local.setAttribute("aria-expanded","false");
            const actions=node("div","tc-buttons tc-playback-actions");
            actions.append(local,button("新窗口回放 ↗",openWindow,"tc-primary"));
            title.append(actions);
        }else if(count)render(0);
        else frame.append(node("p","muted","本次没有已保存的回放步骤。"));
    }
    function classified(list,groups,target,render){
        list.classList.add("tc-replays","tc-classified");
        const branch=(root,label,items)=>{
            const pane=node("details"),summary=node("summary","",label);
            summary.append(node("span","tc-code",String(items.length)));
            pane.open=items.some(g=>g.code===target);
            pane.append(summary);root.append(pane);
            return pane;
        };
        for(const purpose of new Set(groups.map(g=>g.purpose))){
            const entries=groups.filter(g=>g.purpose===purpose);
            const section=branch(list,purpose,entries);
            for(const topic of new Set(entries.map(g=>g.topic))){
                const items=entries.filter(g=>g.topic===topic);
                const menu=branch(section,topic,items);
                for(const group of items)render(menu,group);
            }
        }
    }
    async function show(host,preferred,active,goRecords,records,reload){
        host.textContent="正在读取案例…";
        let catalog;
        try{catalog=await api("replays");}
        catch(e){if(active())host.textContent=e.message;return;}
        if(!active())return;
        if(!Array.isArray(catalog?.groups)||!Array.isArray(catalog?.cases)||
                catalog.groups.some(group=>!group?.code||!group.topic||!group.purpose)||catalog.cases.some(item=>!item?.source)){
            host.textContent="案例接口版本与页面不一致，请更新 Web 服务并刷新页面。";
            return;
        }
        const layout=node("div","tc-layout"),list=node("nav","tc-list tc-replays"),box=node("article","tc-sheet");
        list.setAttribute("aria-label","按测试分类浏览案例");
        list.append(node("h3","","案例分类"));
        const refresh=()=>{if(active())return reload();};
        if(document.body.dataset.role==="admin"&&catalog.deleted?.length)list.append(window.TestReport.restoreList("replays",catalog.deleted,refresh));
        const missing=catalog.groups.filter(g=>g.code.startsWith("T")&&!catalog.deleted?.some(c=>c.group===g.code)&&
            !catalog.cases.some(item=>item.source==="developer"&&item.group===g.code));
        if(missing.length)list.append(node("p","tc-warning",
            "未加载开发者案例 "+missing.map(g=>g.title).join("、")+"。请检查 Web 服务版本和 course/cases 下的案例文件。"));
        layout.append(list,box);host.replaceChildren(layout);
        let selected,version=0;
        function empty(title){
            box.replaceChildren(node("h2","",title),window.helpNote("添加案例",
                "可在测试记录中选择通过完整校验的单项或多轮测试，点击「添加到历史回放」。"),
                button("查看测试记录",goRecords,"tc-primary"));
        }
        async function choose(b,item,variant){
            stop();
            const token=++version;
            selected?.setAttribute("aria-pressed","false");
            selected=b;b.setAttribute("aria-pressed","true");
            box.textContent="正在载入实测数据…";
            try{
                const data=await api("replays/"+item.id);
                if(!active()||token!==version)return;
                box.replaceChildren();
                const group=catalog.groups.find(g=>g.code===item.group);
                const intro=node("div","tc-case-description");
                const origin=item.source==="developer"?"开发者案例":"本机精选";
                const base=data.plan.base||{};
                const cpu=base.cpu==null?"自动 CPU":base.cpu+(base.cpuMode==="logical"?" 个逻辑 CPU":" 组 CPU");
                const memory=base.memory==null?"自动内存":base.memory+" MiB";
                const heading=uiHeading(node("div","tc-case-source"),origin,group.title);
                intro.append(heading,window.testInfo(heading,group.question,item.datasets),node("p","muted",
                    data.matrix.core?data.matrix.checks.length+" 次核心实验 · "+data.matrix.execution.repetitions+" 轮":
                    data.plan.special?"单项验证 · 1 次":data.matrix.rows.length+" 个方案 × "+data.matrix.execution.repetitions+" 轮　"+
                    data.matrix.jobs+" 份作业　"+cpu+"　"+memory));
                if(item.source==="developer"){
                    intro.append(window.helpNote("测试环境","开发者初测 · "+data.environment.host+"。采样时主机负载可能波动，配置选择请以本机复测为准。"));
                }
                box.append(intro);
                const view=node("div","tc-record-body");
                const picker=node("select");
                picker.setAttribute("aria-label","查看对照方案");
                picker.add(new Option("完整对照（"+data.matrix.rows.length+" 个方案）",""));
                for(const row of data.matrix.rows){
                    const condition=data.matrix.variables.map(k=>(labels[k]||k)+" "+format(row.values[k])).join(" / ");
                    picker.add(new Option("方案 "+row.id+"　"+(condition||"固定配置"),row.id));
                }
                if(item.source==="local"&&!item.recordDeleted)intro.append(button("原测试记录 ↗",()=>records(item.id),"tc-link"));
                if(document.body.dataset.role==="admin"){
                    const note=item.source==="developer"?"可在已删除的内置回放中恢复。":
                        item.recordDeleted?"原记录已删除，回放文件将永久删除。":"原测试记录保留。";
                    intro.append(window.TestReport.libraryAction("replays",item.id,"删除回放",
                        "删除「"+item.title+"」的完整回放及全部方案？"+note,refresh,!item.recordDeleted));
                }
                const choices=node("div","tc-buttons");
                choices.append(node("span","","查看范围"),picker);
                if(data.matrix.rows.length)box.append(choices);
                box.append(view);
                if(variant)picker.value=variant;
                picker.onchange=()=>{
                    stop();view.replaceChildren();
                    const id=Number(picker.value);
                    const focus=id?{...data,trials:data.trials.filter(t=>t.id===id),
                        analysis:{...data.analysis,groups:data.analysis.groups.filter(g=>g.id===id)}}:data;
                    player(view,focus,()=>observe("case",item.id,picker.value),data);
                };
                picker.onchange();
            }catch(e){if(active()&&token===version)box.textContent=e.message;}
        }
        const requested=catalog.cases.find(c=>c.id===preferred);
        const target=requested?.group||preferred||catalog.cases[0]?.group;
        classified(list,catalog.groups,target,(parent,group)=>{
            const items=catalog.cases.filter(item=>item.group===group.code);
            const menu=node("details"),summary=node("summary","",group.title);
            summary.append(node("span","tc-code",String(items.length)));
            menu.open=target===group.code;menu.append(summary,window.testInfo(summary,group.question,items.flatMap(item=>item.datasets)));parent.append(menu);
            if(!items.length)menu.append(node("small","","暂无案例"));
            for(const item of items){
                const b=button(item.source==="developer"?"开发者案例":item.title,()=>choose(b,item));
                if(item.source!=="developer")b.append(node("span","ui-meta","本机精选"));
                b.append(node("small","",new Date(item.created*1000).toLocaleString("zh-CN",{hour12:false})+" · "+item.trials+" 组次"));
                menu.append(b);
                if(item.variants?.length){
                    const variants=node("details","tc-variants");
                    variants.append(uiHeading("summary","按方案查看",item.variants.length));
                    for(const variant of item.variants){
                        const text=Object.entries(variant.values).map(([k,v])=>(labels[k]||k)+" "+(labels[v]||format(v))).join(" / ");
                        const option=button(text||"固定配置",()=>choose(option,item,variant.id));
                        variants.append(option);
                    }
                    menu.append(variants);
                }
                if(menu.open&&!selected&&(!requested||requested===item))choose(b,item);
            }
        });
        if(!selected)empty(preferred?"这一分类暂无案例":"暂无案例");
    }
    return {classified,show,stop,player,observe,observerUrl};
})();
