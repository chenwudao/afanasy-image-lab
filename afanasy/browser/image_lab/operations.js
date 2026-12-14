"use strict";
(() => {
    let proposal, applying=false;
    async function capacity(){
        if(user?.role!=="admin"||applying)return;
        try{
            proposal=await api("capacity");
            el("capacityAlert").hidden=!proposal;
            if(!proposal)return;
            el("capacityText").textContent=proposal.allowed
                ?"磁盘空间不足，建议从 "+proposal.current+" MiB 扩至 "+proposal.target+" MiB。批准后短暂重启并保留旧镜像。"
                :"无法继续扩容。请清理已完成的作业或释放宿主磁盘空间。";
            el("grow").disabled=!proposal.allowed;
        }catch{}
    }
    async function decide(action){
        if(!proposal||applying)return;
        applying=true;
        try{
            await post("capacity",{action,target:proposal.target});
            if(action==="approve"){
                el("capacityText").textContent="正在迁移，等待校验…";
                el("grow").disabled=true;
                for(let i=0;i<60;i++){
                    await new Promise(resolve=>setTimeout(resolve,1000));
                    const state=await api("settings/system").catch(()=>null);
                    if(!state||state.pending)continue;
                    if(state.effective.disk>=proposal.target){location.reload();return;}
                    if(state.last?.ok===false)break;
                }
                message("未确认扩容，检查当前容量和剩余空间。");
            }
        }catch(e){message(e.status===409?"请先结束作业和测试，再批准最新申请。":e);}
        finally{applying=false;capacity();}
    }
    el("grow").onclick=()=>decide("approve");
    el("denyGrow").onclick=()=>decide("decline");
    window.refreshCapacity=capacity;
    setTimeout(capacity,1200);
    setInterval(capacity,6000);

    window.drawRadar=(id,rows,row)=>{
        const box=el("radar");
        box.hidden=true;
        if(!["matrix","stream","scale"].includes(id)||rows.length<2||!row.throughput)return;
        const fields=[["throughput","吞吐",1],["normal_max_ms","普通等待"],["latency_p95","完成 P95"],["cpu_s","CPU 时间"],["memory","内存峰值"],["urgent_median_ms","急件等待"]];
        if(!fields.every(([k])=>Number.isFinite(row[k])))return;
        const peers=rows.filter(r=>r.workers===row.workers && r.users===row.users);
        if(peers.length<2)return;
        const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
        svg.setAttribute("viewBox","0 0 340 220");
        const point=(i,v)=>[170+Math.sin(i*Math.PI/3)*v,110-Math.cos(i*Math.PI/3)*v];
        function shape(tag,attrs){
            const s=document.createElementNS(svg.namespaceURI,tag);
            for(const [k,v] of Object.entries(attrs))s.setAttribute(k,v);
            svg.append(s);return s;
        }
        for(const radius of [20,40,60,80])shape("polygon",{points:fields.map((_,i)=>point(i,radius)).join(" "),stroke:"#cddde0",fill:"none"});
        const scores=fields.map(([k,title,up],i)=>{
            const best=(up?Math.max:Math.min)(...peers.map(r=>r[k]));
            const ratio=best===row[k]?1:up?row[k]/best:best/row[k];
            const [x,y]=point(i,100);
            const label=shape("text",{x,y:y+4,"text-anchor":"middle","font-size":11,fill:"#274655"});
            label.textContent=title+" "+Math.round(ratio*100)+"%";
            return point(i,80*ratio);
        });
        shape("polygon",{points:scores.join(" "),stroke:"#027963",fill:"#43ac9138","stroke-width":2});
        box.replaceChildren(svg,window.helpNote("图表读法","同档策略对照，越外越好。吞吐按当前值 / 最佳值，其余按最佳值 / 当前值。"));
        box.hidden=false;
    };
})();
