"use strict";
// Only structural grids participate. Form fields, image thumbnails and data tables keep their own layout.
(() => {
    const layouts={
        "#console":[218,380,256],
        "#accountPane":[235,288], "#systemPane":[425,238], "#quotaPanel":[275,285,244],
        ".explorer-grid":[192,286], ".storage-layout":[185,290],
        ".tc-layout":[175,410], ".tc-config":[386,288], ".tc-plots":[224,224],
        "#liveLab":[190,370,250], ".lab-grid":[195,370,244]
    };
    const selector=Object.keys(layouts).join(",");
    const tracked=new Map();
    const pending=new Set();
    let frame=0;
    function schedule(grid){
        pending.add(grid);
        if(!frame)frame=requestAnimationFrame(()=>{
            frame=0;
            for(const node of pending)if(tracked.has(node))layout(node);
            pending.clear();
        });
    }
    const observer=new ResizeObserver(entries=>{
        for(const {target} of entries)schedule(target);
    });
    function register(grid){
        if(tracked.has(grid))return;
        const kind=Object.keys(layouts).find(s=>grid.matches(s));
        grid.classList.add("panel-grid");
        tracked.set(grid,{kind,handles:[]});
        observer.observe(grid);
        schedule(grid);
    }
    function scan(root){
        if(root.matches?.(selector))register(root);
        root.querySelectorAll(selector).forEach(register);
    }
    function layout(grid){
        const state=tracked.get(grid);
        if(state.drag)return;
        grid.removeAttribute("data-split");
        const style=getComputedStyle(grid);
        const tracks=style.display==="grid"&&grid.clientWidth?
            style.gridTemplateColumns.split(" ").map(parseFloat):[];
        let count=tracks.length;
        if(count<2||count>3||!tracks.every(Number.isFinite))count=0;
        const cells=[...grid.children].filter(c=>!c.classList.contains("panel-grip")&&c.offsetWidth);
        if(grid.id==="console"&&!["workbench","archive","trace"].includes(document.body.dataset.view))count=0;
        if(cells.length<count)count=0;
        while(state.handles.length>Math.max(0,count-1))state.handles.pop().remove();
        if(!count)return;
        state.gap=parseFloat(style.columnGap)||0;
        state.total=tracks.reduce((a,b)=>a+b,0);
        state.pad=parseFloat(style.paddingLeft)||0;
        state.min=tracks.map((w,i)=>Math.min(w,layouts[state.kind][i]||200));
        const tab=grid.closest(".tc")?document.querySelector("#presetPanel .lab-tabs [aria-pressed=true]")?.textContent:"";
        state.key=["tileflow.split",user?.name,document.body.dataset.view,tab,state.kind,count].join(":");
        let saved;
        try{saved=JSON.parse(localStorage.getItem(state.key));}catch{}
        state.widths=tracks;
        if(Array.isArray(saved)&&saved.length===count&&saved.every(v=>Number.isFinite(v)&&v>0)){
            const extra=state.total-state.min.reduce((a,b)=>a+b,0);
            const weights=saved.map((v,i)=>Math.max(0,v*state.total-state.min[i]));
            const sum=weights.reduce((a,b)=>a+b,0);
            if(sum>0)state.widths=weights.map((v,i)=>state.min[i]+extra*v/sum);
        }
        const first=grid.id==="console"?el("jobArticle"):cells[0];
        grid.style.setProperty("--grip-top",Math.max(0,first.offsetTop)+"px");
        while(state.handles.length<count-1)makeHandle(grid,state,state.handles.length);
        paint(grid,state);
    }
    function paint(grid,state){
        grid.style.setProperty("--split-columns",state.widths.map(w=>"minmax(0,"+w+"fr)").join(" "));
        grid.setAttribute("data-split","");
        let x=state.pad;
        state.handles.forEach((bar,i)=>{
            x+=state.widths[i];
            bar.style.left=(x+state.gap/2)+"px";
            const pct=n=>Math.round(100*n/state.total);
            bar.setAttribute("aria-valuenow",pct(state.widths[i]));
            bar.setAttribute("aria-valuemin",pct(state.min[i]));
            bar.setAttribute("aria-valuemax",pct(state.widths[i]+state.widths[i+1]-state.min[i+1]));
            x+=state.gap;
        });
    }
    function makeHandle(grid,state,i){
        const bar=document.createElement("div");
        state.handles.push(bar);
        bar.className="panel-grip";
        bar.tabIndex=0;
        bar.setAttribute("role","separator");
        bar.setAttribute("aria-orientation","vertical");
        bar.setAttribute("aria-label","调整第 "+(i+1)+"、"+(i+2)+" 栏宽度");
        bar.title="拖动调整宽度，双击恢复默认";
        function move(left){
            const widths=state.widths,total=widths[i]+widths[i+1];
            widths[i]=Math.min(total-state.min[i+1],Math.max(state.min[i],left));
            widths[i+1]=total-widths[i];
            paint(grid,state);
        }
        function save(){
            try{localStorage.setItem(state.key,JSON.stringify(state.widths.map(w=>w/state.total)));}catch{}
        }
        function reset(){
            try{localStorage.removeItem(state.key);}catch{}
            schedule(grid);
        }
        bar.onpointerdown=e=>{
            if(e.button!==0||!e.isPrimary)return;
            bar.setPointerCapture(e.pointerId);
            state.drag={x:e.clientX,width:state.widths[i]};
            bar.classList.add("moving");
            document.body.classList.add("panel-dragging");
        };
        bar.onpointermove=e=>{
            if(state.drag&&bar.hasPointerCapture(e.pointerId))move(state.drag.width+e.clientX-state.drag.x);
        };
        bar.onlostpointercapture=()=>{
            if(!state.drag)return;
            state.drag=null;
            bar.classList.remove("moving");
            document.body.classList.remove("panel-dragging");
            save();
            schedule(grid);
        };
        bar.ondblclick=reset;
        bar.onkeydown=e=>{
            if(e.key==="Enter"){reset();return;}
            if(!["ArrowLeft","ArrowRight"].includes(e.key))return;
            e.preventDefault();
            move(state.widths[i]+(e.key==="ArrowLeft"?-1:1)*(e.shiftKey?40:10));
            save();
        };
        grid.append(bar);
    }
    scan(document);
    new MutationObserver(records=>{
        for(const r of records){
            if(r.type==="attributes"){
                if(r.target===document.body)tracked.forEach((_,g)=>schedule(g));
                else if(tracked.has(r.target.parentElement))schedule(r.target.parentElement);
            }
            for(const node of r.addedNodes)if(node.nodeType===1&&!node.matches(".panel-grip"))scan(node);
        }
        for(const grid of tracked.keys())if(!grid.isConnected){
            observer.unobserve(grid);
            tracked.delete(grid);
        }
    }).observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:["hidden","data-view","data-role"]});
    window.addEventListener("resize",()=>tracked.forEach((_,g)=>schedule(g)));
})();
