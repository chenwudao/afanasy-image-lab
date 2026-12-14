"use strict";
(() => {
    const form=el("quotaRequest"), base=el("quotaDefault"), special=el("quotaOverride");
    const states={pending:"等待审批",approved:"已批准",rejected:"未批准"};
    let current,version=0,accounts=[];
    const choice=el("shareChoice"), custom=el("shareValue");
    choice.onchange=()=>{el("shareCustom").hidden=custom.disabled=choice.value!=="custom";};
    function renderShare(s,reset){
        if(reset){
            choice.value=s.configured==null?"":[25,50,75].includes(s.configured)?String(s.configured):"custom";
            custom.value=s.configured??50;
            choice.onchange();
        }
        el("shareTrack").firstChild.style.width=s.percent+"%";
        el("shareNow").textContent=s.limit?(s.configured==null?"自动 · ":"")+"急件 "+s.percent+"%　普通 "+(100-s.percent)+"%　基础上限 "+s.limit:"全局上限未启用";
        el("shareUsage").textContent=["普通","急件"].map((name,i)=>name+"在途 "+s.used[i]+
            (s.limit?"，目标 "+s.targets[i]:"")+"，待重试账号 "+s.waiting[i]).join("　/　");
    }
    el("shareForm").onsubmit=e=>{
        e.preventDefault();
        save({action:"share",percent:choice.value===""?null:choice.value==="custom"?custom.valueAsNumber:Number(choice.value)});
    };
    async function updateShare(){
        if(user?.role!=="admin"||document.body.dataset.view!=="settings"||el("quotaPanel").hidden)return;
        try{renderShare((await api("urgent/manage")).share,false);}catch(err){message(err);}
    }
    el("shareRefresh").onclick=updateShare;
    setInterval(()=>{if(!document.hidden)updateShare();},4000);
    window.refreshQuota=async()=>{
        if(!user)return;
        const id=++version;
        try{
            const snapshot=await api("urgent");
            if(id!==version)return;
            current=snapshot;
            const a=current.application;
            const {used,limit}=current, meter=el("quotaMeter");
            const left=limit==null?null:Math.max(0,limit-used);
            el("quotaCard").classList.toggle("full",left===0);
            meter.hidden=!limit;
            meter.max=limit||1;
            meter.value=used;
            el("quotaUsed").textContent=limit==null?"已占用 "+used+" 份 · 不限额":
                limit===0?"暂停接收急件":(left?"还可提交 "+left+" 张":"额度已用完")+" · 已用 "+used+" / "+limit;
            el("quotaStatus").textContent=a?"申请 "+a.requested+" 份，"+states[a.state]:"";
            el("askQuota").disabled=a?.state==="pending"||current.limit===null||current.limit>=4096;
            const count=current.pending?" ("+current.pending+")":"";
            el("settingsPending").textContent=count;
            el("quotaOptions").textContent="急件额度"+count;
        }catch{
            if(id===version){
                el("quotaMeter").hidden=true;
                el("quotaUsed").textContent="额度暂不可用";
                el("askQuota").disabled=true;
            }
        }
    };
    el("askQuota").onclick=async()=>{
        await window.refreshQuota();
        if(!current||el("askQuota").disabled)return;
        form.reset();
        form.elements.requested.min=form.elements.requested.value=current.limit+1;
        el("quotaError").textContent="";
        el("quotaDialog").showModal();
    };
    form.onsubmit=async e=>{
        e.preventDefault();
        const button=form.querySelector("button");
        button.disabled=true;
        try{
            await post("urgent/apply",{requested:form.elements.requested.valueAsNumber,reason:form.elements.reason.value});
            el("quotaDialog").close();
            await window.refreshQuota();
        }catch(err){
            el("quotaError").textContent=err.status===409?"已有待审批申请。":"请填写高于当前上限的总数。";
        }finally{button.disabled=false;}
    };
    const selected=()=>accounts.find(a=>a.name===special.elements.owner.value);
    special.elements.owner.onchange=()=>{
        const record=selected();
        if(!record)return;
        special.elements.slots.value=record.limit;
        el("quotaInherit").disabled=!record.custom;
    };
    async function save(data){
        try{
            await post("urgent/manage",data);
            el("quotaMessage").textContent="已保存，即刻生效";
        }catch(err){
            el("quotaMessage").textContent=err.status===409?"申请已由其他管理员处理。":err.message;
        }
        await Promise.all([window.loadQuotas(),window.refreshQuota()]);
    }
    window.loadQuotas=async()=>{
        if(user?.role!=="admin")return;
        try{
            const result=await api("urgent/manage"), owner=special.elements.owner, old=owner.value;
            renderShare(result.share,true);
            accounts=result.users;
            base.elements.slots.value=result.default;
            owner.replaceChildren(...accounts.map(r=>new Option(
                r.name+"　"+r.used+" / "+r.limit+(r.custom?"（单独设置）":""),r.name)));
            if(accounts.some(a=>a.name===old))owner.value=old;
            owner.onchange();
            el("quotaReview").replaceChildren(...result.records.map(a=>{
                const line=create("div"), body=create("div");
                line.className="account-line";
                const limit=accounts.find(r=>r.name===a.owner)?.limit;
                body.append(create("strong",a.owner+"　申请 "+a.requested+" 份"),
                    create("p",new Date(a.created*1000).toLocaleString("zh-CN")+
                      (a.state==="pending"?"　当前上限 "+limit:"　"+states[a.state]+" · "+a.reviewer)));
                if(a.reason)body.append(create("p",a.reason));
                line.append(body);
                if(a.state==="pending"){
                    for(const [action,label] of [["approve","批准"],["reject","拒绝"]]){
                        const button=create("button",label);
                        button.onclick=()=>save({action,id:a.id});
                        line.append(button);
                    }
                }
                return line;
            }));
            if(!result.records.length)el("quotaReview").textContent="暂无提额申请";
        }catch(err){el("quotaMessage").textContent=err.message;}
    };
    base.onsubmit=e=>{e.preventDefault();save({action:"default",limit:base.elements.slots.valueAsNumber});};
    special.onsubmit=e=>{e.preventDefault();save({action:"set",owner:selected().name,limit:special.elements.slots.valueAsNumber});};
    el("quotaInherit").onclick=()=>save({action:"inherit",owner:selected().name});
    el("quotaRefresh").onclick=window.loadQuotas;
    setInterval(()=>{
        if(!document.hidden && user && ["workbench","settings"].includes(document.body.dataset.view))window.refreshQuota();
    },3000);
    window.refreshQuota();
})();
