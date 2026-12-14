"use strict";
(() => {
    const goals={eco:["节省资源","#19705b"],balanced:["平衡","#2a63ac"],performance:["性能优先","#96541c"]};
    const svgNode=(kind,attrs,label)=>{
        const node=document.createElementNS("http://www.w3.org/2000/svg",kind);
        for(const [name,value] of Object.entries(attrs)) node.setAttribute(name,value);
        if(label!=null) node.textContent=label;
        return node;
    };
    let data;
    const continuous=create("optgroup");
    continuous.label="四用户持续负载";
    continuous.append(new Option("积压感知（默认）","pressure_only"),new Option("应用耗时修正","online"),new Option("冻结策略","frozen"));
    el("perfScope").append(continuous);
    function draw(){
        if(!data) return;
        const rows=data.views[el("perfScope").value];
        if(!rows) return;
        const multi=!!rows[0].stats;
        el("perfContext").textContent=(data.dataset?"Kodak 24 实拍照片":"早期归档")+"，两个逻辑 CPU，768 MiB 内存。"+
            (multi?"四个用户每 900 毫秒同时提交，共 48 批。":"每次只处理一张图。");
        el("perfLoad").hidden=!multi;
        if(multi)el("perfLoad").textContent="选择一行查看吞吐率、急件首派、普通作业尾延迟和公平性。";
        const metric=el("perfMetric").value;
        const best=rows.filter(r=>r[metric]).sort((a,b)=>a.ms-b.ms);
        el("perfNote").textContent="每种配置测量 "+rows[0].count+" 次，"+best.length+" 种配置位于前沿。";
        const svg=svgNode("svg",{viewBox:"0 0 490 326",role:"img","aria-label":"平均耗时与内存峰值，详细数值见对照表"});
        const table=el("perfTable");
        table.replaceChildren();
        const header=table.createTHead().insertRow();
        const headings=["目标","端数","耗时 ms","CPU ms","峰值 MiB","重算 MP"];
        for(const s of headings){
            header.append(create("th",s));
        }
        const body=table.createTBody();
        function scale(name,origin,span,round){
            const values=rows.map(r=>r[name]);
            const low=Math.floor(Math.min(...values)/round)*round-round;
            const high=Math.ceil(Math.max(...values)/round)*round+round;
            for(let i=0;i<=4;i++){
                const offset=origin+i*span/4, vertical=name==="ms";
                svg.append(svgNode("line",vertical?{x1:offset,x2:offset,y1:26,y2:276,stroke:"#dbe5e4"}:
                    {x1:54,x2:466,y1:offset,y2:offset,stroke:"#dbe5e4"}));
                svg.append(svgNode("text",vertical?{x:offset,y:298,"text-anchor":"middle"}:
                    {x:44,y:offset+4,"text-anchor":"end"},Math.round(low+i*(high-low)/4)));
            }
            return r=>origin+span*(r[name]-low)/(high-low);
        }
        const x=scale("ms",54,412,20),y=scale("ram",276,-250,10);
        svg.append(svgNode("text",{x:54,y:16},"内存峰值 (MiB)"),
                   svgNode("text",{x:466,y:321,"text-anchor":"end"},"平均耗时 (ms)"));
        if(metric==="time_ram" && best.length>1){
            const points=best.map(r=>x(r)+","+y(r)).join(" ");
            svg.append(svgNode("polyline",{points,fill:"none",stroke:"#608984","stroke-width":1.5,"stroke-dasharray":"4 3"}));
        }
        let pinned=null;
        rows.forEach(r=>{
            const [goal,color]=goals[r.goal];
            const tr=body.insertRow();
            const caption=goal+"，"+r.workers+" 个执行端，"+r.ms.toFixed(1)+" ms，"+r.ram.toFixed(1)+" MiB";
            const button=create("button",goal);
            button.setAttribute("aria-label",caption+(r[metric]?"，位于前沿":""));
            button.style.setProperty("--goal-color",color);
            button.dataset.front=String(r[metric]);
            tr.insertCell().append(button);
            for(const value of [r.workers,r.ms.toFixed(1),r.cpu.toFixed(1),r.ram.toFixed(1),(r.redo/1e6).toFixed(2)]){
                const cell=tr.insertCell();
                cell.textContent=value;
                cell.dataset.label=headings[cell.cellIndex];
            }
            const dot=svgNode("circle",{cx:x(r),cy:y(r),r:6,fill:r[metric]?color:"white",stroke:color,"stroke-width":2});
            dot.append(svgNode("title",{},caption));
            svg.append(dot);
            function highlight(active){
                tr.classList.toggle("selected",active);
                dot.setAttribute("r",active?10:6);
                if(active) svg.append(dot);
            }
            button.onclick=()=>{
                if(pinned) pinned(false);
                pinned=highlight;
                highlight(true);
                el("perfNote").textContent=multi?caption:caption+"。"+r.single+" 次整图处理，"+r.reuse+" 次选用常驻进程。";
                if(multi) el("perfLoad").textContent="吞吐率 "+r.throughput.toFixed(2)+" 张/秒，急件首派 P95 "+
                    Math.round(r.first_high)+" ms，普通作业完成 P95 "+Math.round(r.tail)+" ms，CPU 利用率 "+
                    r.cpu_pct.toFixed(1)+"%，Jain 公平指数 "+r.fairness.toFixed(4)+"。";
            };
            tr.onmouseenter=dot.onmouseenter=button.onfocus=()=>highlight(true);
            tr.onmouseleave=dot.onmouseleave=button.onblur=()=>highlight(pinned===highlight);
            dot.onclick=()=>button.click();
        });
        el("perfChart").replaceChildren(svg);
        el("perfLegend").replaceChildren(...Object.values(goals).map(([name,color])=>{
            const label=create("span",name);
            label.style.setProperty("--goal-color",color);
            return label;
        }));
    }
    el("perfTab").onclick=async()=>{
        for(const id of ["labTab","liveTab","perfTab"]) el(id).setAttribute("aria-pressed",String(id==="perfTab"));
        el("memoryLab").hidden=el("memoryLive").hidden=true;
        el("memoryTime").hidden=true;
        el("performance").hidden=false;
        try{
            if(!data) data=await api("performance");
            if(data.dataset){
                for(const [key,value] of [["scene","document"],["detail","screen"]]){
                    const option=el("perfScope").querySelector('option[value="'+value+'"]');
                    if(option){
                        option.value=key;
                        option.textContent=key==="scene"?"场景照片":"细节照片";
                    }
                }
            }
            draw();
        }catch(err){el("perfNote").textContent="暂时无法读取归档实验。";}
    };
    el("perfMetric").onchange=draw;
    el("perfScope").onchange=async()=>{
        if(!data)return;
        if(!data.views[el("perfScope").value]){
            try{
                const load=await api("performance?scope=load");
                for(const scope of ["pressure_only","online","frozen"]){
                    data.views[scope]=load[scope].map(r=>({...r,ms:r.avg,ram:r.sampled,cpu:r.cpu_ms,
                        front:r.comparable,count:r.jobs})).sort((a,b)=>a.workers-b.workers||
                            Object.keys(goals).indexOf(a.goal)-Object.keys(goals).indexOf(b.goal));
                }
            }catch(err){
                el("perfScope").value="all";
                draw();
                el("perfNote").textContent="持续负载数据暂不可用，已切回单图实验。";
                return;
            }
        }
        draw();
    };
})();
