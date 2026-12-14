"use strict";
(() => {
    const seek=el("eventSeek"),play=el("eventPlay");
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
        el("eventPlayback").hidden=el("jobUsage").hidden=true;
    };
    window.plotUsage=(target,points,at,label,stages=false)=>{
        target.hidden=!points.length;
        if(!points.length)return;
        const width=680,height=88;
        const peak=points.reduce((m,p)=>Math.max(m,p.mib),1);
        const span=Math.max(1,points.at(-1).ms-points[0].ms);
        const x=p=>Math.max(0,Math.min(width,(p.ms-points[0].ms)*width/span));
        const y=p=>height-p.mib/peak*(height-6);
        const cursor=points.filter(p=>p.ms<=at).at(-1);
        const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
        svg.setAttribute("viewBox","-4 -4 688 97");
        function add(type,attrs){
            const element=document.createElementNS(svg.namespaceURI,type);
            for(const [k,v] of Object.entries(attrs))element.setAttribute(k,v);
            svg.append(element);
        }
        for(const v of [22,44,66,88]) add("line",{x1:0,x2:width,y1:v,y2:v,stroke:"#dce8e5"});
        add("polyline",{points:points.map(p=>x(p)+","+y(p)).join(" "),stroke:"#177961","stroke-width":2,fill:"none"});
        if(cursor){
            add("line",{x1:x(cursor),x2:x(cursor),y1:0,y2:height,stroke:"#4783ad"});
            add("circle",{cx:x(cursor),cy:y(cursor),r:4,fill:"#175b8c"});
        }
        const readout=cursor?cursor.mib.toFixed(1)+" MiB":"尚未采样";
        target.replaceChildren(create("strong",label+"　"+readout),svg,
            create("small",points.length+" 次采样　峰值 "+peak.toFixed(1)+" MiB"+(stages?"　按实验阶段":"　时长 "+(points.at(-1).ms/1000).toFixed(2)+" 秒")));
    };
    function status(){
        const i=position??events.length-1;
        seek.value=i;
        const event=events[i];
        const ms=event.time_ms-events[0].time_ms;
        const state=labels[event.state]||({"exit-0":"正常退出",saving:"写入镜像"})[event.state]||event.state;
        el("eventTime").textContent=(ms/1000).toFixed(2)+" 秒　图块 "+event.tile+"　"+state;
        window.plotUsage(el("jobUsage"),samples,ms,"当时服务 PSS");
    }
    window.prepareHistory=(record,log)=>{
        if(!record?.complete||!log.length||selectedKey===record.key)return;
        selectedKey=record.key;
        seek.max=log.length-1;
        el("eventPlayback").hidden=false;
        status();
        if(user.role==="admin"&&!record.run_id){
            api("jobs/"+record.key+"/usage").then(points=>{
                if(selectedKey===record.key){samples=points;status();}
            }).catch(()=>{});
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
