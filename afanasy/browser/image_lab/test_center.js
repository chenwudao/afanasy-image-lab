"use strict";
document.addEventListener("DOMContentLoaded", () => {
    const panel=el("presetPanel"), nav=panel.querySelector(".lab-tabs");
    const {node,button,table,download,bars,report,labels,format,request}=window.TestReport;
    let tab="templates", catalog, system, draft, selected=0, mode="form", currentRun, tick, revision=0;
    let pending, jsonEditor, editorError="";
    const host=node("div","tc"), message=node("p","tc-message"), tabs={};
    const hardware=node("span","tc-hardware");
    el("reportNav").textContent=el("reportHeading").textContent="测试中心";
    el("guide").querySelectorAll("p").forEach(p=>{
        if(p.textContent.includes("实验中心"))p.textContent=p.textContent.replace("实验中心","测试中心");
    });
    nav.setAttribute("aria-label","测试中心");
    el("browseLab").textContent="历史回放";
    el("runLab").textContent="基础验收";
    message.setAttribute("role","status");
    nav.after(message,host);
    for(const [key,label] of [["templates","预设测试"],["custom","自定义测试"],["records","测试记录"]]){
        tabs[key]=button(label,()=>open(key));
        tabs[key].id="tc-"+key;
        nav.insertBefore(tabs[key],el("browseLab"));
    }
    nav.append(hardware);

    function highlight(key){
        tab=key;
        clearTimeout(tick);
        clearTimeout(pending);
        revision++;
        message.textContent="";
        Object.entries(tabs).forEach(([id,b])=>b.setAttribute("aria-pressed",String(id===key)));
        host.hidden=!tabs[key];
        if(!host.hidden){
            el("liveLab").hidden=el("library").hidden=true;
            for(const id of ["runLab","browseLab"]) el(id).setAttribute("aria-pressed","false");
        }
    }
    window.testingCenter={legacy:live=>highlight(live?"accept":"archive")};
    window.openLab=()=>open(tab);
    if(el("goLabs")){
        el("goLabs").firstChild.textContent="查看历史回放 ";
        el("goLabs").addEventListener("click",()=>open("archive"));
    }
    const fail=e=>{message.textContent=e.message;};
    async function open(key){
        if(!tabs[key])return el(key==="accept"?"runLab":"browseLab").click();
        highlight(key);
        const requestId=revision;
        try{
            if(!catalog)host.textContent="正在读取本机配置…";
            const [data,settings]=await Promise.all([key==="records"&&catalog||request("catalog"),api("settings/system")]);
            if(requestId!==revision)return;
            catalog=data; system=settings;
            const hw=catalog.hardware;
            hardware.textContent=hw.cpu+" 组 CPU · "+hw.logical+" 逻辑 CPU · "+hw.available+" MiB 可用 · "+(hw.cuda?"CUDA 可用":"CPU");
            host.replaceChildren();
            if(key==="templates")templates();
            if(key==="custom"){
                if(!draft)draft=structuredClone(catalog.templates[0].plan);
                custom();
            }
            if(key==="records")await records();
        }catch(e){fail(e);}
    }
    function load(plan){
        draft=structuredClone(plan);
        mode="form";editorError="";
        open("custom");
    }
    function select(values,chosen,change){
        const field=node("select");
        for(const entry of values){
            const [value,label]=Array.isArray(entry)?entry:[entry,entry];
            field.add(new Option(label,value));
        }
        field.value=String(chosen);
        field.onchange=()=>change(field.value);
        return field;
    }
    function input(value,change,type="text"){
        const field=node("input");
        field.type=type;field.value=value??"";
        if(type==="number")field.step="any";
        field.oninput=()=>change(type==="number"?field.valueAsNumber:field.value);
        return field;
    }
    function label(text,field){
        const wrap=node("label","",text);wrap.append(field);return wrap;
    }
    function section(name,expanded=false){
        const box=node("details","tc-section");
        box.open=expanded;box.append(node("summary","",name));
        return box;
    }
    function heading(title,detail){
        const h=node("div","tc-title");
        h.append(node("h2","",title),node("p","muted",detail));return h;
    }
    function adaptation(plan){
        if(!plan?.base||typeof plan.base!=="object")return null;
        const hw=catalog.hardware, base={...plan.base}, changes=[];
        const capacity=base.cpuMode==="logical"&&catalog.choices.cpuMode?hw.logical:hw.cpu;
        const memory=Math.min(hw.available,hw.ceiling||Infinity);
        function replace(k,value){
            changes.push((labels[k]||k)+" "+format(base[k])+" → "+format(value));
            base[k]=value;
        }
        if(base.cpu>capacity&&!plan.sweep?.cpu)replace("cpu",capacity);
        if(base.memory>memory&&!plan.sweep?.memory&&memory>=256)replace("memory",memory);
        if(base.backend==="cuda"&&!hw.cuda&&!plan.sweep?.backend){
            replace("backend","cpu");
            if(base.gpuPool)replace("gpuPool",0);
        }
        if(!changes.length)return null;
        const box=node("div","tc-adapt");
        box.append(node("p","tc-warning","超出当前实例可用资源。适配建议为 "+changes.join("，")+"。"),
            button("采用调整并预览",()=>load({...plan,base,name:plan.name+" · 本机适配"})));
        return box;
    }
    function templates(){
        const list=node("div","tc-list"), box=node("article","tc-sheet"), layout=node("div","tc-layout");
        list.append(node("h3","","标准测试"));
        catalog.templates.forEach((item,i)=>{
            const b=button("",()=>{selected=i;host.replaceChildren();templates();});
            b.append(node("span","tc-code",item.code),node("span","",item.plan.name));
            b.setAttribute("aria-pressed",String(i===selected));list.append(b);
        });
        list.append(button("基础功能验收 ↗",()=>el("runLab").click(),"tc-link"));
        const {code,plan,replay,question}=catalog.templates[selected];
        const work=plan.workload, base=plan.base;
        const title=node("div","tc-line");
        title.append(heading(code+"　"+plan.name,question),
                     button("修改并测试",()=>load(plan),"tc-primary"));
        const facts=node("dl","tc-facts");
        for(const [k,v] of [["实例预算",base.cpu+" 组 CPU / "+base.memory+" MiB"],
            ["输入",work.dataset+" · "+work.resolution.join(" × ")],["工作负载",work.users+" 人 × "+work.jobsPerUser+" 张"],
            ["算子",labels[work.operation]],["到达方式",labels[work.arrival]],["重复",plan.execution.repetitions+" 轮 · 轮换"]]){
            const block=node("div");block.append(node("dt","",k),node("dd","",v));facts.append(block);
        }
        const controls=node("div","tc-buttons");
        controls.append(button("单轮试跑",()=>load({...plan,name:plan.name+" · 试跑",execution:{...plan.execution,repetitions:1}})),
                        button("查看关联回放 ↗",()=>window.openTestArchive(replay)),button("导出计划",()=>download(code,plan)));
        const variable=Object.keys(plan.sweep)[0];
        box.append(title,facts,node("h3","","对照变量 · "+labels[variable]),
            node("p","tc-values",plan.sweep[variable].map(format).join("　 /　 ")),controls);
        const adjustment=adaptation(plan);
        if(adjustment)box.append(adjustment);
        if(code==="T01"&&catalog.baseline.length===4){
            const chart=node("div","tc-history");
            const rows=catalog.baseline;
            chart.append(heading("开发者记录 · Natural120-v1","历史条件为 2 个逻辑 CPU、768 MiB、4 用户 × 30 张、3 轮。与上方新模板分开统计。"),
                bars(rows.map(r=>[r["执行端"]+" 端",r["张/秒"]]),"吞吐量 · 张/秒"),
                node("p","tc-note","4 端达到最高吞吐量的 "+(100*rows[2]["张/秒"]/rows[3]["张/秒"]).toFixed(1)+"%，峰值内存比 8 端少 "+
                    (rows[3]["内存峰值 MiB"]-rows[2]["内存峰值 MiB"]).toFixed(2)+" MiB。旧记录的脚本哈希与当前版本不同。"),
                button("按历史条件复测 ↗",()=>window.openTestArchive(null,"baseline")));
            box.append(chart);
        }else{
            box.append(node("p","tc-note",plan.fault.delayMs?"启用观察延时以核验故障与重派。本组不参与性能推荐。":
                "回放展示关联的历史测量。新模板运行后，独立报告会保存到测试记录。"));
        }
        const quick=section("快速测试 · 按本机业务调整");
        const customPlan=structuredClone(plan);
        const fields=node("div","tc-fields");
        fields.append(label("资源档位",select(Object.keys(catalog.budgets),"标准",v=>{
            [customPlan.base.cpu,customPlan.base.memory]=catalog.budgets[v];
        })),label("算子",select(operations,work.operation,v=>customPlan.workload.operation=v)),
            label("并发用户",input(work.users,v=>customPlan.workload.users=v,"number")),
            label("图片宽度",input(work.resolution[0],v=>customPlan.workload.resolution[0]=v,"number")),
            label("图片高度",input(work.resolution[1],v=>customPlan.workload.resolution[1]=v,"number")),
            label("目标",select(goals,"balanced",v=>customPlan.objective.primary=v)));
        if(variable==="users")fields.children[2].remove();
        quick.append(fields,button("生成自定义计划",()=>load(customPlan)));
        box.append(quick);layout.append(list,box);host.append(layout);
    }
    const operations=["gray","invert","gaussian","sobel","median"].map(k=>[k,labels[k]]);
    const goals=[["balanced","均衡"],["eco","节省资源"],["performance","性能优先"],["throughput","最大吞吐"],["latency","最低 P95"]];
    const defaultWork={users:4,jobsPerUser:3,resolution:[256,192],seed:42,urgentRatio:.25,operation:"gaussian",arrival:"closed-loop",
        dataset:"Natural120-v1",rate:2,thinkMs:0,batchSize:4,periodMs:1000,selection:"sequence"};
    const arrival=["closed-loop","batch","fixed-rate","periodic","random"].map(k=>[k,labels[k]]);
    const groups=["workers","cpu","memory","scheduler","layout","side","cols","rows","backend","compute","pipeline","cache","cacheBlocks","disk"];
    function freeze(){
        const hw=system.effective, m={...system.settings?.manual};
        for(const key of [...Object.keys(catalog.ranges),...Object.keys(catalog.choices)]){
            if(["layout","side","cols","rows"].includes(key))continue;
            const v=hw[key],range=catalog.ranges[key];
            if(range ? Number.isInteger(v)&&v>=range[0] : catalog.choices[key]?.includes(v))m[key]=v;
        }
        return m;
    }
    function custom(){
        const top=node("div","tc-buttons"), layout=node("div","tc-config"), editor=node("div","tc-sheet"), aside=node("div","tc-sheet tc-preview");
        const upload=node("input");upload.type="file";upload.accept=".json";upload.hidden=true;
        upload.onchange=async()=>{
            try{
                const f=upload.files[0];if(!f)return;
                if(f.size>65536)throw Error("计划文件不能超过 64 KiB");
                const obj=JSON.parse(await f.text());
                try{
                    await request("preview",obj);load(obj);
                }catch{
                    draft=obj;mode="json";editorError="";custom();
                }
            }catch(e){fail(e);}
        };
        const saved=JSON.parse(localStorage.getItem("tileflow.testing.plans.v1")||"{}");
        const source=select([["","从模板创建…"],...catalog.templates.map(t=>[t.code,t.code+" "+t.plan.name]),
            ...Object.keys(saved).map(k=>["saved/"+k,"已保存 · "+k])],"",v=>{
            if(v)load(v.startsWith("saved/")?saved[v.slice(6)]:catalog.templates.find(t=>t.code===v).plan);
        });
        source.setAttribute("aria-label","选择模板");
        top.append(source,button("冻结当前配置",()=>load({...catalog.templates[0].plan,base:freeze(),sweep:{},name:"当前配置试跑"})),
            button("空白计划",()=>load({...catalog.templates[0].plan,name:"新测试",base:{},sweep:{}})),
            button("导入 JSON",()=>upload.click()),upload,
            button("导出 JSON",()=>{if(!editorError)download("plan",draft);}),
            button("保存模板",async()=>{
                try{
                    if(editorError)throw Error(editorError);
                    await request("preview",draft);
                    if(Object.hasOwn(saved,draft.name)&&!confirm("覆盖同名本地模板？"))return;
                    localStorage.setItem("tileflow.testing.plans.v1",JSON.stringify({...saved,[draft.name]:draft}));
                    message.textContent="已保存到此浏览器。";custom();
                }catch(e){fail(e);}
            }));
        const switcher=button(mode==="form"?"编辑 JSON":"返回表单",async()=>{
            try{
                if(editorError)throw Error(editorError);
                if(mode==="json")await request("preview",draft);
                mode=mode==="form"?"json":"form";custom();
            }catch(e){fail(e);}
        },"tc-link");
        top.append(switcher);
        host.replaceChildren(top,layout);layout.append(editor,aside);
        const start=button("启动隔离测试",async()=>{
            start.disabled=true;
            try{
                const result=await request("run",draft);
                currentRun=result.id;open("records");
            }catch(e){fail(e);refresh();}
        },"tc-primary");
        function refresh(){
            if(mode==="form")editorError=editor.querySelector("[aria-invalid=true]")?"请修正标记的参数。":"";
            const token=++revision;
            clearTimeout(pending); start.disabled=true;
            aside.replaceChildren(node("h2","","测试矩阵"),node("p","muted","正在校验…"),start);
            pending=setTimeout(async()=>{
                try{
                    if(editorError)throw Error(editorError);
                    if(!draft||typeof draft!=="object"||Array.isArray(draft))throw Error("JSON 计划必须是对象。");
                    const matrix=await request("preview",draft);
                    if(token!==revision)return;
                    const vars=matrix.variables;
                    aside.replaceChildren(heading("测试矩阵",matrix.rows.length+" 组 × "+matrix.execution.repetitions+" 轮 · 共 "+matrix.jobs+" 份作业"),
                        node("p","tc-note",vars.length?"变量　"+vars.map(k=>labels[k]||k).join(" × "):"固定配置 · 无对照变量"),
                        table(["方案",...vars.map(k=>labels[k]||k),"作业","估算 MiB"],matrix.rows.map(r=>[r.id,...vars.map(k=>format(r.values[k])),r.jobs,r.estimatedMiB])));
                    const fixed=section("查看控制变量与成本");
                    fixed.append(table(["参数","值"],matrix.controls.map(k=>[labels[k]||k,format(matrix.rows[0].values[k])])),
                        node("p","muted","串行执行。各组超时合计 "+matrix.timeoutSeconds+" 秒，镜像估算按未压缩负载计算。"));
                    aside.append(fixed);
                    for(const text of matrix.warnings)aside.append(node("p","tc-warning",text));
                    aside.append(start,node("p","muted","独立运行目录、用户和镜像。测试与业务共享宿主机资源。"));
                    start.disabled=false;
                }catch(e){
                    if(token!==revision)return;
                    aside.replaceChildren(node("h2","","无法启动"),node("p","tc-error",e.message));
                    const adjust=mode==="form"&&adaptation(draft);
                    if(adjust)aside.append(adjust);
                    aside.append(start);
                }
            },230);
        }
        if(mode==="json"){
            jsonEditor=node("textarea","tc-json");jsonEditor.spellcheck=false;
            jsonEditor.setAttribute("aria-label","JSON 测试计划");
            jsonEditor.value=JSON.stringify(draft,null,2);
            jsonEditor.oninput=()=>{
                try{draft=JSON.parse(jsonEditor.value);editorError="";}catch(e){editorError=e.message;}
                refresh();
            };
            editor.append(jsonEditor);refresh();return;
        }
        draft.base??={};draft.sweep??={};
        draft.workload={...defaultWork,...draft.workload};
        draft.execution={repetitions:3,order:"rotate",timeout:300,sampleMs:100,verifyPixels:true,failure:"stop",...draft.execution};
        draft.objective={primary:"balanced",threshold:.95,constraints:{pixelErrors:0},...draft.objective};
        draft.fault={count:0,delayMs:0,afterMs:0,...draft.fault};
        draft.design??=Object.keys(draft.sweep).length>1?"full":"single";
        const info=node("div","tc-fields");
        info.append(label("测试名称",input(draft.name,v=>{draft.name=v;refresh();})),
            label("对照方式",select([["single","单因素"],["full","全组合"],["scenarios","指定方案"]],draft.design,v=>{
                draft.design=v;
                if(v==="scenarios"){
                    draft.scenarios??=[{workers:2},{workers:4}];draft.sweep={};
                }else delete draft.scenarios;
                custom();
            })));
        editor.append(info);
        if(draft.design==="scenarios"){
            const scenario=section("指定方案 · 每行覆盖相应的固定参数",true);
            const render=()=>{
                scenario.querySelectorAll("div").forEach(b=>b.remove());
                draft.scenarios.forEach((row,i)=>{
                    const item=node("div","tc-buttons");
                    const field=input(JSON.stringify(row),v=>{
                        try{draft.scenarios[i]=JSON.parse(v);field.removeAttribute("aria-invalid");}
                        catch{field.setAttribute("aria-invalid","true");}refresh();
                    });
                    field.setAttribute("aria-label","方案 "+(i+1));
                    item.append(node("span","","方案 "+(i+1)),field,button("移除",()=>{draft.scenarios.splice(i,1);render();refresh();}));
                    scenario.append(item);
                });
            };
            scenario.append(button("添加方案",()=>{draft.scenarios.push({});render();refresh();}));
            render();editor.append(scenario);
        }
        const config=section("01　系统配置",true), more=section("更多资源与准入参数");
        const body=node("div","tc-params");
        const current=freeze();
        function param(parent,key,target,choices,range,fieldKey=key){
            const line=node("div","tc-param");
            let state=key in draft.sweep?"sweep":fieldKey in target?"fixed":"auto";
            const title=labels[key]||key;
            const states=[["fixed","固定值"]];
            if(draft.design!=="scenarios")states.push(["sweep","对照"]);
            if(target===draft.base){
                states.push(["auto","自动 / 默认"]);
                if(current[key]!=null)states.push(["inherit","继承当前值"]);
            }
            const control=select(states,state,v=>{
                const last=target[fieldKey]??draft.sweep[key]?.[0]??current[key]??choices?.[0]??range?.[0]??0;
                state=v;delete draft.sweep[key];
                if(v==="auto")delete target[fieldKey];
                else if(v==="inherit")target[fieldKey]=current[key];
                else if(v==="sweep")draft.sweep[key]=[last];
                else target[fieldKey]=last;
                if(key==="layout"&&v==="auto")return clearShape();
                if(key==="layout"&&v==="fixed"&&target.layout==="side"){
                    target.side??=128;
                    custom();return;
                }
                draw();refresh();
            });
            function clearShape(){
                for(const k of ["cols","rows","side"]){delete draft.base[k];delete draft.sweep[k];}
                custom();
            }
            control.setAttribute("aria-label",title+" 控制方式");
            const draw=()=>{
                let field;
                if(state==="sweep"){
                    field=input(draft.sweep[key].join(", "),v=>{
                        const parts=v.split(/[,，、]/).map(x=>x.trim());
                        draft.sweep[key]=parts.map(x=>range&&x!==""?Number(x):x);refresh();
                    });
                    field.placeholder=choices?.join(", ")||"用逗号分隔";
                    field.title=field.placeholder;
                }else if(state==="auto"||state==="inherit"){
                    field=node("span","muted",state==="inherit"?format(target[fieldKey]):"由启动器决定");
                }else if(choices){
                    field=select(choices.map(v=>[v,key==="backend"?v.toUpperCase():key==="layout"&&v==="side"?"固定边长":labels[v]||v]),target[fieldKey],v=>{
                        target[fieldKey]=v;
                        if(key==="layout"){
                            if(v==="grid"){delete draft.base.side;delete draft.sweep.side;draft.base.cols??=2;draft.base.rows??=2;}
                            if(v==="side"){delete draft.base.cols;delete draft.base.rows;delete draft.sweep.cols;delete draft.sweep.rows;draft.base.side??=128;}
                            custom();return;
                        }
                        refresh();
                    });
                }else{
                    field=input(target[fieldKey],v=>{target[fieldKey]=v;refresh();},"number");
                    if(range)[field.min,field.max]=range;
                }
                field.setAttribute("aria-label",title+" 参数值");
                line.replaceChildren(node("span","",title),control,field);
            };
            draw();parent.append(line);
        }
        for(const key of [...new Set([...groups,...Object.keys(catalog.ranges),...Object.keys(catalog.choices)])]){
            if(["cols","rows"].includes(key)&&draft.base.layout!=="grid"&&!(key in draft.sweep))continue;
            if(key==="side"&&draft.base.layout==="grid")continue;
            param(groups.includes(key)?body:more,key,draft.base,catalog.choices[key],catalog.ranges[key]);
        }
        config.append(body,more);editor.append(config);
        const w=draft.workload, exe=draft.execution, obj=draft.objective, fault=draft.fault;
        const workload=section("02　工作负载",true),fields=node("div","tc-fields");
        const num=(target,k)=>input(target[k],v=>{target[k]=v;refresh();},"number");
        const pick=(target,k,choices)=>select(choices,target[k],v=>{target[k]=v;refresh();});
        fields.append(label("样本集",pick(w,"dataset",["Natural120-v1","Kodak24-v1"])),
            label("选图",pick(w,"selection",[["sequence","顺序"],["shuffle","随机"],["repeat","重复首张"]])),
            label("宽度 px",num(w.resolution,0)),label("高度 px",num(w.resolution,1)),label("随机种子",num(w,"seed")),
            label("到达方式",select(arrival,w.arrival,v=>{
                w.arrival=v;
                for(const k of ["rate","thinkMs","batchSize","periodMs"])delete draft.sweep[k];
                custom();
            })));
        workload.append(fields);
        param(workload,"operation",w,operations.map(o=>o[0]));
        for(const k of ["users","jobsPerUser","urgentRatio",...({"closed-loop":["thinkMs"],periodic:["batchSize","periodMs"],
            "fixed-rate":["rate"],random:["rate"]}[w.arrival]||[])])param(workload,k,w,null,[0,1e6]);
        const faults=section("03　故障与异常");
        faults.append(node("p","muted","仅中断测试实例当前忙碌的计算进程。次数为 0 时不注入。"));
        param(faults,"faultCount",fault,null,[0,4],"count");
        const faultfields=node("div","tc-fields");
        faultfields.append(label("观察延时 ms",num(fault,"delayMs")),label("最早触发 ms",num(fault,"afterMs")));faults.append(faultfields);
        const stats=section("04　执行与统计"),execution=node("div","tc-fields");
        execution.append(label("重复轮次",num(exe,"repetitions")),label("顺序",pick(exe,"order",[["rotate","轮换"],["random","随机"],["fixed","固定"]])),
            label("每组超时 s",num(exe,"timeout")),label("内存采样 ms",num(exe,"sampleMs")),
            label("失败时",pick(exe,"failure",[["stop","停止"],["continue","继续"]])),
            label("逐像素校验",select([["true","开启"],["false","关闭"]],exe.verifyPixels,v=>{exe.verifyPixels=v==="true";refresh();})));
        stats.append(execution);
        const goal=section("05　优化目标与业务约束"),limits=node("div","tc-fields");
        limits.append(label("优化目标",pick(obj,"primary",goals)),label("均衡阈值 0–1",num(obj,"threshold")));
        for(const [key,title] of [["memory","峰值内存 ≤ MiB"],["p95","P95 ≤ ms"],["throughput","吞吐 ≥ 张/秒"],["wait","普通等待 ≤ ms"]]){
            limits.append(label(title,input(obj.constraints[key],v=>{
                if(Number.isNaN(v))delete obj.constraints[key];else obj.constraints[key]=v;
                refresh();
            },"number")));
        }
        goal.append(limits,node("p","muted","逐轮检查约束，按中位数排序。均衡模式在达到阈值后优先节省内存，再比较 CPU 时间。"));
        editor.append(workload,faults,stats,goal);
        refresh();
    }
    async function records(){
        const token=revision;
        const result=await request("records");
        if(token!==revision)return;
        currentRun=result.records.find(r=>r.id===currentRun)?.id||result.records[0]?.id;
        const list=node("div","tc-list"), layout=node("div","tc-layout"), sheet=node("article","tc-sheet");
        list.append(node("h3","","本机记录"));
        for(const r of result.records){
            const b=button("",()=>{currentRun=r.id;open("records");});
            b.setAttribute("aria-pressed",String(r.id===currentRun));
            b.append(node("b","",r.name),node("small","",labels[r.status]+" · "+new Date(r.created*1000).toLocaleString("zh-CN",{hour12:false})));
            list.append(b);
        }
        list.append(button("查看基础验收记录 ↗",()=>el("runLab").click(),"tc-link"));
        layout.append(list,sheet);
        if(!currentRun){
            sheet.append(heading("尚无本机测试","从标准模板或自定义计划启动，结果保存在本机。"),button("新建测试",()=>open("custom")));
        }else{
            const data=await request("records/"+currentRun);
            if(token!==revision)return;
            report(sheet,data,system,load,result.records,fail);
        }
        host.replaceChildren(layout);
        if((result.active?.startsWith("matrix-")||result.records.some(r=>r.status==="running"))&&tab==="records")tick=setTimeout(()=>{
            if(!panel.hidden&&token===revision)records().catch(fail);
        },1800);
    }
});
