"use strict";
(() => {
    let catalog, current, tracks, rows, keys, index, timer, requestId=0;
    el("showPhotos").onclick=async()=>{
        const grid=el("photoGrid");
        try{
            if(!grid.children.length){
                const data=await api("photos");
                grid.replaceChildren(...data.photos.map((photo,i)=>{
                    const item=create("div"),link=create("a"),img=create("img");
                    img.alt=photo.name;img.loading="lazy";
                    link.href=img.src=accountUrl("/api/photos/"+(i+1));
                    link.target="_blank";link.rel="noopener";
                    link.append(img,create("span",String(i+1).padStart(3,"0")+" · "+photo.collection));
                    item.append(link);
                    if(photo.credit){
                        const source=create("a",photo.credit), license=create("a","CC BY 2.0");
                        source.href=photo.url;license.href=photo.license;
                        for(const a of [source,license]){
                            a.target="_blank";a.rel="noopener";
                            item.append(a);
                        }
                    }
                    return item;
                }));
            }
            el("photoAlbum").showModal();
        }catch(err){message(err);}
    };
    const labels={mib:"内存 MiB",filename:"文件",
        failures:"其他失败",rounds:"轮次合计",
        before:"原自适应", final:"新自适应", after_high:"急件末派后才首派", exposed:"参与竞争的普通作业",
        longest_mixed_streak:"最长连派急件块",mixed_grants:"两级同时就绪派发数",delay_ms:"每块延时 ms",
        first_fd:"期初描述符",last_fd:"期末描述符",first_pss:"期初 PSS MiB",last_pss:"期末 PSS MiB",
        cleanup_retries:"清理重试",group_mib:"组内存 MiB",pss_mib:"PSS MiB",open_fds:"文件描述符",
        elapsed_s:"运行秒数",latency_p95:"下载完成 P95 ms",queued:"入队",dispatch:"首派时间戳",done_ms:"下载时点 ms",
        policy:"调度策略", normal_max_ms:"普通最长 ms", normal_mean_ms:"普通平均 ms", urgent_median_ms:"急件中位 ms",
        late_fraction:"普通超阈值比例", normal_jain:"普通用户 Jain", turnaround_p95_ms:"周转 P95 ms",
        late:"普通超阈值数", ordinary:"普通作业数", sent_ms:"实际发出 ms",target_ms:"计划发出 ms",
        submitted:"已提交", state:"状态", attempt:"尝试",tile:"图块", pid:"进程号", dispatch_sequence:"派发序号",
        first_wait_ms:"首派等待 ms",commit_events:"正式提交事件",saved:"已保存块",online:"在线校准",
        native_job_count:"原生作业数",host_job_dirs:"宿主目录数",mirror_job_count:"镜像作业数",orphan_keys:"孤儿目录",
        boundary:"中断位置", client_retries:"客户端重试", simulated:"模拟", resident:"常驻", restart:"重启",
        correct_images:"成品正确", metadata_preads:"元数据读取", shared_tiles:"共享块",verified_pixels:"校验像素",
        seconds:"用时 s", cpu_seconds:"CPU 秒",pss_peak_mib:"峰值 PSS MiB", group_peak_mib:"组峰值 MiB",
        operation:"算子", requested_side:"指定边长",batch:"批量", low:"限额组",width_px:"宽度",
        pressure_only:"仅压力反馈",grain:"作业粒度",driver_lag:"发送偏差",frozen:"停止校准",
        images:"图片", load:"执行端负载", sessions:"权限",storage:"镜像", mixed:"混合负载",
        urgent_unique_commits:"急件提交",normal_unique_commits:"普通提交", background_jobs:"普通作业",
        turnaround_p99_ms:"周转 P99 ms", threshold_ms:"阈值 ms", wait_ms:"首派等待 ms", turn_ms:"周转 ms",
        batch_ms:"整批 ms", max_lag_ms:"最大发送偏差 ms", workers:"执行端", users:"用户", verified:"已校验",
        wall_ms:"总时长 ms", elapsed:"用时 s", wall_s:"耗时 s", offer:"计划数", jobs:"作业", throughput:"作业 / 秒",
        mpix:"MPix/s", mpix_s:"MPix/s", avg:"平均 ms", cpu_pct:"CPU %", cpu_ms:"CPU ms", cpu_s:"CPU 秒",
        latency_p99:"总耗时 P99 ms", rejected_count:"拒绝数", status:"HTTP 状态",rep:"轮次",kind:"输入类型",
        memory:"内存峰值 MiB", first_high:"急件首派 ms", fairness:"公平指数", goal:"目标", mode:"模式",
        peak_mib:"峰值 MiB", ram_peak_mib:"内存 MiB", vram_peak_mib:"显存 MiB", peak_concurrent:"并发峰值",
        high_wait_ms:"急件首派 ms", high_turnaround_ms:"急件周转 ms", injected:"注入故障", round:"轮次",
        commits:"正式提交", preserved_hashes:"保留块", pixel_differences:"差异像素", wrong_pixels:"差异像素",
        pixel_errors:"错误像素", op:"算子", backend:"后端", series:"系列", cores:"核心", tiles:"图块", side:"块长",
        w:"宽",h:"高", width:"宽",height:"高",case:"负载",count:"次数",order:"派发顺序",user:"用户",
        urgent:"急件", wave:"到达波次", phase:"阶段", stage:"阶段", hits:"命中",capacity:"容量",
        data_preads:"数据读取", accesses:"访问", pool_mib:"共享池 MiB", retries:"重试",
        target:"故障点", workers_used:"实际执行端", tail:"尾延迟 ms", execution_ms:"执行 ms",
        upload_ms:"上传 ms", download_ms:"下载 ms", sampled_mib:"采样 MiB", ms:"用时 ms",
        priority:"严格优先", aging:"等待老化", weighted:"加权轮转", fair:"公平轮转", adaptive:"自适应",
        fifo:"FIFO", sjf:"短作业优先", photo:"照片", screen:"截图", document:"文档", all:"全部",
        matrix:"矩阵", summary:"汇总", trials:"逐轮",pressure:"压力实验",
        verification:"校验", recovery:"恢复", fallback:"回退", crashes:"中断", oom:"内存耗尽",
        dispatched:"派发", started:"开始计算", killed:"异常退出", requeued:"重新入队",
        committed:"提交成功", "signal-15":"收到终止信号", "signal-9":"收到强制终止信号", "exit-0":"正常退出",
        eco:"资源优先", balanced:"平衡", performance:"性能优先", invert:"反色", median:"中值", gaussian:"高斯模糊"
    };
    const label=k=>Object.hasOwn(labels,k)?labels[k]:k;
    const format=(v,k)=>{
        if(v==null) return "—";
        if(typeof v==="boolean") return v?"是":"否";
        if(k==="late_fraction") return (100*v).toFixed(1)+"%";
        if(typeof v==="number") return v.toLocaleString("zh-CN",{maximumFractionDigits:4});
        if(Array.isArray(v)) return v.join(" → ");
        return String(label(v));
    };
    const stop=window.stopReplay=()=>{
        clearInterval(timer); timer=null; el("play").textContent="播放";
    };
    function drawWaitChart() {
        const chart=el("waitChart");
        if(current.id==="core-baseline" && rows.length===4 && rows[0]["张/秒"]!=null){
            chart.hidden=false;
            const peak=Math.max(...rows.map(r=>r["张/秒"]));
            chart.replaceChildren(create("h3","有效吞吐率"),create("p","同一批 120 张照片，每档三轮中位数。"));
            for(const r of rows){
                const block=create("div"),bar=create("div"),fill=create("i");
                fill.style.width=(100*r["张/秒"]/peak)+"%";
                fill.style.backgroundColor="var(--accent)";
                bar.append(fill,create("span",r["张/秒"].toFixed(2)+" 张/秒"));
                block.append(create("strong",r["执行端"]+" 端"),bar);
                chart.append(block);
            }
            return;
        }
        chart.hidden=!["competition","stream"].includes(current.id.replace(/^photo-/,"")) || !Object.hasOwn(rows[0],"urgent_median_ms");
        if(chart.hidden) return;
        const maximum=Math.max(1,...rows.flatMap(r=>[r.urgent_median_ms,r.normal_max_ms]));
        chart.replaceChildren(create("h3","首派等待时间"),
            create("p","橙色为急件中位数，蓝色为普通作业最长等待。条形使用同一时间刻度。"));
        for(const r of rows) {
            const block=create("div");
            block.append(create("strong",label(r.policy)));
            for(const [key,caption] of [["urgent_median_ms","急件中位"],["normal_max_ms","普通最长"]]) {
                const bar=create("div"), fill=create("i");
                const seconds=(r[key]/1000).toFixed(2)+" 秒";
                fill.style.width=100*r[key]/maximum+"%";
                bar.setAttribute("aria-label",caption+seconds);
                bar.append(fill, create("span",seconds));
                block.append(bar);
            }
            chart.append(block);
        }
    }
    function show(i) {
        index=i;
        const row=rows[i];
        const memoryCase=current.id==="core-memory";
        el("memoryLab").hidden=!memoryCase;
        if(memoryCase){
            window.pageSamples=tracks[0][1];
            if(rows===window.pageSamples)el("pageStage").value=String(Math.max(0,i-1));
            else {
                el("traceInput").value=row.trace;
                el("traceCapacity").value=String(row.capacity);
            }
            renderTrace();renderPageStage();
        }
        let points=[], at=Infinity, unit="服务 PSS";
        const group=tracks[Number(el("track").value)][0];
        if(current.id==="core-baseline"){
            const n=row["执行端"]||parseInt(group,10);
            const rep=row["轮次"]??group.match(/第 (\d+) 轮/)?.[1]??
                tracks.find(([name])=>name==="逐轮结果")?.[1].find(r=>r["执行端"]===n && r["张/秒"]===row["张/秒"])?.["轮次"];
            const prefix=n+" 端 · 第 "+rep+" 轮";
            points=tracks.find(([k])=>k===prefix+" · 内存时序")?.[1]||[];
            at=row.done_ms??row.ms??Infinity;
            unit=prefix+" · 服务组内存";
        }else if(memoryCase){
            points=tracks[0][1].map((v,k)=>({ms:k,mib:v.VmRSS/1024}));
            if(rows===window.pageSamples)at=i;
            unit="实验进程 RSS";
        }else if(current.core){
            points=tracks.find(([name])=>name==="服务 PSS 时序")?.[1]||[];
            if(group==="服务 PSS 时序")at=row.ms;
        }else if(Number.isFinite(row.pss_mib)&&Number.isFinite(row.elapsed_s)){
            points=rows.map(v=>({mib:v.pss_mib,ms:v.elapsed_s*1000}));
            at=row.elapsed_s*1000;
        }
        window.plotUsage(el("memoryReplay"),points,at,unit,memoryCase);

        window.drawRadar?.(current.id.replace(/^photo-/,""),rows,row);
        el("seek").value=i;
        el("frameNo").textContent="第 "+(i+1)+" / "+rows.length+" 条";
        el("prev").disabled=!i;
        el("next").disabled=i===rows.length-1;
        if(el("next").disabled) stop();
        el("frameRaw").textContent=JSON.stringify(row,null,2);
        const cells=(tag,values)=>{
            const tr=create("tr");
            tr.append(...values.map(x=>create(tag,String(x))));
            return tr;
        };
        const visible=keys.filter(k=>row[k]!=null).slice(0,6);
        el("frameMetrics").replaceChildren(...visible.map(k=>{
            const box=create("div");
            box.append(create("span",label(k)),create("strong",format(row[k],k)));
            return box;
        }));
        el("frameHead").replaceChildren(cells("th",["序号",...keys.map(label)]));
        const start=Math.max(0,Math.min(i-3,rows.length-7));
        el("frameBody").replaceChildren(...rows.slice(start,start+7).map((r,j)=>{
            const tr=cells("td",["",...keys.map(k=>format(r[k],k))]);
            const b=create("button",String(start+j+1));
            b.onclick=()=>{stop();show(start+j);};
            b.setAttribute("aria-label","定位到第 "+(start+j+1)+" 条");
            tr.firstChild.append(b);
            tr.classList.toggle("chosen",start+j===i);
            tr.onclick=e=>{if(e.target!==b) b.click();};
            return tr;
        }));
    }
    function switchTrack() {
        stop();
        rows=tracks[Number(el("track").value)][1];
        drawWaitChart();
        const primary={
            "core-baseline":["轮次","执行端","张/秒","完成 P95 ms","CPU 秒","内存峰值 MiB","校验通过","filename","user","urgent","wait_ms","wall_ms"],
            "core-shares":["场景","急件目标","单类占用","空位回收","另一类"],
            "core-images":["样图","尺寸与格式","分块","右下块","差异像素"],
            "core-recovery":["触发方式","重派图块","旧 PID → 新 PID","退出至接手","正式提交","相对毫秒","图块","事件","PID"],
            scale:["policy","verified","rejected_count","failures","throughput","latency_p95","offer","rounds","normal_max_ms","urgent_median_ms","cpu_s","memory"],
            soak2h:["elapsed_s","wave","policy","verified","pss_mib","open_fds"],
            stream:["policy","after_high","normal_max_ms","urgent_median_ms","longest_mixed_streak","latency_p95","throughput","user","urgent","target_ms","wait_ms","wall_ms"],
            matrix:["policy","workers","throughput","mpix","latency_p95","memory","cpu_s","normal_max_ms","urgent_median_ms"],
            soak:["workers","elapsed_s","verified","first_fd","last_fd","first_pss","last_pss","cleanup_retries","policy","open_fds","pss_mib"],
            competition:["policy","urgent_median_ms","normal_max_ms","late_fraction","normal_jain","turnaround_p95_ms","turnaround_p99_ms","user","urgent","wave","wait_ms","turn_ms"],
            "continuous-summary":["mode","goal","workers","throughput","fairness","latency_p99","rejected_count","normal_max_ms","late","ordinary","offer","jobs","memory","cpu_pct"],
            "joint-20":["policy","injected","round","high_wait_ms","batch_ms","preserved_hashes"],
            "p15-summary":["series","cores","workers","op","wall_ms","cpu_ms","sampled_mib"],
            "p3-gpu":["mode","op","w","h","wall_ms","wrong_pixels"],
            "p0-single":["op","w","mode","workers","wall_ms","execution_ms","upload_ms","download_ms"],
            "worker-scaling-20261212":["case","workers","round","wall_s","ram_peak_mib","mpix_s"]
        };
        const fields=new Set();
        for(const row of rows) for(const [key,v] of Object.entries(row)) {
            if(v!=null && (typeof v!=="object"||key==="order") && !["sha256","key","input_sha256"].includes(key)) fields.add(key);
        }
        keys=[...new Set([...(primary[current.id.replace(/^photo-/,"")]||[]),...fields])].filter(k=>fields.has(k));
        if(!keys.length) {
            keys=["内容"];
            rows=rows.map(row=>({内容:JSON.stringify(row)}));
        }
        el("seek").max=rows.length-1;
        el("seek").disabled=el("play").disabled=rows.length<2;
        el("detailFrame").open=false;
        show(0);
    }
    el("track").onchange=switchTrack;
    el("prev").onclick=()=>{stop();show(index-1);};
    el("next").onclick=()=>{stop();show(index+1);};
    el("seek").oninput=e=>{stop();show(Number(e.target.value));};
    el("play").onclick=()=>{
        if(timer) return stop();
        if(index===rows.length-1) show(0);
        el("play").textContent="暂停";
        timer=setInterval(()=>show(Math.min(rows.length-1,index+Math.max(1,Math.floor(rows.length/150)))),rows.length>30?200:1400);
    };
    function status(text) {
        stop();
        el("player").hidden=true;
        el("replayMessage").hidden=false;
        el("replayMessage").textContent=text;
    }
    async function select(item,detail=false) {
        const revision=++requestId;
        current=item;
        status("正在读取归档…");
        for(const b of el("caseList").children) b.setAttribute("aria-pressed",String(b.dataset.id===item.id));
        try {
            const url="replays/"+item.id;
            const result=await api(url+(detail?"?detail=1":""));
            if(revision!==requestId) return;
            tracks=result.series.filter(([,v])=>v.length);
            if(!tracks.length) return status("本组没有记录。");
            const [dimension,group]=catalog.groups[item.group-1];
            el("replayGroup").textContent=dimension+" / "+group;
            el("caseTitle").textContent=item.title;
            el("caseQuestion").textContent=item.guide;
            el("retryCase").hidden=!item.preset;
            el("detailTrack").hidden=!item.raw;
            el("detailTrack").textContent=detail?"返回汇总":"逐次测量";
            el("detailTrack").onclick=()=>select(item,!detail);
            el("track").replaceChildren(...tracks.map(([k,v],i)=>new Option(label(k)+"（"+v.length+"）",i)));
            const link=create("a",item.path);
            link.href=accountUrl("/api/"+url+"?download=source");
            el("labSources").replaceChildren(create("span","数据来源"),link);
            if(item.raw){
                const raw=create("a","逐次原始数据 · gzip");
                raw.href=accountUrl("/api/"+url+"?download=trials");
                el("labSources").append(raw);
            }
            switchTrack();
            el("player").hidden=false;
            el("replayMessage").hidden=true;
        } catch(e) {if(revision===requestId)status("读取失败。"+e.message);}
    }
    function filter() {
        const q=el("searchLab").value.trim().toLowerCase();
        const cases=el("archiveTools").hidden?catalog.cases.filter(c=>c.core):catalog.cases.filter(c=>
            (!el("recentCases").checked || c.core) &&
            (!el("multi").checked||c.multi) &&
            (!el("dimension").value||catalog.groups[c.group-1][0]===el("dimension").value) &&
            (!el("studyGroup").value||String(c.group)===el("studyGroup").value) &&
            [c.title,c.load,c.guide,c.path,c.id,"E"+c.group,...catalog.groups[c.group-1]].join(" ").toLowerCase().includes(q));
        el("caseCount").textContent=cases.length+" 项";
        el("caseList").replaceChildren(...cases.map(item=>{
            const b=create("button");
            b.dataset.id=item.id;
            const type=item.id==="core-memory"?"原生实测":item.core?"Natural120":"早期归档";
            b.append(create("strong",item.title),create("span",type+"　"+item.load));
            b.onclick=()=>{
                select(item);
                if(matchMedia("(max-width:760px)").matches) el("player").parentNode.scrollIntoView();
            };
            return b;
        }));
        if(!cases.length) {requestId++;current=null;return status("没有匹配的实验，请调整筛选条件。");}
        select(cases.includes(current)?current:cases[0]);
    }
    el("toggleArchive").onclick=()=>{
        const all=el("archiveTools").hidden;
        el("archiveTools").hidden=!all;
        el("toggleArchive").setAttribute("aria-pressed",String(all));
        el("toggleArchive").textContent=all?"返回固定实验":"全部实验";
        el("suiteHeader").querySelector("h2").textContent=all?"全部实验":"固定实验 · Natural120";
        if(all)el("recentCases").checked=false;
        if(catalog)filter();
    };
    function groups() {
        const d=el("dimension").value;
        el("studyGroup").replaceChildren(new Option("全部实验组",""),...catalog.groups.flatMap(([dim,name],i)=>
            d && d!==dim?[]:[new Option("E"+(i+1)+"　"+name,i+1)]));
        filter();
    }
    async function open(live,highlight) {
        stop();

        window.testingCenter?.legacy(live);
        el("liveLab").hidden=!live;
        el("library").hidden=live;
        el("browseLab").setAttribute("aria-pressed",String(!live));
        el("runLab").setAttribute("aria-pressed",String(live));
        if(live) {
            await refreshPresets();
            if(highlight) {
                const b=el("presetCards").querySelector('[data-preset="'+highlight+'"]');
                if(b) {
                    if(b.closest("#extraChecks"))el("extraChecks").open=true;
                    b.parentElement.querySelector("details").open=true;
                    b.focus();
                    b.scrollIntoView({block:"center"});
                }
            }
            return;
        }
        if(catalog) return;
        try{
            catalog=await api("replays");
            if(!catalog.cases.some(c=>c.core))el("toggleArchive").click();
            el("recentCases").checked=catalog.cases.some(c=>c.dataset);
            for(const d of new Set(catalog.groups.map(g=>g[0]))) el("dimension").add(new Option(d,d));
            groups();
        }catch(e){status(e.message);}
    }
    el("browseLab").onclick=()=>open(false);
    el("runLab").onclick=()=>open(true);
    el("retryCase").onclick=()=>open(true,current.preset);
    el("dimension").onchange=groups;
    el("recentCases").onchange=el("multi").onchange=el("studyGroup").onchange=el("searchLab").oninput=filter;
    window.openLab=()=>open(!el("liveLab").hidden);
    window.openTestArchive=async (id, preset)=>{
        await open(Boolean(preset),preset);
        if(!id || !catalog)return;
        const item=catalog.cases.find(c=>c.id===id);
        if(!item)return status("此版本尚未归档该测试。");
        if(el("archiveTools").hidden && !item.core) el("toggleArchive").click();
        el("dimension").value=el("studyGroup").value=el("searchLab").value="";
        el("recentCases").checked=el("multi").checked=false;
        current=item;
        groups();
    };
})();
