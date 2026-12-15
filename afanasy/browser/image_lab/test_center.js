"use strict";
document.addEventListener("DOMContentLoaded", () => {
    const panel=el("presetPanel"), nav=panel.querySelector(".lab-tabs");
    const {libraryAction,restoreList,node,button,table,download,bars,report,labels,format,request}=window.TestReport;
    let tab="templates", catalog, system, draft, selected="T01", mode="form", currentRun, tick, revision=0;
    let pending, jsonEditor, editorError="";
    const host=node("div","tc"), message=node("p","tc-message"), tabs={};
    const hardware=node("span","tc-hardware");
    message.setAttribute("role","status");
    nav.after(message,host);
    for(const [key,label] of [["templates","预设测试"],["custom","自定义测试"],["records","测试记录"],["cases","历史回放"]]){
        tabs[key]=button(label,()=>open(key));
        tabs[key].id="tc-"+key;
        uiIcon(tabs[key],key==="custom"?"settings":key);
        nav.append(tabs[key]);
    }
    nav.append(hardware);

    function singlePlan(group){
        const check=catalog.templates.find(t=>t.code===(group.parent||group.code)).checks.find(c=>c.id===group.check);
        return {version:1,name:check.title,category:"special",special:check.id};
    }
    function checkDetails(box,check){
        box.append(node("h2","",check.title),window.helpNote("测试场景",check.scenario),
            window.helpNote("通过条件",check.expected));
    }
    function highlight(key){
        tab=key;
        hardware.hidden=key==="cases";
        clearTimeout(tick);
        clearTimeout(pending);
        revision++;
        message.textContent="";
        message.classList.remove("tc-success");
        Object.entries(tabs).forEach(([id,b])=>b.setAttribute("aria-pressed",String(id===key)));
        window.TestReplay.stop();
    }
    window.openLab=()=>open(tab);
    const fail=e=>{message.classList.remove("tc-success");message.textContent=e.message;};
    async function open(key,group){
        highlight(key);
        if(key==="cases"){
            const token=revision;
            return window.TestReplay.show(host,group,()=>token===revision,()=>open("records"),
                id=>{currentRun=id;open("records");},()=>open("cases"));
        }
        const requestId=revision;
        try{
            if(!catalog)host.textContent="正在读取本机配置…";
            const [data,settings]=await Promise.all([key==="records"&&catalog||request("catalog"),api("settings/system")]);
            if(requestId!==revision)return;
            if(data.workspaceVersion!==4||!Array.isArray(data.groups)||!data.templates.every(t=>Array.isArray(t.checks))){
                host.replaceChildren();
                throw Error("测试服务版本与页面不一致，请更新后端服务后刷新页面。");
            }
            catalog=data; system=settings;
            const hidden=new Set(data.deleted?.map(g=>g.code));
            catalog.available=data.templates.filter(t=>!hidden.has(t.code));
            for(const t of data.templates){
                t.checks=t.checks.filter(c=>!hidden.has("check-"+c.id));
            }
            if(key==="custom"&&(!Array.isArray(data.datasets)||!data.datasets.length)){
                // Older servers only advertise the dataset of each preset.
                const known=[...new Set(data.templates.map(t=>t.plan?.workload?.dataset).filter(Boolean))];
                if(!known.length)throw Error("测试服务未提供样本集，请更新 Web 服务并刷新页面。");
                catalog={...data,datasets:known};
                message.textContent="测试服务版本较旧，仅显示预设中的样本集。请更新 Web 服务并刷新页面。";
            }
            const hw=catalog.hardware;
            hardware.textContent=hw.cpu+" 组 CPU · "+hw.logical+" 逻辑 CPU · "+hw.available+" MiB 可用 · "+(hw.cuda?"CUDA 可用":"CPU");
            host.replaceChildren();
            if(key==="templates")templates();
            if(key==="custom"){
                if(!draft){
                    const first=catalog.available[0];
                    draft=first?structuredClone(first.plan):{...structuredClone(catalog.templates[0].plan),category:"custom",name:"新测试",checks:[]};
                }
                custom();
            }
            if(key==="records")await records();
        }catch(e){fail(e);}
    }
    function load(plan){
        draft=structuredClone(plan);
        const source=catalog?.templates.find(t=>t.plan===plan||t.plan.name===plan.name);
        if(!draft.category){
            const keys=Object.keys(draft.sweep||{});
            const byFactor=keys.length===1&&catalog?.templates.find(t=>keys[0] in t.plan.sweep);
            draft.category=source?.code||byFactor?.code||"custom";
        }
        mode="form";editorError="";
        open("custom");
    }
    function select(values,chosen,change){
        if(!Array.isArray(values))throw Error("测试配置选项缺失，请刷新页面并检查 Web 服务版本。");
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
    function section(name,expanded=false,meta,icon){
        const box=node("details","tc-section");
        const title=uiHeading("summary",name,meta);
        uiIcon(title,icon);
        box.open=expanded;box.append(title);
        return box;
    }
    function heading(title,detail,meta){
        const h=node("div","tc-title");
        h.append(uiHeading("h2",title,meta),node("p","muted",detail));return h;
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
            button("采用调整并预览",()=>load({...plan,base,name:plan.name+"（本机适配）"})));
        return box;
    }
    const coreSpecs={
        T10:["frames","页框数量",3,1,8,"FIFO / LRU / Clock / OPT","缺页次数、写回次数、耗时"],
        T11:["blocks","缓存块数",2,1,4,"LRU / FIFO / Clock","命中次数、磁盘读取、耗时"],
        T12:["sizeMiB","镜像容量 MiB",32,16,128,"16 / 32 / 64 MiB","备份与恢复耗时、一致性"],
        T13:["point","服务中断点","all",0,0,"计算中 / 确认前 / 拼图前","保留块、重算块、恢复耗时"],
        T14:["pairs","每档请求对数（偶数）",24,4,200,"银行家 / 检测回退 × 0%、50%、100% 反向申请","请求吞吐、申请 P95、暂缓、解除与重试"]
    };
    function coreForm(template,editor,refresh){
        const [key,title,initial,min,max,compare,metrics]=coreSpecs[template.code];
        const sectionBox=section("核心实验",true,template.plan.name,"report"),fields=node("div","tc-fields");
        const exe=draft.execution??={};
        const number=(name,value,lo,hi,change)=>{
            const field=input(value,change,"number");
            Object.assign(field,{min:lo,max:hi,step:1});return label(name,field);
        };
        const update=v=>{draft.experiment={[key]:v};refresh();};
        const value=draft.experiment?.[key]??initial;
        fields.append(label("测试名称",input(draft.name,v=>{draft.name=v;refresh();})),
            number("重复轮次",exe.repetitions??3,1,10,v=>{exe.repetitions=v;refresh();}),
            number("每次超时（秒）",exe.timeout??300,10,3600,v=>{exe.timeout=v;refresh();}),
            label("失败处理",select([["stop","立即停止"],["continue","继续下一次"]],exe.failure||"stop",v=>{exe.failure=v;refresh();})));
        if(key==="point"){
            fields.append(label(title,select([["all","全部三个时点"],["computing","计算中"],
                ["before-confirm","提交确认前"],["before-stitch","拼图前"]],value,update)));
        }else{
            const slider=number(title,value,min,max,update);
            if(key==="sizeMiB"){
                slider.hidden=draft.experiment?.sizeMiB==null;
                fields.append(label("容量方案",select([["compare","16 / 32 / 64 MiB 对照"],["fixed","固定容量"]],
                    slider.hidden?"compare":"fixed",v=>{
                        if(v==="compare")delete draft.experiment;else draft.experiment={sizeMiB:initial};
                        custom();
                    })));
            }
            fields.append(slider);
        }
        sectionBox.append(fields,window.helpNote("每轮验证",template.checks[0].expected));
        editor.append(heading(template.plan.name,template.question),sectionBox,window.helpNote("测量指标",metrics));
        refresh();
    }
    function templates(baseline=false){
        const list=node("div","tc-list"), box=node("article","tc-sheet"), layout=node("div","tc-layout");
        list.append(node("h3","","测试目的与功能类别"));
        if(catalog.deleted?.length)list.append(restoreList("presets",catalog.deleted,()=>open("templates")));
        const group=catalog.groups.find(g=>g.code===selected)||catalog.groups[0];
        if(!group){
            box.append(node("h2","","暂无预设"));
            layout.append(list,box);host.append(layout);return;
        }
        selected=group.code;
        window.TestReplay.classified(list,catalog.groups,selected,(parent,g)=>{
            const b=button("",()=>{
                selected=g.code;host.replaceChildren();templates();
            });
            b.append(node("span","",g.title));
            b.setAttribute("aria-pressed",String(g===group));parent.append(b);
        });
        const header=node("div","tc-line");
        header.append(node("span","muted",group.purpose+" / "+group.topic),
            libraryAction("presets",group.code,"删除预设","从本服务器删除预设「"+group.title+"」？已有记录和回放保留，可在已删除的预设中恢复。",()=>{
                if(draft?.category===group.code||group.check&&draft?.special===group.check)draft=null;
                return open("templates");
            }));
        box.append(header);
        const item=catalog.templates.find(t=>t.code===(group.parent||selected));
        if(group.parent){
            const plan=singlePlan(group), actions=node("div","tc-buttons");
            checkDetails(box,item.checks.find(c=>c.id===group.check));
            actions.append(button("单项运行",()=>load(plan),"tc-primary"));
            if(catalog.available.includes(item))actions.append(button("加入「"+item.plan.name+"」并修改",()=>load({...item.plan,checks:[group.check]})));
            actions.append(button("查看历史案例 ↗",()=>open("cases",selected)));
            box.append(actions);layout.append(list,box);host.append(layout);return;
        }
        const {code,question}=item;
        const plan=baseline?item.baseline:item.plan;
        const work=plan.workload, base=plan.base;
        const title=node("div","tc-line");
        const headingBox=node("div","tc-title"), name=uiHeading("h2",plan.name);
        if(item.core){
            const spec=coreSpecs[code],check=item.checks[0];
            headingBox.append(name,node("p","muted",question));
            title.append(headingBox,button("配置并运行",()=>load(plan),"tc-primary"));
            box.append(title,uiHeading("h3","对照条件","每轮独立运行"),node("p","tc-values",spec[5]),
                window.helpNote("测量指标",spec[6]),window.helpNote("实验过程",check.scenario),
                window.helpNote("通过条件",check.expected),window.helpNote("收录要求","默认三轮，只执行本项实验。每轮验证通过并保存完整数据后可收录。"));
            const actions=node("div","tc-buttons");
            actions.append(button("单项运行",()=>load(singlePlan(group))),button("查看历史案例 ↗",()=>open("cases",code)),button("导出计划",()=>download(plan.name,plan)));
            box.append(actions);layout.append(list,box);host.append(layout);return;
        }
        headingBox.append(name,window.testInfo(name,question,[work.dataset]));
        title.append(headingBox,
                     button("修改并进入自定义测试",()=>load(plan),"tc-primary"));
        const facts=node("dl","tc-facts");
        const counts=work.assignments?[work.assignments.flat().length]:
            (plan.sweep.users||[work.users]).map(n=>n*work.jobsPerUser);
        for(const [k,v] of [["测试资源",base.cpu+" 组 CPU / "+base.memory+" MiB 内存"],
            ["每轮图片",counts.join(" / ")+ " 张，每张 "+work.resolution.join(" × ")+" 像素"],["工作负载",(plan.sweep.users?.join(" / ")||work.users)+" 人 × "+work.jobsPerUser+" 张"],
            ["算子",window.TestReport.operationLabel(work)],["到达方式",labels[work.arrival]],["重复",plan.execution.repetitions+" 轮，轮换执行"]]){
            const block=node("div");block.append(node("dt","",k),node("dd","",v));facts.append(block);
        }
        const controls=node("div","tc-buttons");
        controls.append(button("查看 "+work.dataset+" 图片",()=>window.openDatasetGallery(work.dataset)),button("查看历史案例 ↗",()=>open("cases",code)),button("导出计划",()=>download(plan.name,plan)));
        const variable=Object.keys(plan.sweep)[0];
        box.append(title);
        if(item.baseline){
            const choices=node("div","tc-buttons");
            for(const [value,text] of [[false,"五算子混合"],[true,"高斯基线"]]){
                const choice=button(text,()=>{host.replaceChildren();templates(value);});
                choice.setAttribute("aria-pressed",String(value===baseline));choices.append(choice);
            }
            box.append(choices);
        }
        box.append(facts);
        if(variable)box.append(uiHeading("h3","对照变量",labels[variable]),
            node("p","tc-values",plan.sweep[variable].map(format).join("　 /　 ")));
        box.append(controls);
        box.append(node("h3","","功能验证"),window.helpNote("验证范围","每轮核对作业受理、图块提交和成品。可另选下列功能验证，默认不追加，选择后在矩阵结束时单独运行一次。"));
        for(const check of item.checks){
            const part=section(check.title);
            part.append(window.helpNote("测试场景与预期",check.scenario+" "+check.expected));box.append(part);
        }
        if(code==="T07"){
            const demo=section("手动演示",false,"主工作台","workbench");
            demo.append(window.helpNote("演示步骤","向当前服务器提交一份鹦鹉样图作业，自行选择终止时机。自动重派验证在隔离测试中执行。"),
                button("启动样图演示",window.startRecoveryDemo));
            box.append(demo);
        }
        const adjustment=adaptation(plan);
        if(adjustment)box.append(adjustment);
        box.append(window.helpNote("回放与收录",plan.fault.delayMs?"启用观察延时以核验故障与重派。本组不参与性能推荐。":
            "在测试记录中回放每轮结果。每个方案至少完成三轮并通过逐像素校验后，可手动加入案例库。"));
        layout.append(list,box);host.append(layout);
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
        const source=select([["","从模板创建…"],...catalog.available.map(t=>[t.code,t.plan.name]),
            ...catalog.groups.filter(g=>g.check).map(g=>["single/"+g.code,g.topic+" / "+singlePlan(g).name]),
            ...Object.keys(saved).map(k=>["saved/"+k,"已保存的 "+k])],"",v=>{
            if(v.startsWith("single/"))return load(singlePlan(catalog.groups.find(g=>g.code===v.slice(7))));
            if(v)load(v.startsWith("saved/")?saved[v.slice(6)]:catalog.templates.find(t=>t.code===v).plan);
        });
        source.setAttribute("aria-label","选择模板");
        top.append(source,button("冻结当前配置",()=>load({...catalog.templates[0].plan,base:freeze(),category:"custom",sweep:{},name:"当前配置试跑"})),
            button("空白计划",()=>load({...catalog.templates[0].plan,category:"custom",name:"新测试",base:{},sweep:{}})),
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
        const advanced=section("计划工具",mode==="json"), tools=node("div","tc-buttons");
        tools.append(...Array.from(top.children).slice(1),switcher);
        advanced.append(tools);
        if(Object.keys(saved).length){
            const local=node("details","tc-restore");
            local.append(node("summary","","本地模板 · "+Object.keys(saved).length));
            for(const name of Object.keys(saved)){
                const row=node("div","tc-line");
                row.append(node("span","",name),button("删除模板",()=>{
                    if(!confirm("从此浏览器删除模板「"+name+"」？当前编辑内容保留。"))return;
                    const plans=JSON.parse(localStorage.getItem("tileflow.testing.plans.v1")||"{}");
                    delete plans[name];
                    localStorage.setItem("tileflow.testing.plans.v1",JSON.stringify(plans));
                    custom();
                },"tc-delete"));
                local.append(row);
            }
            advanced.append(local);
        }
        top.append(advanced);
        host.replaceChildren(top,layout);layout.append(editor,aside);
        const start=button("启动测试并回放 ↗",async()=>{
            start.disabled=true;
            const popup=window.open("about:blank","_blank","popup,width=1220,height=850,resizable,scrollbars");
            if(popup){popup.opener=null;popup.document.title="正在启动测试";popup.document.body.textContent="正在创建独立测试实例…";}
            try{
                const result=await request("run",draft);
                if(popup&&!popup.closed)popup.location.replace(window.TestReplay.observerUrl("run",result.id));
                currentRun=result.id;await open("records");
                if(!popup)message.textContent="浏览器阻止了弹窗，可从测试记录点击「新窗口回放」打开。";
            }catch(e){if(popup&&!popup.closed)popup.close();fail(e);refresh();}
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
                    if(matrix.single){
                        aside.replaceChildren(heading("单项验证","固定场景，运行一次"),start);
                        start.disabled=false;return;
                    }
                    if(matrix.core){
                        const rows=matrix.checks.map(c=>[c.rep,c.title.split(" · ").at(-1),Object.values(c.options).join(" / ")]);
                        aside.replaceChildren(heading("核心实验",matrix.execution.repetitions+" 轮 · 共 "+matrix.trials+" 次独立运行"),
                            table(["轮次","验证项目",coreSpecs[draft.category][1]],rows),
                            window.helpNote("运行环境","串行运行，每次单独分配进程和目录。超时上限合计 "+matrix.timeoutSeconds+" 秒。"));
                        for(const text of matrix.warnings)aside.append(node("p","tc-warning",text));
                        start.disabled=false;aside.append(start);return;
                    }
                    const vars=matrix.variables;
                    aside.replaceChildren(heading("测试矩阵",matrix.rows.length+" 组 × "+matrix.execution.repetitions+" 轮，共 "+matrix.jobs+" 份作业"),
                        node("p","tc-note",vars.length?"变量　"+vars.map(k=>labels[k]||k).join(" × "):"固定配置，无对照变量"),
                        table(["方案",...vars.map(k=>labels[k]||k),"作业","估算 MiB"],matrix.rows.map(r=>[r.id,...vars.map(k=>format(r.values[k])),r.jobs,r.estimatedMiB])));
                    if(matrix.rows[0].operationCounts){
                        const ops=operations.filter(([op])=>matrix.rows.some(r=>r.operationCounts[op]));
                        aside.append(uiHeading("h3","每轮算子分配","张"),table(["方案",...ops.map(([,name])=>name)],
                            matrix.rows.map(r=>[r.id,...ops.map(([op])=>r.operationCounts[op]||0)])));
                    }
                    if(matrix.checks.length)aside.append(window.helpNote("功能验证","矩阵完成后另跑"+matrix.checks.map(c=>c.title).join("、")+"。不计入矩阵作业数和性能统计。"));
                    const fixed=section("查看控制变量与成本");
                    fixed.append(table(["参数","值"],matrix.controls.map(k=>[labels[k]||k,k==="operationWeights"?
                        window.TestReport.operationLabel(matrix.rows[0].workload):format(matrix.rows[0].values[k])])),
                        window.helpNote("成本估算","串行执行。各组超时合计 "+matrix.timeoutSeconds+" 秒，镜像估算按未压缩负载计算。"));
                    aside.append(fixed);
                    for(const text of matrix.warnings)aside.append(node("p","tc-warning",text));
                    aside.append(start,window.helpNote("测试环境","每组独立创建 manager (testing) 和 client0 起的测试账号、服务与镜像。新窗口可回看已录制的进度，测试完成后可回放全程。"));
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
        if(draft.category==="special"){
            const group=catalog.groups.find(g=>g.check===draft.special);
            if(group){
                const t=catalog.templates.find(t=>t.code===(group.parent||group.code));
                editor.append(node("p","muted",group.purpose+" / "+group.topic));
                checkDetails(editor,t.checks.find(c=>c.id===group.check));
                if(catalog.available.includes(t))editor.append(button("配置「"+t.plan.name+"」",()=>load(group.parent?{...t.plan,checks:[group.check]}:t.plan)));
            }
            refresh();return;
        }
        const core=catalog.templates.find(t=>t.code===draft.category&&t.core);
        if(core){coreForm(core,editor,refresh);return;}
        draft.base??={};draft.sweep??={};
        draft.workload={...defaultWork,...draft.workload};
        if(draft.workload.operationWeights)delete draft.workload.operation;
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
        const category=node("div","tc-category"), caption=node("div");
        const field=select([["custom","自定义与多因素"],...catalog.available.map(t=>[t.code,t.plan.name])],
            draft.category||"custom",v=>{if(coreSpecs[v])return load(catalog.templates.find(t=>t.code===v).plan);draft.category=v;draft.checks=[];delete draft.experiment;custom();});
        field.id="tc-category";
        const categoryLabel=node("label","","关联模板");
        categoryLabel.htmlFor=field.id;
        caption.append(categoryLabel);
        category.append(caption,field);
        info.append(category);
        editor.append(info);
        const template=catalog.templates.find(t=>t.code===draft.category);
        if(template)editor.append(node("p","muted",classification({category:template.code})),
            window.testInfo(caption,template.question,[template.plan.workload.dataset]));
        if(template?.checks?.length){
            const group=section("附加验证",true,"可选 · 每份计划一次","report");
            for(const c of template.checks){
                const field=node("input");field.type="checkbox";
                field.checked=(draft.checks??template.defaultChecks??[]).includes(c.id);
                field.value=c.id;
                field.onchange=()=>{
                    draft.checks=Array.from(group.querySelectorAll("input:checked"),x=>x.value);
                    refresh();
                };
                const line=node("label");line.append(field,document.createTextNode(" "+c.title));
                group.append(line,window.helpNote("预期结果",c.expected));
            }
            editor.append(group);
        }
        if(draft.design==="scenarios"){
            const scenario=section("指定方案",true,"每行覆盖对应的固定参数","templates");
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
        const config=section("系统配置",Object.keys(draft.sweep).some(k=>groups.includes(k)),null,"settings"), more=section("更多资源与准入参数");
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
        config.append(body,more);
        const w=draft.workload, exe=draft.execution, obj=draft.objective, fault=draft.fault;
        const workload=section("作业分配",true,null,"workload"),fields=node("div","tc-fields");
        const num=(target,k)=>input(target[k],v=>{target[k]=v;refresh();},"number");
        const pick=(target,k,choices)=>select(choices,target[k],v=>{target[k]=v;refresh();});
        fields.append(label("样本集",pick(w,"dataset",catalog.datasets)),
            label("选图",pick(w,"selection",[["sequence","顺序"],["shuffle","随机"],["repeat","重复首张"]])),
            label("宽度 px",num(w.resolution,0)),label("高度 px",num(w.resolution,1)),label("随机种子",num(w,"seed")),
            label("到达方式",select(arrival,w.arrival,v=>{
                w.arrival=v;
                for(const k of ["rate","thinkMs","batchSize","periodMs"])delete draft.sweep[k];
                custom();
            })));
        workload.append(fields,button("查看所选样本集图片",()=>window.openDatasetGallery(w.dataset)));
        const fixedUsers=["users","jobsPerUser","operation","urgentRatio"];
        const factors=fixedUsers.filter(k=>k in draft.sweep||draft.scenarios?.some(row=>k in row));
        const profiles=Array.isArray(w.assignments);
        const equal=operations.every(([op])=>w.operationWeights?.[op]===1);
        const distribution=profiles?"individual":w.operationWeights?(equal?"equal":"weighted"):"shared";
        const modes=[["shared","单一算子"],["individual","逐用户安排作业"]];
        if(catalog.operationWeights)modes.splice(1,0,["equal","五算子等比例混合"],["weighted","自定义算子权重"]);
        else workload.append(node("p","tc-warning","当前 Web 服务未启用混合算子，请更新服务后刷新页面。"));
        const modeSwitch=select(modes,distribution,v=>{
            if(profiles&&!confirm("切换分配方式将清除逐作业安排，是否继续？")){
                modeSwitch.value=distribution;return;
            }
            if(["equal","weighted"].includes(v)&&factors.includes("operation")){
                if(draft.design==="scenarios"||!confirm("混合负载需要取消单算子对照，是否继续？")){
                    modeSwitch.value=distribution;return;
                }
                delete draft.sweep.operation;
            }
            if(v==="individual"){
                if(factors.length){
                    if(draft.design==="scenarios"||!confirm("逐用户安排需要固定 "+factors.map(k=>labels[k]).join("、")+"。是否取消这些对照？")){
                        modeSwitch.value=distribution;return;
                    }
                    for(const k of factors){w[k]=draft.sweep[k][0];delete draft.sweep[k];}
                }
                delete w.operationWeights;
                w.operation??="gaussian";
                const users=Math.max(1,Math.min(32,Math.trunc(w.users)||1));
                const count=Math.max(1,Math.min(Math.trunc(w.jobsPerUser)||1,120,Math.floor(240/users)));
                w.users=users;
                w.assignments=Array.from({length:users},(_,i)=>Array.from({length:count},(_,j)=>({
                    operation:w.operation,priority:(j*users+i)<Math.round(w.urgentRatio*users*count)?"high":"normal"
                })));
            }else{
                delete w.assignments;
                if(v==="shared")delete w.operationWeights;
                else w.operationWeights=Object.fromEntries(operations.map(([op],i)=>[op,v==="equal"?1:[1,1,3,2,3][i]]));
            }
            custom();
        });
        fields.prepend(label("分配方式",modeSwitch));
        if(!profiles){
            if(!w.operationWeights)param(workload,"operation",w,operations.map(o=>o[0]));
            else{
                if(distribution==="weighted"){
                    const weights=node("div","tc-fields");
                    for(const [op,name] of operations){
                        const field=input(w.operationWeights[op]??0,n=>{w.operationWeights[op]=n;refresh();},"number");
                        field.min=0;field.max=10000;field.step=1;
                        weights.append(label(name+"权重",field));
                    }
                    workload.append(weights);
                }
                workload.append(window.helpNote("算子分配", (distribution==="equal"?"灰度、反色、高斯、Sobel、中值各占 20%。":
                    "使用整数权重，0 表示不参与。至少选择两种算子。")+"每张图执行一个算子，按比例分配整张图片。相同种子和作业数下，各方案使用相同的算子序列。"));
            }
            for(const k of ["users","jobsPerUser","urgentRatio"])param(workload,k,w,null,[0,1e6]);
            workload.append(window.helpNote("逐用户安排","需要为不同用户指定算子或优先级时，选择「逐用户安排作业」。"));
        }else{
            const panel=node("div","tc-assignments");
            const active=node("select"),detail=node("div","tc-job-editor");
            active.setAttribute("aria-label","选择测试用户");
            const makeJob=()=>({operation:w.operation,priority:"normal"});
            function resize(batch,size){
                batch.splice(size);
                while(batch.length<size)batch.push(makeJob());
            }
            function render(i){
                w.users=w.assignments.length;
                const total=w.assignments.reduce((n,jobs)=>n+jobs.length,0);
                const batch=w.assignments[i];
                active.replaceChildren(...w.assignments.map((jobs,j)=>new Option("client"+j+"（"+jobs.length+" 份）",j)));
                active.value=i;
                const add=button("添加用户",()=>{w.assignments.push([makeJob()]);render(w.assignments.length-1);});
                add.disabled=w.users>=32||total>=240;
                const remove=button("移除本用户",()=>{
                    w.assignments.splice(i,1);render(Math.min(i,w.assignments.length-1));
                });remove.disabled=w.users===1;
                const jobs=input(batch.length,()=>{},"number");
                jobs.min=1;jobs.max=Math.min(120,240-total+batch.length);
                jobs.onchange=()=>{if(jobs.validity.valid&&Number.isInteger(jobs.valueAsNumber)){resize(batch,jobs.valueAsNumber);}render(i);};
                const bar=node("div","tc-buttons");bar.append(active,add,remove);
                panel.replaceChildren(node("p","tc-note",w.users+" 个测试用户，共 "+total+" 份作业"),
                    bar,label("client"+i+" 的作业数",jobs),detail);
                detail.replaceChildren();
                batch.forEach((job,k)=>{
                    const line=node("div","tc-job-line");
                    const op=pick(job,"operation",operations),priority=pick(job,"priority",[["normal","普通"],["high","急件"]]);
                    op.setAttribute("aria-label","作业 "+(k+1)+" 算子");
                    priority.setAttribute("aria-label","作业 "+(k+1)+" 优先级");
                    line.append(node("span","","作业 "+(k+1)),op,priority);detail.append(line);
                });
                refresh();
            }
            active.onchange=()=>render(+active.value);
            workload.append(panel);
            render(0);
        }
        for(const k of ({"closed-loop":["thinkMs"],periodic:["batchSize","periodMs"],
            "fixed-rate":["rate"],random:["rate"]}[w.arrival]||[]))param(workload,k,w,null,[0,1e6]);
        const faults=section("故障注入",!!fault.count||!!draft.sweep.faultCount,null,"fault");
        faults.append(window.helpNote("注入规则","仅中断测试实例当前忙碌的计算进程。次数为 0 时不注入。"));
        param(faults,"faultCount",fault,null,[0,4],"count");
        const faultfields=node("div","tc-fields");
        faultfields.append(label("观察延时 ms",num(fault,"delayMs")),label("最早触发 ms",num(fault,"afterMs")));faults.append(faultfields);
        const stats=section("执行统计",false,null,"stats"),execution=node("div","tc-fields");
        execution.append(label("重复轮次",num(exe,"repetitions")),label("顺序",pick(exe,"order",[["rotate","轮换"],["random","随机"],["fixed","固定"]])),
            label("每组超时 s",num(exe,"timeout")),label("内存采样 ms",num(exe,"sampleMs")),
            label("失败时",pick(exe,"failure",[["stop","停止"],["continue","继续"]])),
            label("逐像素校验",select([["true","开启"],["false","关闭"]],exe.verifyPixels,v=>{exe.verifyPixels=v==="true";refresh();})));
        stats.append(execution);
        const goal=section("优化目标",false,"含业务约束","goal"),limits=node("div","tc-fields");
        limits.append(label("优化目标",pick(obj,"primary",goals)),label("均衡阈值 0–1",num(obj,"threshold")));
        for(const [key,title] of [["memory","峰值内存 ≤ MiB"],["p95","P95 ≤ ms"],["throughput","吞吐 ≥ 张/秒"],["wait","普通等待 ≤ ms"]]){
            limits.append(label(title,input(obj.constraints[key],v=>{
                if(Number.isNaN(v))delete obj.constraints[key];else obj.constraints[key]=v;
                refresh();
            },"number")));
        }
        goal.append(limits,window.helpNote("排序规则","逐轮检查约束，按中位数排序。均衡模式在达到阈值后优先节省内存，再比较 CPU 时间。"));
        editor.append(workload,config,faults,stats,goal);
        refresh();
    }
    function classification(record){
        const group=catalog.groups.find(g=>record.special?g.check===record.special:g.code===record.category);
        return group?group.purpose+" / "+group.topic:record.categoryName;
    }
    async function records(){
        const token=revision;
        const result=await request("records");
        if(token!==revision)return;
        currentRun=result.records.find(r=>r.id===currentRun)?.id||result.records[0]?.id;
        const list=node("div","tc-list"), layout=node("div","tc-layout"), sheet=node("article","tc-sheet");
        list.append(uiHeading("h3","测试记录",result.records.length));
        for(const r of result.records){
            const b=button("",()=>{currentRun=r.id;open("records");});
            b.setAttribute("aria-pressed",String(r.id===currentRun));
            b.append(node("span","tc-case-source",classification(r)),
                node("b","",r.name),node("small","","提交人 "+r.operator),node("small","",(r.caseSelected?"已收录 · ":"")+labels[r.status]+" · "+new Date(r.created*1000).toLocaleString("zh-CN",{hour12:false})));
            list.append(b);
        }
        if(!currentRun){
            const actions=node("div","tc-buttons");
            actions.append(button("选择预设测试",()=>open("templates"),"tc-primary"),
                button("自定义测试",()=>open("custom")));
            sheet.classList.add("tc-empty-records");
            sheet.append(node("h2","","暂无测试记录"),actions);
            host.replaceChildren(sheet);
            return;
        }else{
            layout.append(list,sheet);
            const data=await request("records/"+currentRun);
            if(token!==revision)return;
            const {status,report:run}=data;
            const kind=catalog.templates.find(t=>t.code===status.category);
            const meta=uiHeading(node("div","tc-case-source"),classification(status),"提交人 "+status.operator);
            const header=node("div","tc-line");
            header.append(meta);
            if(status.status!=="running")header.append(libraryAction("records",status.id,"删除记录",
                "删除测试记录「"+status.name+"」？"+(status.caseSelected?"历史回放将保留。":"报告和预览文件将一并删除，无法撤销。"),
                ()=>{if(token===revision)return open("records");},status.caseSelected));
            sheet.append(header);
            if(kind)header.append(window.testInfo(meta,kind.question,kind.core?[]:[kind.plan.workload.dataset]));
            const observe=button(status.status==="running"?"新窗口观测 ↗":"新窗口回放 ↗",()=>window.TestReplay.observe("run",status.id),"tc-primary");
            if(run?.trials?.length||run?.verification?.length){
                const tools=node("div","tc-buttons tc-record-actions");
                const detail=node("div","tc-record-body");
                const replay=button("本地离线回放",()=>switchView(true));
                const summary=button("测试报告",()=>{
                    if(status.status==="running")open("records");
                    else switchView(false);
                });
                function switchView(play){
                    window.TestReplay.stop();
                    replay.setAttribute("aria-pressed",String(play));
                    summary.setAttribute("aria-pressed",String(!play));
                    detail.replaceChildren();
                    if(play){
                        clearTimeout(tick);
                        if(status.status==="running")detail.append(node("p","tc-note","正在回看已记录的步骤，切回测试报告可查看最新进度。"));
                        window.TestReplay.player(detail,run);
                    }else{
                        report(detail,data,system,load,result.records,fail);
                        detail.prepend(Verification.summary(run,status.status));
                    }
                }
                tools.append(summary,replay,observe);
                if(status.replay&&status.status==="passed"){
                    const action=button(status.caseSelected?"移出案例库":"添加到历史回放",async()=>{
                        action.disabled=true;
                        const id=status.id;
                        try{
                            const path="records/"+id+(status.caseSelected?"/unlist":"/case");
                            const updated=await request(path,{});
                            if(token!==revision)return;
                            await open("records");
                            if(tab!=="records"||currentRun!==id)return;
                            message.classList.add("tc-success");
                            message.textContent=updated.caseSelected?
                                "已添加到历史回放，原测试记录已保留。":"已移出案例库，原测试记录已保留。";
                        }catch(e){if(token===revision)fail(e);action.disabled=false;}
                    },"tc-link");
                    tools.append(action);
                    if(status.caseSelected)tools.append(button("查看案例 ↗",()=>open("cases",status.id)));
                }else if(!status.special&&status.status!=="running"){
                    tools.append(window.helpNote("收录条件","每个方案至少三轮，且全部必需验证通过后可收录。"));
                }
                sheet.append(tools,detail);
                switchView(false);
            }else{
                const local=button("本地离线回放");
                local.disabled=true;
                local.title=status.status==="running"?"首轮结束后可离线回放":"未保存可回放的组次";
                observe.disabled=status.status!=="running";
                if(observe.disabled)observe.title=local.title;
                const tools=node("div","tc-buttons tc-record-actions");
                tools.append(local,observe);
                sheet.append(tools);
                if(observe.disabled)sheet.append(node("p","muted","这条记录没有已录制的作业或验证步骤。"));
                report(sheet,data,system,load,result.records,fail);
            }
        }
        host.replaceChildren(layout);
        if(result.records.some(r=>r.id===currentRun&&r.status==="running")&&tab==="records")tick=setTimeout(()=>{
            if(!panel.hidden&&token===revision)records().catch(fail);
        },1800);
    }
});
